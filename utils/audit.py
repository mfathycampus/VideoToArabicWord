"""سجلّ التدقيق — وحقلٌ واحد فيه هو سبب وجوده كلّه.

**السؤال الذي يُسأل في كل مراجعة امتثال:** هل غادرت بيانات المحاضرة
هذا الجهاز؟ وهو سؤالٌ لا يكفي فيه قولُ «البرنامج محلّي»، لأن البرنامج
**ليس محلّيًا بالكامل**: إعادة الصياغة والحزمة التعليمية تُرسلان نصّ
التفريغ إلى مزوّد سحابي **إن اختار المستخدم ذلك**. فالجواب الصادق
يختلف من مهمّة إلى مهمّة، ولا يعرفه إلا السجلّ.

ولذلك يحمل كل سطر هنا ``text_left_device`` صراحةً، ومعه اسم المزوّد
وما أُرسل إليه. سطرٌ يقول ``false`` هو إثباتٌ قابل للتدقيق، وسطرٌ يقول
``true`` مع اسم المزوّد أصدق من صمتٍ يُفترض فيه الخير.

**الصيغة JSONL إلحاقية** لا JSON واحدًا: الملفّ ينمو بلا قراءة ما
سبق، ولا تُفسده عمليّة كتابة مقطوعة (يسقط السطر الأخير وحده لا الملفّ
كلّه)، وتقرؤه أدوات التحليل سطرًا سطرًا.

**ولا يحمل السجلّ نصّ المحاضرة إطلاقًا** — أسماء ملفّات وأزمنة وأرقام
فقط. سجلُّ تدقيق يحوي المحتوى يصير هو نفسه تسريبًا للبيانات التي
يُفترض أن يحرسها.
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import socket
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from utils.build_info import build_id
from utils.logger import logger
from version import APP_VERSION

AUDIT_FILENAME = "audit.jsonl"

#: مزوّدات تُخرج النصّ من الجهاز. ``ollama`` ليس منها — محلّي بالكامل.
#: القائمة صريحة لا مشتقّة من ``is_local``: حقلٌ يقرأه مدقّق امتثال لا
#: يجوز أن يعتمد على صفةٍ قد يغيّرها تعديلٌ في وحدة أخرى بلا انتباه.
CLOUD_PROVIDERS = {"anthropic", "maeen_managed", "openai",
                   "openai_compatible", "azure_openai", "cohere"}


def default_audit_dir() -> Path:
    """مجلد السجلّ المركزي — يجمع كل مهامّ الجهاز في ملفّ واحد.

    تجاوز البيئة للاختبار من المصدر فقط: في النسخة المبنية يستطيع
    مستخدمٌ عادي تحويل السجلّ إلى مجلد يملكه فيُخفيه عن مسؤول الامتثال.
    """
    import sys
    override = ("" if getattr(sys, "frozen", False)
                else os.environ.get("VTAD_AUDIT_DIR", "").strip())
    if override:
        return Path(override)
    return Path.home() / ".config" / "video_ai_doc" / "audit"


@dataclass
class AuditRecord:
    """سطرٌ واحد. الحقول مسطّحة عمدًا ليقرأها Excel بلا معالجة."""
    source_name: str = ""
    #: ``audio`` | ``video`` من ميتاداتا المصدر الفعلية، فارغ قبل قراءتها.
    source_type: str = ""
    source_bytes: int = 0
    duration_seconds: float = 0.0
    job_dir: str = ""
    outputs: List[str] = field(default_factory=list)
    engine: str = ""
    model: str = ""
    #: القرار المُدقَّق — يُملأ من سجلّ الخروج الفعلي عند نهاية المهمّة
    #: لا من الإعداد عند بدايتها (ADR-020).
    text_left_device: Optional[bool] = None
    cloud_providers: List[str] = field(default_factory=list)
    #: مزوّدات **مسموح بها** في الإعداد — نيّة لا شهادة. تُذكر لأن
    #: الفرق بينها وبين ``cloud_providers`` هو نفسه معلومة تدقيق:
    #: «كان مسموحًا ولم يُستعمل».
    permitted_providers: List[str] = field(default_factory=list)
    #: حاول الإرسال وفشل قبل أن يغادر شيء. ليس خرقًا، لكنه ليس صمتًا.
    attempted_no_egress: bool = False
    #: لقطات شاشة غادرت الجهاز. يجب أن يبقى صفرًا دائمًا بعد قرار
    #: النص-فقط؛ أي قيمة موجبة خرقٌ يُرصد هنا لا يُخفى.
    images_left_device: int = 0
    #: حالة الخروج ثلاثية صراحةً (1.23.0): ``sent`` | ``not_sent`` | ``unknown``.
    #: ‏``text_left_device`` يبقى للتوافق، لكنه عند تعذّر القياس تقديرٌ
    #: تحفّظي («ربما خرج») لا شهادة — ومن يقرأ السجلّ يعتمد هذا الحقل.
    egress_status: str = "pending"
    status: str = "started"          # started | completed | failed | cancelled
    error: str = ""
    elapsed_seconds: float = 0.0
    #: زمن كل مرحلة بالثواني — يجيب «أين ذهبت الساعة والنصف؟» بلا تخمين.
    #: رُصد: 99 دقيقة لتسجيل 49 دقيقة، منها 75 للتفريغ وحده، ولم يكن
    #: ذلك ظاهرًا إلا لمن قرأ app.log.
    stage_seconds: Dict[str, float] = field(default_factory=dict)
    #: ما خرج فعلًا: عدد الطلبات وفئات ما حُذف قبل الإرسال وبصمة
    #: المحتوى المنقّى — تدقيق بلا محتوى.
    egress_requests: int = 0
    egress_categories: Dict[str, int] = field(default_factory=dict)
    egress_content_sha256: str = ""
    #: إخفاء الأسماء مفعّل: أسماء الملفات والمخرجات تُنقّى بالأسماء أيضًا.
    anonymize_names: bool = False

    def as_line(self) -> Dict:
        from video.sensitive import scrub_sensitive_text

        def clean(value):
            # السجل يُشارك للامتثال: الأسماء تُنقّى دائمًا لا بشرط إعداد.
            return scrub_sensitive_text(value, detect_names=True)

        return {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "app_version": APP_VERSION,
            "build": build_id(),
            # هوية الجهاز بصمة لا اسمًا صريحًا في سجلّ يُشارك للامتثال.
            "user": _identity_hash(_current_user()),
            "host": _identity_hash(_hostname()),
            "os": f"{platform.system()} {platform.release()}",
            # D-374: السطر الخام نفسه في مجلد المهمة يُقرأ كعميل،
            # فلا مسار ولا اسم ملف صريح فيه أصلًا — بصمة كما التصدير،
            # لا تنقية عند التصدير وحدها وتاريخ خام باقٍ على القرص.
            "source_name": (_identity_hash(self.source_name)
                            if self.source_name else ""),
            "source_type": self.source_type,
            "source_bytes": self.source_bytes,
            "duration_seconds": round(self.duration_seconds, 2),
            "job_dir": (_identity_hash(self.job_dir)
                        if self.job_dir else ""),
            "outputs": [_identity_hash(o) if o else ""
                        for o in self.outputs],
            # B3 v1.30.32: اسم المحرك/النموذج الداخلي مكتوب في
            # audit مجلد المهمة الذي يقرأه العميل. الوصف العام يثبت
            # أن التفريغ محلي بلا تسمية مزوّد/نموذج.
            "engine": "محرك محلي" if self.engine else "",
            "model": "نموذج محلي" if self.model else "",
            "text_left_device": self.text_left_device,
            "cloud_providers": self.cloud_providers,
            "permitted_providers": self.permitted_providers,
            "attempted_no_egress": self.attempted_no_egress,
            "images_left_device": self.images_left_device,
            "egress_status": self.egress_status,
            "egress_requests": self.egress_requests,
            "egress_categories": self.egress_categories,
            "egress_content_sha256": self.egress_content_sha256,
            "status": self.status,
            "error": clean(self.error[:300]),
            "elapsed_seconds": round(self.elapsed_seconds, 1),
            "stage_seconds": self.stage_seconds,
        }


def _identity_hash(value: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(
        str(value).encode("utf-8")).hexdigest()[:12]


def _current_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        # ``getuser`` يرمي على حساب خدمة بلا متغيّرات بيئة — وهو
        # بالضبط الحساب الذي تعمل تحته مهمّة مجدولة ليلًا.
        return os.environ.get("USERNAME") or os.environ.get("USER") or "?"


def _hostname() -> str:
    try:
        return socket.gethostname()
    except Exception:
        return "?"


def cloud_providers_in_use(config) -> List[str]:
    """أسماء المزوّدات السحابية المفعّلة فعلًا في هذا الإعداد.

    الشرط مزدوج: مُفعَّلة **و** سحابية. إعادة صياغة معطّلة بمزوّد
    ``anthropic`` لا تُخرج حرفًا، وعدّها هنا يُنتج سجلًّا يقول إن النصّ
    غادر الجهاز وهو لم يغادر — وهذا أسوأ من لا سجلّ.
    """
    names: List[str] = []
    document = getattr(config, "document", None)
    translation = bool(
        getattr(document, "translate_to", None)
        and getattr(document, "export_subtitles", True))
    for section in ("rewrite", "study"):
        settings = getattr(config, section, None)
        if settings is None:
            continue
        # الترجمة تستعمل مزوّد الحزمة التعليمية ولو الحزمة معطّلة،
        # فهي مسار خروج مستقل يجب أن يظهر في «المسموح» وفحص السياسة.
        if not getattr(settings, "enabled", False) and not (
                section == "study" and translation):
            continue
        provider = str(getattr(settings, "provider", "")).strip().lower()
        cloud = provider in CLOUD_PROVIDERS
        if provider == "ollama":
            # 1.23.0: Ollama على جهاز آخر خروجٌ كأي مزوّد سحابي.
            from ai.providers import is_loopback_url

            base = str(getattr(settings, "base_url", "") or "")
            cloud = bool(base) and not is_loopback_url(base)
        if cloud and provider not in names:
            names.append(provider)
    return names


#: حدّ نمو السجلّ المركزي/المهمة: عند تجاوزه يُدوَّر إلى ``audit.1.jsonl``
#: (نسخة سابقة واحدة) فلا يمتلئ القرص صمتًا ولا يضيع التاريخ كله.
MAX_AUDIT_BYTES = 10 * 1024 * 1024


def _last_line_hash(path: Path) -> str:
    """بصمة آخر سطر صالح — سلسلة سلامة تكشف حذف/تعديل سطر سابق."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            handle.seek(max(0, size - 65536))
            tail = handle.read().decode("utf-8", "replace")
        for line in reversed(tail.splitlines()):
            try:
                data = json.loads(line)
            except Exception:
                continue
            return str(data.get("line_hash") or "")
    except Exception:
        pass
    return ""


