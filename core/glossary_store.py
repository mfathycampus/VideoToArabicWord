"""قواميس المواد — مصطلحاتٌ بمصدرٍ معروف، لا تُحفظ إلا بموافقة.

المرحلة 3 من خطة 18 نوفمبر (البند 2). كان القاموس خانةً نصّية واحدة لكل
المقرّرات، ومصطلحات الشاشة تُحقن في الملف الحالي ثم تُنسى، وتصحيحات المعلّم
في محرّر التفريغ لا يتعلّم منها شيء. هنا:

* **قاموسٌ لكل مادة** بالاسم («رياضيات ٣»، «تدريب PowerSchool»)، يُختار
  للمعالجة فيُدمج مع ما في الخانة.
* **لكل مصطلح مصدره:** ``user`` كتبه المعلّم، ``screen`` من نصّ الشاشة،
  ``correction`` من تصحيحه للتفريغ. ما لم يكتبه لا يدخل القاموس إلا بموافقته
  (‏``candidates_for_job`` يقترح، والحفظ قرار المستخدم).
* **لا أسماء أشخاص ولا بريد:** القاموس يُحفظ ويُرسل إلى مزوّد الصياغة؛ نصّ
  الشاشة يحمل أسماء الطلاب والزملاء (قياس 17 نوفمبر 2026). يُرفض بسببه.
* **تراجع:** كل إضافة وحذف يُسجَّل، و``undo`` يعكس آخر عملية.

التخزين: ``~/.config/video_ai_doc/glossaries.json`` بجوار ``config.yaml``،
كتابةٌ ذرّية. لا شيء يغادر الجهاز.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

SOURCES = ("user", "screen", "correction")
SOURCE_LABELS = {"user": "كتبتَه", "screen": "من الشاشة", "correction": "من تصحيحك"}
#: أطول مصطلح يُقبل. ما يزيد جملةٌ لا مصطلح، و``hotwords`` محدودة (400 حرف).
MAX_TERM_CHARS = 60
#: عمليات التراجع المحفوظة لكل قاموس.
MAX_HISTORY = 200
CANDIDATES_FILE = "glossary_candidates.json"

_SPLIT = re.compile(r"[،,\n]")
_LATIN_RUN = re.compile(r"[A-Za-z][A-Za-z0-9.+#&'\-]*(?:\s+[A-Za-z0-9][A-Za-z0-9.+#&'\-]*)*")


class GlossaryError(ValueError):
    """رسالة بالعربية تصل المستخدم كما هي."""


@dataclass
class Term:
    text: str
    source: str = "user"
    added_at: str = ""
    job: str = ""


@dataclass
class Candidate:
    """مصطلحٌ مقترح من مهمّة. ``blocked`` سبب عدم صلاحيته، فارغ إن صلح."""
    text: str
    source: str
    count: int = 1
    blocked: str = ""


@dataclass
class AddResult:
    added: List[str] = field(default_factory=list)
    rejected: List[Tuple[str, str]] = field(default_factory=list)   # (المصطلح، السبب)


def default_store_path() -> Path:
    from config.settings import default_config_path

    return default_config_path().parent / "glossaries.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize(text: str) -> str:
    return " ".join((text or "").replace("‏", "").replace("‎", "").split())


def split_terms(text: str) -> List[str]:
    """«PowerSchool، Gradebook, Next» ⇒ قائمة. الفاصلة العربية واللاتينية والسطر."""
    return [t for t in (normalize(part) for part in _SPLIT.split(text or "")) if t]


def merge(*glossaries: str) -> str:
    """يدمج نصوص قواميس بلا تكرار (بلا اعتبار لحالة الأحرف)، بترتيبها."""
    seen, out = set(), []
    for glossary in glossaries:
        for term in split_terms(glossary):
            key = term.casefold()
            if key not in seen:
                seen.add(key)
                out.append(term)
    return "، ".join(out)


def rejection_reason(term: str) -> str:
    """سبب رفض المصطلح، أو ``""`` إن صلح."""
    from video.redact import looks_like_person_name, scrub_person_terms

    term = normalize(term)
    if not term:
        return "فارغ"
    if len(term) > MAX_TERM_CHARS:
        return f"أطول من {MAX_TERM_CHARS} حرفًا — جملة لا مصطلح"
    if "@" in term:
        return "بريد إلكتروني"
    if looks_like_person_name(term) or not scrub_person_terms(term):
        return "يبدو اسم شخص — القاموس يُحفظ وقد يُرسل إلى مزوّد الصياغة"
    return ""


class GlossaryStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else default_store_path()
        self._data: Dict[str, dict] = self._read()

    # ------------------------------------------------------------------
    def _read(self) -> Dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise GlossaryError(f"ملف القواميس تالف ({self.path.name}): {exc}") from exc
        return data.get("glossaries", {}) if isinstance(data, dict) else {}

    def _write(self) -> None:
        from core.job_state import atomic_write_text

        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(
            {"version": 1, "glossaries": self._data}, ensure_ascii=False, indent=2))

    def _entry(self, name: str) -> dict:
        try:
            return self._data[name]
        except KeyError:
            raise GlossaryError(f"لا قاموس باسم «{name}».") from None

    def _log(self, entry: dict, op: dict) -> None:
        history = entry.setdefault("history", [])
        history.append({"at": _now(), **op})
        del history[:-MAX_HISTORY]

    # ------------------------------------------------------------------
    def names(self) -> List[str]:
        return sorted(self._data)

    def create(self, name: str) -> None:
        name = normalize(name)
        if not name:
            raise GlossaryError("اكتب اسم المادة.")
        if name in self._data:
            raise GlossaryError(f"قاموس «{name}» موجود.")
        self._data[name] = {"created_at": _now(), "terms": [], "history": []}
        self._write()

    def delete(self, name: str) -> None:
        self._entry(name)
        del self._data[name]
        self._write()

    def terms(self, name: str) -> List[Term]:
        return [Term(**item) for item in self._entry(name).get("terms", [])]

    def add(self, name: str, texts: Sequence[str], source: str = "user",
            job: str = "") -> AddResult:
        if source not in SOURCES:
            raise GlossaryError(f"مصدر غير معروف: {source}")
        entry = self._entry(name)
        existing = {t["text"].casefold() for t in entry.get("terms", [])}
        result = AddResult()
        for raw in texts:
            for text in split_terms(raw) or [normalize(raw)]:
                reason = rejection_reason(text)
                if reason:
                    result.rejected.append((text, reason))
                elif text.casefold() in existing:
                    result.rejected.append((text, "موجود في القاموس"))
                else:
                    existing.add(text.casefold())
                    entry.setdefault("terms", []).append(
                        asdict(Term(text, source, _now(), job)))
                    result.added.append(text)
        if result.added:
            self._log(entry, {"op": "add", "terms": result.added})
            self._write()
        return result

    def remove(self, name: str, texts: Sequence[str]) -> int:
        entry = self._entry(name)
        wanted = {normalize(t).casefold() for t in texts}
        removed = [t for t in entry.get("terms", []) if t["text"].casefold() in wanted]
        if not removed:
            return 0
        entry["terms"] = [t for t in entry["terms"] if t not in removed]
        self._log(entry, {"op": "remove", "removed": removed})
        self._write()
        return len(removed)

    def undo(self, name: str) -> Optional[str]:
        """يعكس آخر إضافة أو حذف. يعيد وصفها، أو ``None`` إن لم يبقَ شيء."""
        entry = self._entry(name)
        history = entry.get("history", [])
        if not history:
            return None
        last = history.pop()
        if last["op"] == "add":
            gone = {t.casefold() for t in last["terms"]}
            entry["terms"] = [t for t in entry["terms"] if t["text"].casefold() not in gone]
            description = f"أُلغيت إضافة {len(gone)} مصطلحًا"
        else:
            entry.setdefault("terms", []).extend(last["removed"])
            description = f"أُعيد {len(last['removed'])} مصطلحًا محذوفًا"
        self._write()
        return description

    def hotwords(self, name: str) -> str:
        """نصّ القاموس كما يُدمج في ``whisper.glossary``."""
        return "، ".join(t.text for t in self.terms(name))


# ---------------------------------------------------------------------
# الاقتراحات من مهمّة — لا تُحفظ إلا بموافقة
# ---------------------------------------------------------------------
def save_screen_candidates(job_dir: Path, terms: Sequence[Tuple[str, int]]) -> None:
    """يحفظ مصطلحات الشاشة التي حُقنت في هذا الملف — اقتراحاتٍ للقاموس.

    كانت تُحقن في التفريغ ثم تُنسى (1.22.9: عمدًا، كي لا تتسرّب إلى إعداد
    المعلّم). تبقى الآن في مجلد المهمّة **اقتراحًا** يراه ويختار منه.
    """
    from core.job_state import atomic_write_text

    if not terms:
        return
    # مرشّحات خام قد تحمل أسماء/بريدًا من الشاشة — لا تُحفظ كما هي.
    from video.redact import scrub_person_terms

    cleaned = []
    for phrase, count in terms:
        kept = scrub_person_terms(str(phrase))
        if kept:
            cleaned.append([kept, int(count)])
    if not cleaned:
        return
    atomic_write_text(Path(job_dir) / CANDIDATES_FILE, json.dumps(
        {"screen": cleaned}, ensure_ascii=False, indent=2))


def correction_terms(before: str, after: str) -> List[str]:
    """عبارات لاتينية أدخلها التصحيح ولم تكن قبله.

    «نفتح باور سكول» ← «نفتح PowerSchool» ⇒ ``["PowerSchool"]``: النموذج كتبها
    بحروف عربية فصحّحها المعلّم، وهي بالضبط ما ينفع ``hotwords``.
    """
    known = {run.casefold() for run in _LATIN_RUN.findall(before or "")}
    found = []
    for run in _LATIN_RUN.findall(after or ""):
        run = run.strip(".-'")
        if run and run.casefold() not in known and run not in found:
            found.append(run)
    return found


def candidates_for_job(job_dir: Path, existing: Sequence[str] = ()) -> List[Candidate]:
    """اقتراحات القاموس من مهمّة: الشاشة وتصحيحات التفريغ، بلا ما هو موجود."""
    job_dir = Path(job_dir)
    have = {normalize(t).casefold() for t in existing}
    counts: Dict[Tuple[str, str], int] = {}
    order: List[Tuple[str, str]] = []

    def note(text: str, source: str, count: int = 1) -> None:
        text = normalize(text)
        if not text or text.casefold() in have:
            return
        key = (text, source)
        if key not in counts:
            order.append(key)
            counts[key] = 0
        counts[key] += count

    try:
        screen = json.loads((job_dir / CANDIDATES_FILE).read_text(encoding="utf-8"))
        for phrase, count in screen.get("screen", []):
            note(str(phrase), "screen", int(count or 1))
    except (OSError, ValueError, TypeError):
        pass
    from core.transcript_edit import history

    for change in history(job_dir):
        for term in correction_terms(change.get("before", ""), change.get("after", "")):
            note(term, "correction")

    # التصحيح أقوى دليلًا من الشاشة: إن ظهر المصطلح في الاثنين يُعرض تصحيحًا.
    corrected = {text.casefold() for text, source in order if source == "correction"}
    out = []
    for text, source in order:
        if source == "screen" and text.casefold() in corrected:
            continue
        out.append(Candidate(text, source, counts[(text, source)], rejection_reason(text)))
    out.sort(key=lambda c: (bool(c.blocked), c.source != "correction", -c.count))
    return out
