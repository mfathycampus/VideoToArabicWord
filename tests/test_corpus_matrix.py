"""مصفوفة التوافق: يجب أن يعالج الـ pipeline كل أنواع الفيديو.

كل ملف في المصفوفة يُشغَّل كاملًا حتى مستند DOCX صالح، وتُفحص عليه
بوابات الجودة نفسها. الملفات المصنَّفة ``must_fail`` يجب أن تفشل
**برسالة عربية واضحة**، لا أن تنهار بـ traceback.
"""
import json
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest
from docx import Document
from lxml import etree

from config.settings import AppConfig
from core.exceptions import AppBaseException
from core.pipeline import VideoToDocPipeline
from config.schemas import AudioSegment, TranscriptionResult

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = {"w": W[1:-1]}


class StubTranscriber:
    """تفريغ ثابت ومحدَّد — يعزل اختبار الـ pipeline عن نموذج الـ ASR.

    اختبار التفريغ الحقيقي منفصل في ``test_transcription_real.py``.
    """
    def __init__(self, *_args, **_kwargs):
        pass

    def transcribe(self, audio_path, cancel_token=None, progress_callback=None):
        if progress_callback:
            progress_callback(1.0, "تفريغ اختباري")
        # محرّك حقيقي لا يفرّغ كلامًا بعد نهاية الصوت: المقاطع مصممة
        # لمصدر 20 ثانية، فتُقيَّس تناسبيًا على مدة الصوت الفعلية
        # للمصادر الأقصر (tiny/static/vfr/uhd/audio) بدل تجاوزها —
        # بوابة Q1 تمنع ترجمة خارج المدة بحق.
        scale = 1.0
        try:
            import wave

            with wave.open(str(audio_path), "rb") as handle:
                duration = handle.getnframes() / handle.getframerate()
            if 0 < duration < 20.0:
                scale = duration / 20.0
        except Exception:  # noqa: BLE001 — صوت غير WAV: التوقيت الأصلي
            pass
        segments = [
            AudioSegment(id=1, start=0.5 * scale, end=4.0 * scale,
                         text_raw="مقدمة قبل أول شريحة",
                         text_clean="مقدمة قبل أول شريحة"),
            AudioSegment(id=2, start=5.0 * scale, end=13.0 * scale,
                         text_raw="جملة تعبر حد شريحتين",
                         text_clean="جملة تعبر حد شريحتين"),
            AudioSegment(id=3, start=14.0 * scale, end=17.5 * scale,
                         text_raw="شرح الشريحة الثالثة",
                         text_clean="شرح الشريحة الثالثة"),
        ]
        return TranscriptionResult(
            language="ar", full_text_raw=" ".join(s.text_raw for s in segments),
            full_text_clean=" ".join(s.text_clean for s in segments),
            segments=segments, words=[], engine={"name": "stub"})


class StubModelManager:
    def __init__(self, *_a, **_k): pass
    def is_available(self, *_a): return True
    def ensure_available(self, *_a, **_k): return Path(".")


def build_pipeline(out_dir: Path) -> VideoToDocPipeline:
    config = AppConfig()
    config.document.anonymize_names = False
    config.document.withhold_sensitive_screens = False
    return VideoToDocPipeline(out_dir, config,
                              transcriber=StubTranscriber(),
                              model_manager=StubModelManager())


def processable(manifest):
    return [e for e in manifest if e["category"] != "must_fail"]


def is_audio(result) -> bool:
    """مصدر صوتي خالص: لا مشاهد ولا صور — وهذا هو العقد لا نقص فيه."""
    return result["entry"]["category"] == "audio"


def must_fail(manifest):
    return [e for e in manifest if e["category"] == "must_fail"]


