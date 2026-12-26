"""تصحيح التفريغ ثم إعادة بناء المخرجات — بلا إعادة استخراج الصوت ولا الصور.

المرحلة 3 من خطة 18 نوفمبر (البند 1). كان تصحيح كلمةٍ أخطأها النموذج يعني
تعديل المستند يدويًّا — وإعادة التشغيل تُضيّع التعديل — أو تعديل
``transcription.json`` باليد، فيرى الاستئناف checksum مختلفًا ويعيد التفريغ كلّه
فوق التصحيح.

هنا يُحفظ التصحيح **ناتجًا رسميًّا** للمرحلة:

* ``save_artifact`` بالبصمة نفسها (‏``processing_fingerprint``) فلا يُعاد التفريغ،
  وبـ checksum جديد فلا يُعدّ الملف تالفًا.
* ``invalidate_from(MATCHING)``: بصمة الخطة لا تتبع **محتوى** التفريغ بل
  إعداده، فبلا هذا تُعاد الخطة القديمة كما هي ويضيع التصحيح بصمت.
* المقطع المصحَّح يفقد توقيت كلماته: الترجمات (‏``document/subtitles``) تبني
  البطاقة من نصّ الكلمات حين يوجد، فيعود الخطأ إلى ملف SRT وحده.
* الأصل يُحفظ مرّة واحدة، وكل تعديل يُسجَّل بما قبله وما بعده: تراجعٌ ممكن،
  ومراجعٌ يرى ما غيّره المعلّم وما كتبه النموذج.

بعد الحفظ يكفي «أكمل المعالجة»: تُعاد الخطة والمستند والترجمات من النصّ المصحَّح.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from config.schemas import TranscriptionResult
from core.exceptions import ArtifactMissingError
from core.job_state import JobManager, Stage, atomic_write_text

EDITS_DIR = "transcript_edits"
ORIGINAL_FILE = "original.json"
HISTORY_FILE = "history.jsonl"


class TranscriptEditError(ValueError):
    """تعديلٌ مرفوض — الرسالة بالعربية وتصل المستخدم كما هي."""


@dataclass(frozen=True)
class SegmentRow:
    """ما يعرضه المحرّر لكل مقطع."""
    id: int
    start: float
    end: float
    text: str
    edited: bool


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _open_job(job_dir: Path) -> JobManager:
    """يفتح المهمّة كما هي — بلا إنشاء ولا إعادة بدء.

    ``create_or_resume`` يبدأ مهمّة **جديدة** إن تغيّر المصدر أو غاب: هنا
    يمسح ذلك كل شيء. المحرّر لا يحتاج المصدر أصلًا، فيقرأ الحالة مباشرة.
    """
    from core.job_state import JobState

    state_path = Path(job_dir) / JobManager.STATE_FILENAME
    if not state_path.exists():
        raise TranscriptEditError("لا حالة مهمّة في هذا المجلد — شغّل المعالجة أولًا.")
    try:
        state = JobState(**json.loads(state_path.read_text(encoding="utf-8")))
    except Exception as exc:                            # noqa: BLE001
        raise TranscriptEditError(f"حالة المهمّة تالفة: {exc}") from exc
    if Stage.TRANSCRIPTION not in state.completed_stages:
        raise TranscriptEditError("التفريغ لم يكتمل بعد — أكمل المعالجة ثم صحّحه.")
    return JobManager(Path(job_dir), state)


def _load(job: JobManager) -> TranscriptionResult:
    try:
        return TranscriptionResult(**job.load_artifact("transcription"))
    except ArtifactMissingError as exc:
        raise TranscriptEditError(str(exc)) from exc


def _edited_ids(job_dir: Path) -> set:
    path = Path(job_dir) / EDITS_DIR / HISTORY_FILE
    ids: Dict[int, bool] = {}
    if not path.exists():
        return set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("action") == "revert_all":
            ids.clear()
        elif "segment" in entry:
            ids[int(entry["segment"])] = entry.get("after") != entry.get("original")
    return {sid for sid, changed in ids.items() if changed}


def load_segments(job_dir: Path) -> List[SegmentRow]:
    """مقاطع التفريغ للعرض. ``edited``: يختلف نصّه عمّا كتبه النموذج."""
    job = _open_job(job_dir)
    transcript = _load(job)
    edited = _edited_ids(job_dir)
    return [SegmentRow(s.id, s.start, s.end, s.text_clean or s.text_raw,
                       s.id in edited) for s in transcript.segments]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("‏", "").replace("‎", "")
                  ).strip()


def apply_edits(job_dir: Path, edits: Dict[int, str], editor: str = "") -> int:
    """يحفظ تصحيحات المقاطع ويُبطل ما بُني عليها. يعيد عدد المقاطع المتغيّرة.

    ``edits``: ‏``{رقم المقطع: النصّ الجديد}``. النصّ الفارغ مسموح — كلامٌ
    هلوس به النموذج في صمت يُحذف — لكن المقطع يبقى بتوقيته.
    """
    job_dir = Path(job_dir)
    job = _open_job(job_dir)
    transcript = _load(job)
    by_id = {s.id: s for s in transcript.segments}
    unknown = sorted(set(edits) - set(by_id))
    if unknown:
        raise TranscriptEditError(f"مقاطع غير موجودة: {unknown[:5]}")

    edits_dir = job_dir / EDITS_DIR
    edits_dir.mkdir(exist_ok=True)
    original_path = edits_dir / ORIGINAL_FILE
    if not original_path.exists():
        # الأصل مرّة واحدة: ما كتبه النموذج، لا ما بعد أوّل تصحيح.
        atomic_write_text(original_path, transcript.model_dump_json(indent=2))
    original = TranscriptionResult(**json.loads(original_path.read_text(encoding="utf-8")))
    original_text = {s.id: s.text_clean or s.text_raw for s in original.segments}

    changes = []
    for segment_id, new_text in sorted(edits.items()):
        segment = by_id[segment_id]
        before = segment.text_clean or segment.text_raw
        after = _normalize(new_text)
        if after == _normalize(before):
            continue
        segment.text_clean = after
        # ‏``text_raw`` يبقى ما كتبه النموذج: الفرق بينهما هو التصحيح نفسه.
        segment.words = []
        changes.append({"at": _now(), "segment": segment_id, "start": segment.start,
                        "before": before, "after": after,
                        "original": _normalize(original_text.get(segment_id, "")),
                        "editor": editor})
    if not changes:
        return 0

    transcript.full_text_clean = " ".join(
        (s.text_clean or s.text_raw).strip() for s in transcript.segments
        if (s.text_clean or s.text_raw).strip())
    _persist(job, transcript)
    with (edits_dir / HISTORY_FILE).open("a", encoding="utf-8") as history:
        for change in changes:
            history.write(json.dumps(change, ensure_ascii=False) + "\n")
    return len(changes)


def replace_in_texts(texts: Dict[int, str], find: str, replace: str,
                     whole_word: bool = True) -> Dict[int, str]:
    """استبدال في نصوص معطاة بلا كتابة — مسودة المحرّر قبل الحفظ (D-266).

    يعيد ``{رقم المقطع: النصّ الجديد}`` للمتغيّر فقط. الكتابة على القرص
    لا تحدث إلا بـ``apply_edits`` عند ضغط «حفظ» صراحةً، فلا حفظ تلقائي
    خفي ولا لمس لطابع المهمّة قبل قرار العميل.
    """
    find = _normalize(find)
    if not find:
        raise TranscriptEditError("اكتب ما يُستبدل.")
    pattern = re.compile(
        (r"(?<!\w)" + re.escape(find) + r"(?!\w)") if whole_word else re.escape(find))
    edits = {}
    for segment_id, text in texts.items():
        new = pattern.sub(lambda _m: replace, text)
        if new != text:
            edits[segment_id] = new
    return edits


def original_texts(job_dir: Path) -> Dict[int, str]:
    """نصّ كل مقطع كما كتبه النموذج — للتراجع كمسودة قبل الحفظ (D-266)."""
    job_dir = Path(job_dir)
    original_path = job_dir / EDITS_DIR / ORIGINAL_FILE
    if original_path.exists():
        original = TranscriptionResult(
            **json.loads(original_path.read_text(encoding="utf-8")))
        return {s.id: s.text_clean or s.text_raw for s in original.segments}
    return {row.id: row.text for row in load_segments(job_dir)}


def replace_everywhere(job_dir: Path, find: str, replace: str,
                       whole_word: bool = True, editor: str = "") -> int:
    """يستبدل مصطلحًا في كل المقاطع — اسم أخطأه النموذج في المحاضرة كلّها."""
    edits = replace_in_texts(
        {row.id: row.text for row in load_segments(job_dir)},
        find, replace, whole_word)
    return apply_edits(job_dir, edits, editor) if edits else 0


def revert_all(job_dir: Path, editor: str = "") -> bool:
    """يعيد ما كتبه النموذج. ``False`` إن لم يكن هناك تصحيح."""
    job_dir = Path(job_dir)
    original_path = job_dir / EDITS_DIR / ORIGINAL_FILE
    if not original_path.exists():
        return False
    job = _open_job(job_dir)
    original = TranscriptionResult(**json.loads(original_path.read_text(encoding="utf-8")))
    _persist(job, original)
    with (job_dir / EDITS_DIR / HISTORY_FILE).open("a", encoding="utf-8") as history:
        history.write(json.dumps({"at": _now(), "action": "revert_all",
                                  "editor": editor}, ensure_ascii=False) + "\n")
    return True


def history(job_dir: Path) -> List[dict]:
    path = Path(job_dir) / EDITS_DIR / HISTORY_FILE
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _persist(job: JobManager, transcript: TranscriptionResult) -> None:
    ref = job.state.artifacts.get("transcription")
    fingerprint: Optional[str] = ref.processing_fingerprint if ref else None
    job.save_artifact("transcription", ref.filename if ref else "transcription.json",
                      transcript.model_dump_json(indent=2),
                      processing_fingerprint=fingerprint)
    job.invalidate_from(Stage.MATCHING)


def source_media(job_dir: Path) -> Optional[Path]:
    """ملف المصدر للاستماع إلى المقطع — ``None`` إن لم يعد في مكانه."""
    try:
        state = json.loads((Path(job_dir) / JobManager.STATE_FILENAME)
                           .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    path = Path(state.get("video_path") or "")
    return path if path.is_file() else None
