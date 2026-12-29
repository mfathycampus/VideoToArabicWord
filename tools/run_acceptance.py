"""مُدقِّق القبول — يشغّل كل البوابات ويصدر تقريرًا بالأرقام.

الاستخدام:
    python tools/run_acceptance.py [--wer-report wer_large_v3.json]

البوابات ثلاث مجموعات، ولكل مجموعة حدّها (``GROUP_MIN``):
    1. اختبارات الوحدات والتكامل (pytest)            ≥ 97%
    2. مصفوفة التوافق: كل ملف فيديو يُعالَج حتى مستند صالح   100%
    3. بوابات جودة المخرج على كل مستند ناتج              100%

تسقط البوابة إن نزلت أي مجموعة تحت حدّها. النسبة المجمّعة تُطبع للعرض
فقط: حين كانت هي القرار غلبت آلافُ اختبارات الوحدة فحوصَ المستند، فمرّت
ثلاث بوابات ساقطة دائمًا بلا أن يراها أحد (1.26.1).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CORPUS = ROOT / "testdata" / "corpus"
ASSETS = Path(__file__).resolve().parent.parent / "assets"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = {"w": W[1:-1]}


def _count_summary(tail: str) -> dict:
    """أعداد سطر خلاصة pytest. ‏«error» فشلٌ أيضًا.

    قبل 1.26.1 كان النمط يلتقط «error» ولا يعدّه: اختبارٌ تنهار fixture
    عنده (كما تفعل fixture ‏Tesseract عمدًا في CI) لا ينقص نسبة القبول.
    """
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for count, label in re.findall(
            r"(\d+) (passed|failed|skipped|errors?)\b", tail):
        key = "errors" if label.startswith("error") else label
        counts[key] = int(count)
    return counts


def run_pytest() -> dict:
    print("\n[1/3] تشغيل حزمة الاختبارات…")
    start = time.time()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-q", "--no-header",
         "--tb=no", "-p", "no:cacheprovider"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=2400)
    tail = result.stdout.strip().splitlines()[-1] if result.stdout else ""
    return _report_tests(_count_summary(tail), tail, start)


def read_junit(path: Path) -> dict:
    """نتائج تشغيلٍ سابق من JUnit XML بدل إعادة الحزمة كاملة.

    في CI تُشغَّل الحزمة قبل القبول مباشرةً (مع قياس التغطية)، وكانت
    البوابة تعيدها كاملةً لتعدّ النتائج فقط: سبع دقائق مكرّرة في كل تشغيل.
    """
    from xml.etree import ElementTree

    print(f"\n[1/3] نتائج الاختبارات من {path.name}…")
    start = time.time()
    root = ElementTree.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = sum(int(s.get("tests", 0)) for s in suites)
    counts = {key: sum(int(s.get(key, 0)) for s in suites)
              for key in ("failures", "errors", "skipped")}
    counts = {"failed": counts["failures"], "errors": counts["errors"],
              "skipped": counts["skipped"],
              "passed": total - counts["failures"] - counts["errors"]
              - counts["skipped"]}
    summary = (f"{counts['passed']} passed, {counts['failed']} failed, "
               f"{counts['errors']} errors, {counts['skipped']} skipped "
               f"(من {path.name})")
    return _report_tests(counts, summary, start)


def _report_tests(counts: dict, summary: str, start: float) -> dict:
    print(f"      {counts['passed']} ناجح · {counts['failed']} فاشل · "
          f"{counts['errors']} خطأ · {counts['skipped']} متخطى "
          f"({time.time() - start:.0f}s)")
    # الأخطاء تُحسب فشلًا في النسبة: الحقل failed يجمعهما
    return {"passed": counts["passed"],
            "failed": counts["failed"] + counts["errors"],
            "errors": counts["errors"], "skipped": counts["skipped"],
            "summary": summary, "seconds": round(time.time() - start, 1)}


def run_matrix() -> dict:
    """يشغّل الـ pipeline على كل ملف في المصفوفة ويجمع النتائج."""
    print("\n[2/3] مصفوفة التوافق مع أنواع الفيديو…")
    from config.settings import AppConfig
    from core.exceptions import AppBaseException
    from core.pipeline import VideoToDocPipeline
    from tests.test_corpus_matrix import StubModelManager, StubTranscriber

    # المصفوفة تقيس جودة المستند لا الترخيص (بواباته في pytest): بلا عقد
    # تفعيل على جهاز CI تحجب بوابة الباقة Word فيفشل كل ملف قبل المستند.
    from licensing import app_gate
    app_gate._lease_usable = lambda: True

    manifest = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
    out_root = ROOT / "acceptance_out"
    if out_root.exists():
        import shutil
        shutil.rmtree(out_root)

    rows, documents = [], []
    for entry in manifest:
        video = CORPUS / entry["file"]
        if not video.exists():
            rows.append({**entry, "result": "missing", "ok": False})
            continue
        pipeline = VideoToDocPipeline(
            out_root / entry["file"].replace(".", "_"), AppConfig(),
            transcriber=StubTranscriber(), model_manager=StubModelManager())
        # المصفوفة تقيس جودة المستند لا وعد المراجعة (بوابته في
        # pytest): محاكاة تأكيد المراجعة البشرية كما في مساعدات
        # الاختبار، وإلا حجب default-deny كل ملف قبل المستند.
        pipeline.masking_review_callback = lambda *a, **k: True
        expect_failure = entry["category"] == "must_fail"
        start = time.time()
        try:
            # المصدر الصوتي الخالص مسارٌ مقصود لا حالة فشل — يُفعَّل صراحةً
            docx = pipeline.run(
                video, allow_audio_only=entry["category"] == "audio")
            ok = not expect_failure
            rows.append({**entry, "result": "processed", "ok": ok,
                         "seconds": round(time.time() - start, 2),
                         "docx": str(docx)})
            documents.append(docx)
        except AppBaseException as exc:
            # فشل مُدار برسالة عربية = السلوك الصحيح للملفات التالفة
            arabic = any("؀" <= c <= "ۿ" for c in str(exc))
            rows.append({**entry, "result": "handled_error", "ok": expect_failure and arabic,
                         "error": str(exc)[:200],
                         "seconds": round(time.time() - start, 2)})
        except Exception as exc:
            rows.append({**entry, "result": "crash", "ok": False,
                         "error": f"{type(exc).__name__}: {exc}"[:200]})
        mark = "✓" if rows[-1]["ok"] else "✗"
        print(f"      {mark} {entry['file']:<34s} {rows[-1]['result']}")

    passed = sum(1 for r in rows if r["ok"])
    return {"total": len(rows), "passed": passed, "failed": len(rows) - passed,
            "rows": rows, "documents": [str(d) for d in documents]}


def _expects_toc(plan_file: Path) -> bool:
    """هل يُفترض أن يحمل المستند جدول محتويات؟ — قرار المولّد نفسه."""
    from document.word_generator import MIN_TOC_SECTIONS

    if not plan_file.exists():
        return True  # لا خطة نقيس عليها: نطلب الفهرس كما كانت البوابة
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    return len(plan.get("sections", [])) >= MIN_TOC_SECTIONS


def run_output_gates(documents: list[str]) -> dict:
    """بوابات جودة على كل مستند ناتج فعليًا."""
    print("\n[3/3] بوابات جودة المخرج…")
    from lxml import etree

    gates = {
        "docx_is_valid_zip": 0, "required_parts_present": 0,
        "all_xml_parses": 0, "arabic_runs_have_cs_font": 0,
        "arabic_runs_have_szcs": 0, "arabic_runs_have_rtl": 0,
        "bidi_precedes_jc": 0, "table_uses_bidivisual": 0,
        "section_is_rtl": 0, "has_embedded_images": 0, "has_toc_field": 0,
        "has_headings": 0,
        "page_number_field": 0, "no_dash_separators": 0,
    }
    total = len(documents)
    failures: list[str] = []
    figures_expected = 0

    for path_str in documents:
        path = Path(path_str)
        before = dict(gates)
        try:
            with zipfile.ZipFile(path) as archive:
                if archive.testzip() is None:
                    gates["docx_is_valid_zip"] += 1
                names = archive.namelist()
                if all(p in names for p in ("[Content_Types].xml",
                                            "word/document.xml",
                                            "word/_rels/document.xml.rels")):
                    gates["required_parts_present"] += 1
                try:
                    for part in names:
                        if part.endswith(".xml"):
                            etree.fromstring(archive.read(part))
                    gates["all_xml_parses"] += 1
                except Exception:
                    failures.append(f"{path.name}: XML غير صالح")

                root = etree.fromstring(archive.read("word/document.xml"))
                media = [n for n in names if n.startswith("word/media/")]
                media_hashes = [hashlib.sha1(archive.read(n)).hexdigest()
                                for n in media]
                footer = b"".join(archive.read(n) for n in names
                                  if "footer" in n and n.endswith(".xml"))

            cs = szcs = rtl = True
            texts = []
            for run in root.iter(f"{W}r"):
                text = "".join(t.text or "" for t in run.iter(f"{W}t"))
                texts.append(text)
                if not any("؀" <= ch <= "ۿ" for ch in text):
                    continue
                rPr = run.find("w:rPr", NS)
                if rPr is None:
                    cs = szcs = rtl = False
                    continue
                fonts = rPr.find("w:rFonts", NS)
                cs &= bool(fonts is not None and fonts.get(f"{W}cs"))
                szcs &= rPr.find("w:szCs", NS) is not None
                rtl &= rPr.find("w:rtl", NS) is not None
            gates["arabic_runs_have_cs_font"] += cs
            gates["arabic_runs_have_szcs"] += szcs
            gates["arabic_runs_have_rtl"] += rtl
            if not (cs and szcs and rtl):
                failures.append(f"{path.name}: خصائص Complex Script ناقصة")

            ordered = True
            for pPr in root.iter(f"{W}pPr"):
                tags = [c.tag.replace(W, "") for c in pPr]
                if "bidi" in tags and "jc" in tags and \
                        tags.index("bidi") > tags.index("jc"):
                    ordered = False
            gates["bidi_precedes_jc"] += ordered

            # **كل** جدول باتجاه عربي. كانت البوابة تسأل عن أول جدول وتفشل
            # إن لم يوجد — والمولّد لا يكتب جداول أصلًا (set_table_rtl بلا
            # مستدعٍ)، فبقيت 0/27 دائمًا. الآن حارسٌ لأي جدول يُضاف لاحقًا.
            gates["table_uses_bidivisual"] += all(
                any(c.tag.replace(W, "") == "bidiVisual" for c in tblPr)
                for tblPr in root.iter(f"{W}tblPr"))

            sectPr = next(root.iter(f"{W}sectPr"), None)
            gates["section_is_rtl"] += bool(
                sectPr is not None and sectPr.find("w:bidi", NS) is not None)

            # البوابة الصادقة: صور مضمّنة **متى أُنتجت لقطات**. فيديو
            # منتظم اللون تمامًا لا لقطات له، ومستنده بلا صور سلوك صحيح
            # لا عطل.
            #
            # والعدد المتوقَّع هو ما وضعته الخطة في المستند، لا كل اللقطات
            # المستخرجة: الخصوصية تحجب ما لم يثبت خلوّه من الأسماء قبل
            # الخطة (1.23.0)، فمقارنته بالمستخرَج تعدّ الحجبَ الصحيح فشلًا.
            # ما تقيسه البوابة: أن كاتب Word لم يُسقط صورة خطّطها.
            job_dir = path.parent
            plan_file = job_dir / "plan.json"
            keyframes_file = job_dir / "keyframes.json"
            expected = 0
            if plan_file.exists():
                expected = json.loads(plan_file.read_text(
                    encoding="utf-8")).get("total_figures_out", 0)
            elif keyframes_file.exists():
                expected = len(json.loads(
                    keyframes_file.read_text(encoding="utf-8"))["keyframes"])
            figures_expected += expected
            # الشعار وأي أصل من أصول القالب صور مضمّنة أيضًا، فلا
            # تُحسب ضمن اللقطات: نستبعدها بمطابقة البصمة لا بالامتداد.
            # الكاتب يضمّن الشعار مجرّد البيانات الوصفية (إعادة ترميز)،
            # فبصمته في المستند ليست بصمة الملف الأصلي: تُحسب الصورتان،
            # وإلا عُدّ الشعار لقطةً ففشلت البوابة على كل مستند سليم.
            from document.privacy import stripped_image_bytes

            branding = set()
            for asset in ASSETS.glob("*"):
                if not asset.is_file():
                    continue
                branding.add(hashlib.sha1(asset.read_bytes()).hexdigest())
                stripped = stripped_image_bytes(asset)
                if stripped:
                    branding.add(hashlib.sha1(stripped).hexdigest())
            frames = [h for h in media_hashes if h not in branding]
            gates["has_embedded_images"] += (len(frames) == expected)
            body = etree.tostring(root)
            # كالصور: الفهرس مطلوب **متى يُكتب**. دون MIN_TOC_SECTIONS
            # أقسام لا يُدرج المولّد جدول محتويات عمدًا (صفحةٌ ضائعة)،
            # وفيديوهات المصفوفة قصيرة فتخرج بقسم أو قسمين — فالبوابة
            # القديمة كانت تعدّ هذا السلوك الصحيح فشلًا (0/27).
            has_toc = b"TOC" in body
            expects_toc = _expects_toc(job_dir / "plan.json")
            gates["has_toc_field"] += (has_toc == expects_toc)
            gates["has_headings"] += b'w:pStyle w:val="Heading' in body \
                or b'Heading1' in body or b"Heading 1" in body
            gates["page_number_field"] += b"PAGE" in footer
            gates["no_dash_separators"] += not any("-----" in t for t in texts)
        except Exception as exc:
            failures.append(f"{path.name}: {type(exc).__name__}: {exc}")
        # أي مستند أسقط أي بوابة — كانت القائمة فارغة والعدد وحده يظهر،
        # فبقي «0/27» بلا اسم ملف يُفتح.
        failures += [f"{path.name}: {name}" for name in gates
                     if gates[name] == before[name]]

    for name, count in gates.items():
        mark = "✓" if count == total else "✗"
        print(f"      {mark} {name:<32s} {count}/{total}")
    # عدم الفراغ: بوابة الصور تمرّ وحدها إن لم تحمل أي وثيقة صورةً قط —
    # وهو ما حدث فعلًا (كل لقطات المصفوفة حُجبت). المصفوفة يجب أن تختبر
    # تضمين اللقطات في Word مرة واحدة على الأقل.
    corpus = {"some_document_embeds_frames": figures_expected > 0}
    mark = "✓" if corpus["some_document_embeds_frames"] else "✗"
    print(f"      {mark} {'some_document_embeds_frames':<32s} "
          f"{figures_expected} لقطة في المستندات")
    if not corpus["some_document_embeds_frames"]:
        failures.append("المصفوفة: لا مستند يحمل لقطة — تضمين الصور بلا اختبار")
    return {"total_documents": total, "gates": gates, "failures": failures,
            "corpus": corpus, "figures_embedded": figures_expected,
            "checks_passed": sum(gates.values()) + sum(corpus.values()),
            "checks_total": len(gates) * total + len(corpus)}


#: لكل مجموعة حدّها. كانت النسبة مجمّعة: 1816 اختبار وحدة في المقام تغلب
#: 364 فحص مستند، فمرّت البوابة بـ 97.6% وثلاث بوابات مستند ساقطة دائمًا
#: (1.26.1). المصفوفة والمستند عقدان كاملان لا نسبة: ملفٌّ واحد لا يُعالَج
#: أو مستند واحد بلا اتجاه عربي هو بالضبط ما يُفترض أن تمسكه البوابة.
GROUP_MIN = {"tests": 0.97, "compatibility_matrix": 1.0, "output_gates": 1.0}


def group_rates(tests: dict, matrix: dict, gates: dict) -> dict:
    """نسبة كل مجموعة على حدة."""
    def ratio(passed, total):
        return passed / total if total else 0.0

    return {
        "tests": ratio(tests["passed"], tests["passed"] + tests["failed"]),
        "compatibility_matrix": ratio(matrix["passed"], matrix["total"]),
        "output_gates": ratio(gates["checks_passed"], gates["checks_total"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wer-report", type=Path, default=None)
    parser.add_argument("--pytest-junit", type=Path, default=None,
                        help="اقرأ نتائج الحزمة من JUnit XML لتشغيلٍ سابق "
                             "بدل إعادتها (CI)")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "acceptance_report.json")
    args = parser.parse_args()

    started = time.time()
    if args.pytest_junit:
        if not args.pytest_junit.exists():
            # تقريرٌ مفقود لا يُعامَل نجاحًا: البوابة لا تمرّ بلا أرقام
            print(f"تقرير الاختبارات غير موجود: {args.pytest_junit}",
                  file=sys.stderr)
            return 1
        tests = read_junit(args.pytest_junit)
    else:
        tests = run_pytest()
    matrix = run_matrix()
    gates = run_output_gates(matrix["documents"])

    total_checks = (tests["passed"] + tests["failed"]
                    + matrix["total"] + gates["checks_total"])
    passed_checks = (tests["passed"] + matrix["passed"] + gates["checks_passed"])
    rate = passed_checks / total_checks if total_checks else 0.0
    groups = group_rates(tests, matrix, gates)
    below = {name: value for name, value in groups.items()
             if value < GROUP_MIN[name]}

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_seconds": round(time.time() - started, 1),
        "tests": tests,
        "compatibility_matrix": {k: v for k, v in matrix.items()
                                 if k != "documents"},
        "output_gates": gates,
        "totals": {"checks_total": total_checks,
                   "checks_passed": passed_checks,
                   "pass_rate": round(rate, 4),
                   "groups": {k: round(v, 4) for k, v in groups.items()},
                   "group_minimums": GROUP_MIN,
                   "passed": not below},
    }
    if args.wer_report and args.wer_report.exists():
        wer = json.loads(args.wer_report.read_text(encoding="utf-8"))
        report["transcription_accuracy"] = {
            k: wer[k] for k in ("model", "samples", "audio_seconds", "wer",
                                "cer", "word_accuracy", "char_accuracy",
                                "realtime_factor") if k in wer}

    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")

    print(f"\n{'=' * 60}")
    print(f"  إجمالي الفحوص : {total_checks}")
    print(f"  الناجحة       : {passed_checks}")
    print(f"  نسبة الاجتياز : {rate:.2%}  (للعرض؛ القرار لكل مجموعة أدناه)")
    for name, value in groups.items():
        mark = "✓" if name not in below else "✗"
        print(f"  {mark} {name:<22s} {value:.2%}  (الحدّ {GROUP_MIN[name]:.0%})")
    if gates["failures"]:
        print("  أول الإخفاقات:")
        for line in gates["failures"][:10]:
            print(f"    - {line}")
    if "transcription_accuracy" in report:
        acc = report["transcription_accuracy"]
        print(f"  دقة التفريغ   : كلمات {acc['word_accuracy']:.2%} · "
              f"حروف {acc['char_accuracy']:.2%}  ({acc['model']})")
    print(f"{'=' * 60}")
    print(f"التقرير: {args.output}")
    if below:
        # لوج Actions لا يُقرأ بلا تسجيل (PR #141 ubuntu 3.12): سبب
        # فشل القبول يُنشر Annotation يظهر في صفحة الفحوص نفسها.
        print("::error title=ACCEPTANCE FAILED::groups="
              f"{report['totals']['groups']} minimums={GROUP_MIN} "
              f"below={sorted(below)}")
        for line in gates["failures"][:20]:
            print(f"::error title=ACCEPTANCE GATE::{line}")
        for row in matrix["rows"]:
            if not row["ok"]:
                print("::error title=ACCEPTANCE MATRIX::"
                      f"{row['file']} {row.get('result')} {row.get('error', '')}")
    return 0 if not below else 1


if __name__ == "__main__":
    from utils.console import enable_utf8_console
    enable_utf8_console()
    raise SystemExit(main())