# ----------------------------------------------------------------------
# المعالجة كسولة ولكل ملف على حدة (1.26.1): كانت fixture واحدة على مستوى
# الوحدة تعالج المصفوفة كلها قبل أول اختبار، فتعليق ملف واحد أو انهياره
# يُسقط كل الاختبارات دفعة واحدة، و``-k h264_mp4`` يعالج كل الملفات رغم
# ذلك. الآن يُعالَج الملف عند أول طلب له فقط، وتُخزَّن نتيجته للجلسة،
# ولكل ملف مهلة: الملف المعلَّق يفشل وحده برسالة واضحة.
CORPUS = Path(__file__).resolve().parents[1] / "testdata" / "corpus"
MATRIX_TIMEOUT = float(os.environ.get("VTAD_MATRIX_TIMEOUT", "900"))


def _load_manifest() -> list[dict]:
    path = CORPUS / "manifest.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


MANIFEST = _load_manifest()
# أسماء الملفات تُعرَف وقت الجمع: كل ثابت يصير اختبارًا مستقلًا لكل ملف.
# بلا مصفوفة مولَّدة تكون القائمة فارغة فيُتخطّى الاختبار بدل أن ينهار.
PROCESSABLE = [e["file"] for e in processable(MANIFEST)]


def _process_one(entry: dict, out: Path) -> dict:
    video = CORPUS / entry["file"]
    pipeline = build_pipeline(out / entry["file"].replace(".", "_"))
    outcome: dict = {}

    def work():
        try:
            outcome["docx"] = pipeline.run(
                video, allow_audio_only=entry["category"] == "audio")
        except BaseException as exc:  # noqa: BLE001 — يُسجَّل لا يُبتلع
            outcome["error"] = f"{type(exc).__name__}: {exc}"

    # خيط daemon: إن علِق الملف لا يمنع الجلسة من الانتهاء
    worker = threading.Thread(target=work, daemon=True,
                              name=f"matrix:{entry['file']}")
    started = time.monotonic()
    worker.start()
    worker.join(MATRIX_TIMEOUT)
    base = {"entry": entry, "seconds": round(time.monotonic() - started, 2)}
    if worker.is_alive():
        return {**base, "ok": False, "docx": None, "job_dir": None,
                "error": f"تجاوز المهلة ({MATRIX_TIMEOUT:.0f} ث) — "
                         "المعالجة معلَّقة"}
    if "error" in outcome:
        return {**base, "ok": False, "docx": None, "job_dir": None,
                "error": outcome["error"]}
    return {**base, "ok": True, "docx": outcome["docx"], "error": None,
            "job_dir": pipeline.job_dir_for(video)}


class LazyMatrix:
    """يعالج كل ملف عند أول طلب له فقط ويحفظ نتيجته للجلسة."""

    def __init__(self, out: Path):
        self._out = out
        self._entries = {e["file"]: e for e in processable(MANIFEST)}
        self._results: dict[str, dict] = {}

    def get(self, name: str):
        """نتيجة الملف، أو None إن لم يكن في المصفوفة أو على القرص."""
        if name not in self._results:
            entry = self._entries.get(name)
            if entry is None or not (CORPUS / name).exists():
                return None
            self._results[name] = _process_one(entry, self._out)
        return self._results[name]

    def require(self, name: str) -> dict:
        """نتيجة ملف حدّي **ناجحة** — أو تخطٍّ صريح إن لم تُولَّد المصفوفة.

        المصفوفة الغائبة كلها بيئة ناقصة (تخطٍّ)؛ أما ملف مذكور في الـ
        manifest ومفقود أو فاشل فهو فجوة حقيقية (إخفاق).
        """
        if not MANIFEST:
            pytest.skip("المصفوفة غير مولَّدة: python tools/make_test_corpus.py")
        result = self.get(name)
        assert result is not None, f"{name} غير موجود في المصفوفة المولَّدة"
        assert result["ok"], f"{name}: فشلت المعالجة: {result['error']}"
        return result

    def names(self) -> list[str]:
        return list(self._entries)


@pytest.fixture(scope="session")
def matrix(tmp_path_factory):
    return LazyMatrix(tmp_path_factory.mktemp("matrix"))