def _sanitize_history(path: Path) -> None:
    """ينقّي سطورًا قديمة خامًا في مكانها عند أول كتابة تالية.

    D-374 على v1.30.31: audit المهمة احتفظ بسطور 1.30.30 بمسارات
    وأسماء صريحة رغم تنقية التصدير. التاريخ على القرص هو التسريب،
    فيُعاد كتابته منقّى ببصمات وسلسلة سلامة جديدة؛ سطر تالف يسقط.
    """
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    rows = []
    dirty = False
    for line in lines:
        try:
            row = json.loads(line)
        except Exception:
            dirty = True
            continue
        if not isinstance(row, dict):
            dirty = True
            continue
        clean = _sanitize_export_row(row)
        # التصدير يعمّم أسماء المزوّدين؛ السجل الداخلي يبقيها للامتثال.
        for key in ("cloud_providers", "permitted_providers"):
            if key in row:
                clean[key] = row[key]
        if any(clean.get(k) != row.get(k) for k in
               ("user", "host", "source_name", "job_dir", "outputs",
                "error")):
            dirty = True
        rows.append(clean)
    if not dirty:
        return
    import hashlib

    prev = ""
    out = []
    for row in rows:
        row = {k: v for k, v in row.items()
               if k not in ("prev_hash", "line_hash")}
        row["prev_hash"] = prev
        canonical = json.dumps(row, ensure_ascii=False, sort_keys=True)
        row["line_hash"] = hashlib.sha256(
            canonical.encode("utf-8")).hexdigest()
        prev = row["line_hash"]
        out.append(json.dumps(row, ensure_ascii=False))
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(out) + ("\n" if out else ""), encoding="utf-8")
    os.replace(tmp, path)