@pytest.fixture
def processed_ok(matrix, request):
    """نتيجة ملف عولج بنجاح — وإلا يُتخطّى الثابت ويبقى الفشل في اختبار المعالجة.

    فشل المعالجة يُبلَّغ مرة واحدة في ``test_video_produces_a_document``؛
    تكراره في كل ثابت يغرق السبب الحقيقي بعشرات الإخفاقات المشتقة.
    """
    name = request.param
    result = matrix.get(name)
    if result is None:
        pytest.skip(f"{name} غير موجود على القرص")
    if not result["ok"]:
        pytest.skip(f"{name} لم يُعالَج ({result['error'][:80]}) — "
                    "راجع test_video_produces_a_document")
    return name, result


per_file = pytest.mark.parametrize("processed_ok", PROCESSABLE,
                                   indirect=True, ids=PROCESSABLE)


# ---- 1. كل ملف صالح يجب أن يُعالَج حتى النهاية ----
@pytest.mark.parametrize("name", PROCESSABLE)
def test_video_produces_a_document(matrix, name):
    result = matrix.get(name)
    if result is None:
        pytest.skip(f"{name} غير موجود على القرص")
    assert result["ok"], f"{name}: فشلت المعالجة: {result['error']}"
    assert result["docx"].exists() and result["docx"].stat().st_size > 0


@pytest.mark.parametrize("name", [
    "h264_mp4.mp4", "h265_mp4.mp4", "h264_mkv.mkv", "h264_mov.mov",
    "h264_ts.ts", "vp8_webm.webm", "av1_mkv.mkv", "mpeg4_avi.avi",
    "mjpeg_avi.avi", "msmpeg4_wmv.wmv",
])
def test_expected_codec_is_in_matrix(name):
    """التغطية لا تنكمش بصمت: الترميزات المتوقَّعة تُعالَج أعلاه إن وُلِّدت."""
    if not MANIFEST:
        pytest.skip("المصفوفة غير مولَّدة: python tools/make_test_corpus.py")
    if name not in PROCESSABLE:
        # بعض الترميزات (av1) تعتمد على بناء ffmpeg المحلي
        pytest.skip(f"{name} لم يُولَّد بهذا الـ ffmpeg")


# ---- 2. صحة أرشيف DOCX لكل ملف ----
@per_file
def test_docx_is_a_valid_archive(processed_ok):
    name, result = processed_ok
    with zipfile.ZipFile(result["docx"]) as archive:
        assert archive.testzip() is None, f"{name}: أرشيف تالف"
        names = archive.namelist()
        for required in ("[Content_Types].xml", "word/document.xml",
                         "word/_rels/document.xml.rels"):
            assert required in names, f"{name}: جزء مفقود {required}"
        for part in names:
            if part.endswith(".xml"):
                etree.fromstring(archive.read(part))


# ---- 3. سلامة النص: لا ضياع ولا تكرار ----
@per_file
def test_no_text_lost_or_duplicated(processed_ok):
    name, result = processed_ok
    plan = json.loads(
        (result["job_dir"] / "plan.json").read_text(encoding="utf-8"))
    assert plan["total_segments_in"] == plan["total_segments_out"], \
        f"{name}: ضياع/تكرار نص"
    assert plan["total_figures_in"] == plan["total_figures_out"], \
        f"{name}: ضياع/تكرار صور"
    # الفيديو بلا صوت لا يحمل نصًا أصلًا — الثابت هنا هو الصفر
    if not result["entry"].get("expect_audio", True):
        assert plan["total_segments_in"] == 0
        return

    doc = Document(str(result["docx"]))
    body = "\n".join(p.text for p in doc.paragraphs)
    for expected in ["مقدمة قبل أول شريحة", "جملة تعبر حد شريحتين",
                     "شرح الشريحة الثالثة"]:
        assert body.count(expected) == 1, \
            f"{name}: '{expected}' ظهر {body.count(expected)} مرة"


# ---- 4. صحة العرض العربي في كل مستند ----
@per_file
def test_arabic_runs_have_complex_script_properties(processed_ok):
    name, result = processed_ok
    with zipfile.ZipFile(result["docx"]) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    checked = 0
    for run in root.iter(f"{W}r"):
        text = "".join(t.text or "" for t in run.iter(f"{W}t"))
        if not any("؀" <= ch <= "ۿ" for ch in text):
            continue
        checked += 1
        rPr = run.find("w:rPr", NS)
        assert rPr is not None, f"{name}: run عربي بلا rPr"
        rFonts = rPr.find("w:rFonts", NS)
        assert rFonts is not None and rFonts.get(f"{W}cs"), \
            f"{name}: w:cs مفقود في '{text[:25]}'"
        assert rPr.find("w:szCs", NS) is not None, f"{name}: w:szCs مفقود"
        assert rPr.find("w:rtl", NS) is not None, f"{name}: w:rtl مفقود"
    assert checked > 0, f"{name}: لا نص عربي في المستند"


@per_file
def test_bidi_precedes_jc(processed_ok):
    name, result = processed_ok
    with zipfile.ZipFile(result["docx"]) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    for pPr in root.iter(f"{W}pPr"):
        tags = [c.tag.replace(W, "") for c in pPr]
        if "bidi" in tags and "jc" in tags:
            assert tags.index("bidi") < tags.index("jc"), \
                f"{name}: ترتيب مخالف للمخطط {tags}"