def _append_line(directory: Path, payload: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    try:
        directory.chmod(0o700)
    except OSError:
        pass
    path = directory / AUDIT_FILENAME
    if path.is_file() and path.stat().st_size >= MAX_AUDIT_BYTES:
        os.replace(path, directory / "audit.1.jsonl")
        _sanitize_history(directory / "audit.1.jsonl")
    elif path.is_file():
        _sanitize_history(path)
    import hashlib
    body = dict(payload)
    body["prev_hash"] = _last_line_hash(path)
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True)
    body["line_hash"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(body, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def write(record: AuditRecord, *extra_dirs: Optional[Path]) -> List[Path]:
    """يُلحق السطر بالسجلّ المركزي وبكل مجلد إضافي. لا يرمي أبدًا."""
    payload = record.as_line()
    written: List[Path] = []
    seen = set()
    targets = [default_audit_dir(), *[Path(d) for d in extra_dirs if d]]
    for directory in targets:
        try:
            key = str(Path(directory).resolve())
        except OSError:
            key = str(directory)
        if key in seen:
            continue
        seen.add(key)
        try:
            written.append(_append_line(Path(directory), payload))
        except Exception as exc:
            logger.warning(f"تعذّرت كتابة سجلّ التدقيق في {directory}: {exc}")
    return written


#: حقول لا تُنقّى نصيًا عند التصدير: بصمات/طوابع/حالات ثابتة لا هوية فيها.
_EXPORT_KEEP = {"at", "app_version", "build", "os", "source_type",
                "egress_status", "status", "line_hash", "prev_hash",
                "egress_content_sha256", "engine", "model"}


def _sanitize_export_row(row: dict) -> dict:
    """صف سجلّ ← صف آمن للمشاركة، ولو كُتب قبل تنقية اليوم.

    D-305 حيًّا على v1.30.30: التصدير كان ينسخ الصفوف حرفيًا فسرّب
    التاريخ القديم مسارات ``C:\\Users\\Admin\\...`` كاملة واسم
    المستخدم واسم الجهاز وأسماء ملفات قديمة، بينما السطر الجديد
    نظيف. حدّ المشاركة هو التصدير، فالتنقية هنا على كل صف: هوية
    بصمة، ومسارات/أسماء منقّاة، واسم مستخدم/جهاز هذا الجهاز يُحذف
    أينما ظهر داخل أي قيمة (اسم ملف/رسالة خطأ).
    """
    import re

    from video.sensitive import scrub_sensitive_text

    literals = [v for v in (_current_user(), _hostname())
                if v and v != "?" and len(v) >= 3]

    def clean(value, *, path_field: bool = False):
        if isinstance(value, str):
            # حقل مسار كامل: يُحذف كله؛ تنقية نمطية تترك شطر اسم
            # بعد مسافة في اسم مجلد («...\\سارة التجريبية»).
            if path_field and ("\\" in value or "/" in value):
                return "[مسار محذوف]"
            for literal in literals:
                value = re.sub(re.escape(literal), "[محذوف]", value,
                               flags=re.I)
            return scrub_sensitive_text(value, detect_names=True)
        if isinstance(value, list):
            return [clean(v, path_field=path_field) for v in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        return value

    out: dict = {}
    for key, value in row.items():
        if key in ("user", "host", "source_name", "job_dir"):
            # D-324: اسم المصدر ومجلد المهمة بصمة لا نص صريح في CSV
            # يُشارك للامتثال — التمييز/العدّ يبقى والهوية لا تخرج.
            # يشمل الصفوف القديمة الصريحة عند كل تصدير.
            text = str(value or "")
            out[key] = text if text.startswith("sha256:") or not text \
                else _identity_hash(text)
        elif key == "outputs":
            # أسماء المخرجات تحمل عنوان المصدر نفسه غالبًا.
            values = value if isinstance(value, list) else [value]
            out[key] = [_identity_hash(str(v)) if str(v or "") else ""
                        for v in values]
        elif key in ("cloud_providers", "permitted_providers"):
            # لا اسم مزوّد صريح في ملف يُشارك (قاعدة محمد)؛ العدد
            # والفرق مسموح/مستعمل يبقيان بلا هوية المزوّد. بصمة اسم
            # معروف قابلة للتخمين، فالوصف العام أصدق أمنًا.
            values = value if isinstance(value, list) else [value]
            out[key] = ["مزود سحابي" for v in values if str(v or "")]
        elif key in _EXPORT_KEEP:
            out[key] = value
        else:
            out[key] = clean(value, path_field=key in ("job_dir", "outputs"))
    return out


def export_csv(directory: Optional[Path] = None) -> Optional[Path]:
    """يصدّر السجلّ المركزي CSV يفتحه Excel — لمسؤول الامتثال."""
    import csv
    source = (Path(directory) if directory else default_audit_dir()) / AUDIT_FILENAME
    if not source.is_file():
        return None
    rows = []
    fields: List[str] = []
    for line in source.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        rows.append(_sanitize_export_row(row))
        for key in row:
            if key not in fields:
                fields.append(key)
    target = source.with_name("audit.csv")
    with open(target, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: (json.dumps(v, ensure_ascii=False)
                                 if isinstance(v, (list, dict)) else v)
                             for k, v in row.items()})
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def _writable(directory: Path) -> bool:
    """هل يُكتب السجلّ هنا؟ يُفتح الملفّ للإلحاق بلا كتابة شيء."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with open(directory / AUDIT_FILENAME, "a", encoding="utf-8"):
            pass
        return True
    except Exception:                                 # noqa: BLE001
        return False


def _required_by_policy(config) -> bool:
    return "require_audit_log" in (getattr(config, "policy_locked", {}) or {})


def preflight(config, job_dir: Optional[Path]) -> None:
    """سياسةٌ تُلزم السجلّ + سحابةٌ مسموحة ⇒ موضع كتابة مضمون **قبل** أي إرسال.

    1.20.0: الكتابة تجري في نهاية المهمّة ولا ترمي — فمجلدٌ للقراءة فقط
    كان يعني إرسالًا بلا شهادة رغم أن الجهة فرضت الشهادة. الفحص هنا قبل
    البدء، حين ما زال المنع ممكنًا.
    """
    if not (_required_by_policy(config) and cloud_providers_in_use(config)):
        return
    targets = [default_audit_dir()] + ([Path(job_dir)] if job_dir else [])
    if any(_writable(d) for d in targets):
        return
    from core.exceptions import AuditLogUnavailableError
    raise AuditLogUnavailableError(
        "سياسة الجهاز تُلزم سجلّ التدقيق، ولا يمكن الكتابة في "
        f"{targets[0]} ولا في مجلد المهمة — لن يُرسل شيء إلى مزوّد سحابي بلا "
        "سجلّ. أصلح صلاحيات المجلد، أو عطّل إعادة الصياغة السحابية لهذه المهمة.")


def _gate(targets: List[Path]) -> None:
    """يُستدعى قبل كل طلب سحابي حين تُلزم السياسة السجلّ: لا موضع ⇒ لا إرسال."""
    if any(_writable(d) for d in targets):
        return
    from ai.providers import FatalProviderError
    raise FatalProviderError(
        "سياسة الجهاز تُلزم سجلّ التدقيق ولم يعد ممكنًا الكتابة فيه — "
        "أُوقف الإرسال إلى المزوّد السحابي.")


@contextmanager
def record_job(config, source: Path, job_dir: Optional[Path] = None,
               enabled: bool = True):
    """يسجّل مهمّة من بدايتها إلى نهايتها مهما كانت نهايتها.

    ``finally`` لا ``else``: مهمّة أُلغيت أو سقطت **يجب** أن تُسجَّل.
    السجلّ الذي لا يحوي إلا النجاحات لا يصلح للتدقيق أصلًا — وأوّل ما
    يُسأل عنه هو ما لم ينجح.
    """
    from ai import providers as provider_layer

    preflight(config, job_dir)
    # الصفحة البيضاء أولًا: ما يُسجَّل بعدها هو ما جرى في هذه المهمّة.
    provider_layer.reset_egress()
    # 1.20.1: الفحص المسبق لا يكفي — القرص قد يمتلئ أو يُنزع منتصف المهمّة.
    # حين تُلزم السياسة السجلّ يُعاد الفحص عند حدود الشبكة قبل **كل** طلب.
    targets = [default_audit_dir()] + ([Path(job_dir)] if job_dir else [])
    if _required_by_policy(config):
        provider_layer.set_egress_gate(lambda: _gate(targets))

    permitted = cloud_providers_in_use(config)
    record = AuditRecord(
        source_name=Path(source).name,
        permitted_providers=permitted,
        cloud_providers=[],
        text_left_device=False,
        engine=str(getattr(getattr(config, "whisper", None), "engine", "")),
        model=str(getattr(getattr(config, "whisper", None), "model_size", "")),
        job_dir=str(job_dir or ""),
        anonymize_names=bool(getattr(
            getattr(config, "document", None), "anonymize_names", False)))
    try:
        record.source_bytes = Path(source).stat().st_size
    except Exception:
        pass

    started = time.monotonic()
    if enabled or permitted:
        # سطر بدء قبل أي إرسال: قتل البرنامج أثناء المهمة لا يمحو
        # الشهادة، والسطر الختامي يليه عند النهاية الطبيعية.
        record.egress_status = "pending"
        write(record, Path(record.job_dir) if record.job_dir else None)
    try:
        yield record
        if record.status == "started":
            record.status = "completed"
    except BaseException as exc:                      # noqa: BLE001
        record.status = ("cancelled"
                         if type(exc).__name__ == "PipelineCancelledError"
                         else "failed")
        record.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        provider_layer.set_egress_gate(None)
        record.elapsed_seconds = time.monotonic() - started
        # الحقيقة تُقرأ من حدود الشبكة عند النهاية — حتى عند السقوط:
        # مهمّة أرسلت ثم سقطت **أرسلت**، وإغفال ذلك أخطر من إغفال نجاح.
        try:
            egress = provider_layer.egress_report()
            record.text_left_device = bool(egress["sent"])
            record.cloud_providers = list(egress["providers"])
            record.attempted_no_egress = bool(
                egress["attempts"]) and not egress["sent"]
            record.images_left_device = int(egress.get("images", 0))
            record.egress_requests = int(egress.get("requests", 0))
            record.egress_categories = dict(egress.get("categories", {}))
            record.egress_content_sha256 = str(
                egress.get("content_sha256", ""))
            record.egress_status = (
                "sent" if record.text_left_device or record.images_left_device
                else "not_sent")
        except Exception as exc:
            logger.warning(f"تعذّرت قراءة سجلّ الخروج: {exc}")
            # لا نعرف ⇒ لا نفترض أنه لم يخرج شيء. 1.20.1: كان السطر يقول
            # ``text_left_device: false`` في هذه الحال — شهادةٌ كاذبة. الآن
            # «ربما خرج» متى سُمح بمزوّد سحابي، والسبب في ``error``.
            record.text_left_device = bool(record.permitted_providers)
            record.cloud_providers = list(record.permitted_providers)
            # بلا مزوّد سحابي مسموح لا طريق للخروج أصلًا — ``not_sent`` صادقة.
            record.egress_status = ("unknown" if record.permitted_providers
                                    else "not_sent")
            note = f"egress_unknown: {type(exc).__name__}"
            record.error = f"{record.error} | {note}" if record.error else note
            left = True
        else:
            left = bool(record.text_left_device or record.images_left_device)
        # 1.20.0: «كل إرسال فعلي يُسجَّل» — وعدٌ لا يتوقّف على خيار السجلّ
        # العام. المهمّة المحلّية بلا سجلّ إن عطّله المستخدم؛ ما خرج يُسجَّل.
        if enabled or left or record.attempted_no_egress \
                or record.permitted_providers:
            written = write(record, Path(record.job_dir) if record.job_dir else None)
            if left and not written:
                logger.error("خرجت بيانات إلى مزوّد سحابي وتعذّرت كتابة سجلّ "
                             "التدقيق في كل المواضع.")