# ---- 5. عقود البيانات مكتوبة وصالحة ----
@per_file
def test_data_contracts_are_persisted(processed_ok):
    name, result = processed_ok
    job_dir = result["job_dir"]
    artifacts = ["metadata.json", "transcription.json", "plan.json",
                 "job_state.json"]
    if not is_audio(result):
        # النواتج البصرية تخصّ الفيديو وحده
        artifacts += ["scenes.json", "keyframes.json"]
    for artifact in artifacts:
        path = job_dir / artifact
        assert path.exists(), f"{name}: عقد مفقود {artifact}"
        json.loads(path.read_text(encoding="utf-8"))
    if is_audio(result):
        assert not (job_dir / "scenes.json").exists(), \
            f"{name}: مصدر صوتي لا يجب أن ينتج مشاهد"
        assert not (job_dir / "keyframes.json").exists(), \
            f"{name}: مصدر صوتي لا يجب أن ينتج صورًا"
    state = json.loads((job_dir / "job_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed", f"{name}: الحالة {state['status']}"
    assert state["progress"] == 100.0


# ---- 6. مدى change_score ضمن العقد ----
@per_file
def test_change_scores_within_contract_range(processed_ok):
    name, result = processed_ok
    if is_audio(result):
        pytest.skip("مصدر صوتي بلا مشاهد")
    scenes = json.loads(
        (result["job_dir"] / "scenes.json").read_text(encoding="utf-8"))
    for scene in scenes["scenes"]:
        assert 0.0 <= scene["change_score"] <= 1.0, \
            f"{name}: change_score={scene['change_score']} خارج [0,1]"
        assert scene["end"] >= scene["start"], f"{name}: مشهد بمدى سالب"


# ---- 7. أسماء ملفات صالحة على Windows ----
@per_file
def test_keyframe_filenames_are_windows_safe(processed_ok):
    name, result = processed_ok
    if is_audio(result):
        pytest.skip("مصدر صوتي بلا لقطات")
    forbidden = set('<>:"/\\|?*')
    keyframes = json.loads(
        (result["job_dir"] / "keyframes.json").read_text(encoding="utf-8"))
    for kf in keyframes["keyframes"]:
        assert not (forbidden & set(kf["filename"])), \
            f"{name}: اسم غير صالح {kf['filename']}"
        assert (result["job_dir"] / "keyframes" / kf["filename"]).exists()


# ---- 8. الحالات التي يجب أن تفشل بأمان ----
@pytest.mark.parametrize("name", ["corrupt.mp4", "empty.mp4"])
def test_invalid_files_fail_with_clear_arabic_message(tmp_path, corpus_dir, name):
    video = corpus_dir / name
    if not video.exists():
        pytest.skip(f"{name} غير موجود")
    pipeline = build_pipeline(tmp_path / "fail")
    with pytest.raises(AppBaseException) as info:
        pipeline.run(video)
    message = str(info.value)
    assert any("؀" <= ch <= "ۿ" for ch in message), \
        f"{name}: رسالة الخطأ ليست عربية: {message}"
    assert len(message) > 10


# ---- 9. توقعات خاصة بحالات حدّية ----
def test_no_audio_yields_image_only_document(matrix):
    result = matrix.require("no_audio.mp4")
    transcript = json.loads(
        (result["job_dir"] / "transcription.json").read_text(encoding="utf-8"))
    assert transcript["engine"]["reason"] == "no_audio_stream"
    assert transcript["segments"] == []
    keyframes = json.loads(
        (result["job_dir"] / "keyframes.json").read_text(encoding="utf-8"))
    assert len(keyframes["keyframes"]) >= 1, "يجب إنتاج صور رغم غياب الصوت"


def test_static_video_produces_single_scene(matrix):
    result = matrix.require("static_single_slide.mp4")
    scenes = json.loads(
        (result["job_dir"] / "scenes.json").read_text(encoding="utf-8"))
    assert len(scenes["scenes"]) == 1, \
        f"شريحة ثابتة يجب ألا تنتج قطعات، وُجد {len(scenes['scenes'])}"


def test_rotation_is_detected_and_dimensions_flip(matrix):
    result = matrix.require("rotated_90.mp4")
    metadata = json.loads(
        (result["job_dir"] / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["rotation"] in (90, 270), "لم تُكتشف بيانات الدوران"
    assert metadata["width"] == metadata["stored_height"], \
        "الأبعاد المعروضة يجب أن تنقلب عند الدوران 90/270"


def test_vfr_uses_probe_fps_not_opencv(matrix):
    result = matrix.require("vfr.mp4")
    metadata = json.loads(
        (result["job_dir"] / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["fps"] > 0
    scenes = json.loads(
        (result["job_dir"] / "scenes.json").read_text(encoding="utf-8"))
    assert len(scenes["scenes"]) >= 1


def test_tiny_video_still_produces_document(matrix):
    result = matrix.require("tiny_2s.mp4")
    assert result["docx"].exists()


def test_arabic_filename_is_handled(matrix):
    if not MANIFEST:
        pytest.skip("المصفوفة غير مولَّدة: python tools/make_test_corpus.py")
    matching = [k for k in matrix.names() if "محاضرة" in k]
    assert matching, "ملف الاسم العربي غير موجود في المصفوفة"
    matrix.require(matching[0])


# ---- 10. المصدر الصوتي الخالص ----
def test_audio_only_source_produces_a_text_document(matrix):
    """‏mp3/m4a يمرّ بالمسار كاملًا وينتج مستندًا منسّقًا بلا لقطات."""
    result = matrix.get("audio_only.m4a")
    if not result:
        pytest.skip("لا يوجد ملف صوتي في المصفوفة")
    assert result["ok"], f"فشل المصدر الصوتي: {result['error']}"

    metadata = json.loads(
        (result["job_dir"] / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["has_video"] is False
    assert metadata["duration_seconds"] > 0

    document = Document(str(result["docx"]))
    assert len(document.paragraphs) > 5, "المستند شبه فارغ"

    # لا لقطات: العقد يقول صفرًا، والمستند لا يحمل أي تسمية شكل.
    # (الشعار يبقى مضمّنًا كصورة — وهو هوية بصرية لا لقطة محتوى.)
    plan = json.loads(
        (result["job_dir"] / "plan.json").read_text(encoding="utf-8"))
    assert plan["total_figures_in"] == 0
    assert plan["total_figures_out"] == 0
    captions = [p.text for p in document.paragraphs
                if p.text.strip().startswith("شكل")]
    assert not captions, f"مستند صوتي يحمل تسميات أشكال: {captions}"
