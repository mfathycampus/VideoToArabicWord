"""الدليل: كل رحلةٍ مسجَّلة إجراءٌ فيه، ومنه Word وPDF وصفحة ويب وإنفوجرافيك.

كما في WebDoc:

* **تسجيل رحلة أخرى يضيف إجراءً إلى الدليل نفسه**، وتسجيلها ثانيةً بالاسم
  نفسه يستبدل التسجيل الأقدم. الدليل هو كل رحلةٍ حالية، إجراءٌ لكلٍّ منها.
* **تعديل نصّ خطوة** يبقى فوق ما كُتب آليًّا ويعبر إعادة الإخراج؛ ومسح
  التعديل يعيد النصّ المولَّد. و**حذف الصورة من خطوة** حين لا تضيف شيئًا.
* **الإنفوجرافيك صورةٌ واحدة لكل رحلة** — لا رحلتان في صورة — بعنوانٍ وأسماء
  أنظمةٍ يغيّرها الشخص («نظام نور» بدل اسم البرنامج) وتُحفظ للمرة القادمة.

البنية على القرص (كلّها داخل مجلد الدليل)::

    <الدليل>/
      guide.json                 العنوان واللغة وترتيب الرحلات والتعديلات
      journeys/<id>/recording.json + shots/*.png   الرحلة الخام
      keyframes/*.png            صور الخطوات المرقّمة (للمستند والويب)
      <الدليل>.docx / .html / .pdf
      infographics/<الإجراء>.png و.html
      plan.json                  خطة المستند (للتدقيق وإعادة البناء)

لا نموذج لغوي ولا اتصال: الجملة محدَّدة تمامًا بما رُصد.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Dict, List, Optional

from screenguide import prose
from screenguide.model import Recording

GUIDES_FOLDER = "أدلة خطوة بخطوة"
GUIDE_SCHEMA = "1.0"
#: الصيغ التي يكتبها الدليل بجانب Word. ‏pdf يحتاج Word أو LibreOffice، وغيابهما
#: سطرٌ في السجلّ لا فشل.
GUIDE_FORMATS = ("html", "pdf")

Log = Callable[[str], None]
logger = logging.getLogger(__name__)
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def guides_root(output_dir: Path) -> Path:
    return Path(output_dir) / GUIDES_FOLDER


_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def safe_name(text: str, fallback: str = "دليل") -> str:
    """اسمٌ صالح لمجلد أو ملف على ويندوز، بالعربية كما هو."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", text or "").strip().strip(".")
    name = re.sub(r"\s+", " ", name)[:80].strip().rstrip(".")
    name = name or fallback
    if name.split(".")[0].upper() in _RESERVED:
        stem, dot, ext = name.partition(".")
        name = f"{stem} ـ دليل{dot}{ext}"
    return name


def list_guides(output_dir: Path) -> List[str]:
    root = guides_root(output_dir)
    if not root.is_dir():
        return []
    names = []
    for child in sorted(root.iterdir()):
        if (child / "guide.json").is_file():
            try:
                names.append(json.loads((child / "guide.json").read_text(
                    encoding="utf-8")).get("title") or child.name)
            except Exception:
                names.append(child.name)
    return names


@dataclass
class StepEdit:
    #: نصٌّ يحلّ محلّ المولَّد في كل الصيغ. فارغ = النصّ المولَّد.
    text: str = ""
    no_picture: bool = False
    deleted: bool = False

    def to_dict(self) -> dict:
        return {k: v for k, v in (("text", self.text), ("no_picture", self.no_picture),
                                  ("deleted", self.deleted)) if v}

    @property
    def empty(self) -> bool:
        return not (self.text.strip() or self.no_picture or self.deleted)


@dataclass
class GuideStep:
    """خطوةٌ كما تظهر في الدليل، بعد التعديلات وإعادة الترقيم."""
    number: int
    original_index: int
    text: str
    generated: str
    result: Optional[str]
    picture: Optional[Path]
    box: Optional[tuple]
    group: Optional[str]
    edited: bool = False


@dataclass
class Journey:
    recording: Recording
    folder: Path

    @property
    def id(self) -> str:
        return self.recording.id


@dataclass
class Guide:
    folder: Path
    title: str
    language: str = "ar"
    order: List[str] = field(default_factory=list)
    #: ‏``journey_id -> {step_index(str): StepEdit}``
    edits: Dict[str, Dict[str, StepEdit]] = field(default_factory=dict)
    #: ‏``journey_id -> عنوان الإنفوجرافيك``
    poster_titles: Dict[str, str] = field(default_factory=dict)
    #: ‏``اسم البرنامج كما رُصد -> الاسم الذي يُطبع`` («chrome» ← «نظام نور»).
    systems: Dict[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------ تحميل/حفظ
    @classmethod
    def open(cls, output_dir: Path, title: str, language: str = "ar") -> "Guide":
        root = guides_root(output_dir)
        wanted = (title or "").strip()
        folder = None
        if root.is_dir():
            for child in sorted(root.iterdir()):
                state = child / "guide.json"
                if child.is_dir() and state.is_file():
                    try:
                        raw = json.loads(state.read_text(encoding="utf-8"))
                    except Exception:
                        if child.name == safe_name(title):
                            raise ValueError(
                                f"ملف الدليل تالف: {state} — لم يُمسّ شيء؛ "
                                "أصلحه أو انقله ثم أعد المحاولة.") from None
                        continue
                    if isinstance(raw, dict) and str(raw.get("title") or "").strip() == wanted:
                        folder = child
                        break
        if folder is None:
            base = safe_name(title)
            folder = root / base
            suffix = 2
            while (folder / "guide.json").is_file():
                folder = root / f"{base} ({suffix})"
                suffix += 1
        guide = cls(folder=folder, title=wanted or folder.name, language=language)
        path = folder / "guide.json"
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception as error:
                raise ValueError(
                    f"ملف الدليل تالف: {path} — لم يُمسّ شيء؛ أصلحه أو انقله "
                    "ثم أعد المحاولة.") from error
            if not isinstance(raw, dict):
                raise ValueError(f"ملف الدليل تالف: {path}")
            guide.title = str(raw.get("title") or guide.title)
            guide.language = "en" if str(raw.get("language") or "").startswith("en") else "ar"
            order = raw.get("journeys")
            seen = set()
            guide.order = []
            for item in order if isinstance(order, list) else []:
                jid = str(item)
                if _ID.fullmatch(jid) and jid not in seen:
                    seen.add(jid)
                    guide.order.append(jid)
            guide.edits = {}
            edits = raw.get("edits")
            if isinstance(edits, dict):
                for jid, steps in edits.items():
                    if not _ID.fullmatch(str(jid)) or not isinstance(steps, dict):
                        continue
                    clean = {}
                    for key, value in steps.items():
                        if re.fullmatch(r"\d+", str(key)) and isinstance(value, dict):
                            clean[str(key)] = StepEdit(
                                text=str(value.get("text") or "")[:500],
                                no_picture=bool(value.get("no_picture")),
                                deleted=bool(value.get("deleted")))
                    guide.edits[str(jid)] = clean
            posters = raw.get("poster_titles")
            guide.poster_titles = (
                {str(k): str(v)[:300] for k, v in posters.items()
                 if _ID.fullmatch(str(k)) and isinstance(v, str)}
                if isinstance(posters, dict) else {})
            systems = raw.get("systems")
            guide.systems = (
                {str(k)[:200]: str(v)[:200] for k, v in systems.items()
                 if isinstance(v, str) and v.strip()}
                if isinstance(systems, dict) else {})
        else:
            guide.save()
        return guide

    def save(self) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        # حذف خطوة/صورتها من المراجعة يحذف الأصل، لا يخفيه فقط.
        for jid, edits in list(self.edits.items()):
            if not _ID.fullmatch(str(jid)):
                continue
            folder = self.new_journey_folder(jid)
            try:
                recording = Recording.load(folder)
            except Exception:
                continue
            for step in recording.steps:
                edit = edits.get(str(step.index))
                if edit and (edit.deleted or edit.no_picture) and step.shot:
                    base = folder.resolve()
                    shot = (base / step.shot).resolve()
                    if shot.is_relative_to(base):
                        shot.unlink(missing_ok=True)
        data = {
            "schema_version": GUIDE_SCHEMA,
            "title": self.title,
            "language": self.language,
            "journeys": self.order,
            "edits": {jid: {k: e.to_dict() for k, e in steps.items() if not e.empty}
                      for jid, steps in self.edits.items()},
            "poster_titles": {k: v for k, v in self.poster_titles.items() if v.strip()},
            "systems": {k: v for k, v in self.systems.items() if v.strip()},
        }
        data["edits"] = {k: v for k, v in data["edits"].items() if v}
        path = self.folder / "guide.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

    # ------------------------------------------------------------- الرحلات
    def new_journey_folder(self, recording_id: str) -> Path:
        return self.folder / "journeys" / recording_id

    def journeys(self) -> List[Journey]:
        out: List[Journey] = []
        for jid in self.order:
            if not _ID.fullmatch(str(jid)):
                continue
            folder = self.new_journey_folder(jid)
            try:
                out.append(Journey(Recording.load(folder), folder))
            except Exception:
                logger.exception("screen guide: unreadable journey %s", folder)
                continue
        return out

    def add(self, recording: Recording) -> Optional[str]:
        """يضيف رحلةً مسجَّلة؛ ويعيد عنوان رحلةٍ استُبدلت إن كان لها الاسم نفسه."""
        if not _ID.fullmatch(str(recording.id)):
            raise ValueError("معرف رحلة غير آمن")
        replaced = None
        key = _key(recording.title)
        for journey in self.journeys():
            if journey.id != recording.id and _key(journey.recording.title) == key:
                replaced = journey.recording.title
                self.remove(journey.id)
        if recording.id not in self.order:
            self.order.append(recording.id)
        self.save()
        return replaced

    def remove(self, journey_id: str) -> None:
        if journey_id in self.order:
            self.order.remove(journey_id)
        self.edits.pop(journey_id, None)
        self.poster_titles.pop(journey_id, None)
        if _ID.fullmatch(str(journey_id)):
            folder = self.new_journey_folder(journey_id)
            if folder.is_symlink():
                folder.unlink()
            else:
                shutil.rmtree(folder, ignore_errors=True)
        self.save()

    def edit(self, journey_id: str, index: int) -> StepEdit:
        return self.edits.setdefault(journey_id, {}).setdefault(str(index), StepEdit())

    # ------------------------------------------------------------- الخطوات
    def system_name(self, app: Optional[str]) -> Optional[str]:
        if not app:
            return None
        return (self.systems.get(app) or "").strip() or app

    def steps(self, journey: Journey) -> List[GuideStep]:
        """خطوات الرحلة كما تُطبع: التعديلات مطبَّقة والمحذوف خارجها، مُعاد ترقيمها."""
        recording = journey.recording
        generated = prose.instructions(recording, systems=self.systems)
        edits = self.edits.get(journey.id, {})
        out: List[GuideStep] = []
        for step, text in zip(recording.steps, generated):
            edit = edits.get(str(step.index)) or StepEdit()
            if edit.deleted:
                continue
            picture = None
            if step.shot and not edit.no_picture:
                base = journey.folder.resolve()
                candidate = (base / step.shot).resolve()
                if candidate.is_relative_to(base) and candidate.is_file():
                    picture = candidate
            out.append(GuideStep(
                number=len(out) + 1, original_index=step.index,
                text=edit.text.strip() or text, generated=text,
                result=prose.outcome(step, recording.language, systems=self.systems), picture=picture,
                box=step.box, group=self.system_name(step.app),
                edited=bool(edit.text.strip())))
        return out


def _key(title: str) -> str:
    return " ".join((title or "").split()).casefold()


# ===================================================================== الإخراج
@dataclass
class GuideOutputs:
    docx: Optional[Path] = None
    others: List[Path] = field(default_factory=list)
    infographics: List[Path] = field(default_factory=list)
    procedures: int = 0
    steps: int = 0

    @property
    def all(self) -> List[Path]:
        return [p for p in [self.docx, *self.others, *self.infographics] if p]


def build_plan(guide: Guide, images_dir: Path, log: Optional[Log] = None):
    """الدليل ← ``DocumentPlan``: إجراءٌ لكل رحلة، وخطواتٌ مرقّمة بصورها.

    تعيد ``(plan, عدد الخطوات)``. تكتب صور الخطوات المعلَّمة في ``images_dir``.
    """
    from config.schemas import DocumentBlock, DocumentPlan, DocumentSection
    from screenguide.pictures import annotate

    ar = guide.language == "ar"
    images_dir.mkdir(parents=True, exist_ok=True)
    for old in images_dir.glob("*.png"):
        old.unlink(missing_ok=True)

    sections: List[DocumentSection] = []
    image_id = 0
    total_steps = 0
    for number, journey in enumerate(guide.journeys(), start=1):
        steps = guide.steps(journey)
        if not steps:
            continue
        recording = journey.recording
        blocks: List[DocumentBlock] = []
        remaining = {s.original_index for s in steps}
        first_kept = bool(recording.steps) and recording.steps[0].index in remaining
        last_kept = bool(recording.steps) and recording.steps[-1].index in remaining
        start = prose.start_line(recording) if first_kept else None
        if start:
            if recording.steps and recording.steps[0].app:
                app = recording.steps[0].app
                start = start.replace(prose.q(app, guide.language),
                                      prose.q(guide.system_name(app), guide.language))
            blocks.append(DocumentBlock(kind="paragraph", text=start))
        for step in steps:
            text = step.text if not step.result or step.edited else f"{step.text} {step.result}"
            blocks.append(DocumentBlock(kind="step", text=text))
            if step.picture is None:
                continue
            name = f"j{number:02d}-s{step.number:03d}.png"
            try:
                annotate(step.picture, step.box, step.number, images_dir / name)
            except Exception:
                logger.exception("screen guide: corrupt shot %s", step.picture)
                if log:
                    log(f"تحذير: صورة الخطوة {step.number} تالفة — كُتبت بلا صورة.")
                continue
            image_id += 1
            # التعليق رقم الخطوة وحده: نصّها فوق الصورة مباشرةً، وتكراره تحتها
            # ضجيج. ويبقى فهرس الأشكال والنصّ البديل مفهومين.
            caption = (f"الخطوة {step.number}: {step.text[:120]}" if ar
                       else f"Step {step.number}: {step.text[:120]}")
            blocks.append(DocumentBlock(kind="figure", image_id=image_id,
                                        image_filename=name, caption=caption))
        total_steps += len(steps)
        results = prose.result_lines(recording) if last_kept else []
        final = None
        if last_kept and recording.final_shot:
            base = journey.folder.resolve()
            candidate = (base / recording.final_shot).resolve()
            if candidate.is_relative_to(base) and candidate.is_file():
                final = candidate
        if final is not None:
            name = f"j{number:02d}-result.png"
            try:
                annotate(final, None, None, images_dir / name)
            except Exception:
                logger.exception("screen guide: corrupt final shot")
                if log:
                    log("تحذير: صورة النتيجة تالفة — حُذفت من الدليل.")
                final = None
            else:
                image_id += 1
        if final is not None:
            caption = (results[0] if results else
                       ("الشاشة عند انتهاء الإجراء." if ar else "The screen at the end."))
            blocks.append(DocumentBlock(
                kind="figure", image_id=image_id, image_filename=name,
                caption=(f"النتيجة: {caption}" if ar else f"Result: {caption}")))
        elif results:
            blocks.append(DocumentBlock(
                kind="note", text=(f"النتيجة: {results[0]}" if ar else f"Result: {results[0]}")))
        sections.append(DocumentSection(
            title=recording.title, level=1,
            summary=prose.description(recording, len(steps)), blocks=blocks))

    plan = DocumentPlan(
        title=guide.title,
        subtitle=("دليل إجرائي مصوّر — مسجَّل من تنفيذ فعلي" if ar
                  else "Illustrated procedure guide — recorded from a real run"),
        sections=sections,
        generated_by="recording",
        total_figures_in=image_id,
        total_figures_out=image_id,
    )
    return plan, total_steps


def write_guide(guide: Guide, config, *, formats: Optional[List[str]] = None,
                infographics: bool = True, log: Optional[Log] = None) -> GuideOutputs:
    """يكتب الدليل كاملًا بحسب الباقة: Word وصيغه، أو PDF موسوم فقط للمجانية."""
    from config.schemas import VideoMetadata
    from document.exporters import ExportContext, write_exports
    from document.word_generator import DocumentGenerator

    say = log or (lambda _msg: None)
    from licensing import app_gate

    allowed, _trial = app_gate.screen_guide_status()
    if not getattr(getattr(config, "screen_guide", None), "enabled", True):
        raise ValueError("«سجّلني» معطّل بسياسة الجهاز أو إعداداته.")
    if not allowed:
        # «سجّلني» للتعليمية والفرق فقط — المجانية مقفلة تمامًا بلا تجربة.
        raise ValueError(app_gate.upgrade_message("screen_guide"))
    guide.folder.mkdir(parents=True, exist_ok=True)
    images_dir = guide.folder / "keyframes"
    plan, steps = build_plan(guide, images_dir, log=say)
    outputs = GuideOutputs(procedures=len(plan.sections), steps=steps)
    if not plan.sections:
        stem = safe_name(guide.title)
        for ext in (".docx", ".pdf", ".html"):
            (guide.folder / f"{stem}{ext}").unlink(missing_ok=True)
        (guide.folder / "plan.json").unlink(missing_ok=True)
        # لا حذف أعمى: ملفات المستخدم في المجلدين ليست مخرجاتنا.
        # مخرجات الإنفوجرافيك المسجلة في سجلّها تُزال وحدها.
        import json as _json
        _folder = guide.folder / "infographics"
        _manifest = _folder / ".maeen-infographics.json"
        if _manifest.is_file() and not _folder.is_symlink():
            try:
                for _name in _json.loads(_manifest.read_text(encoding="utf-8")).get("files", []):
                    if isinstance(_name, str) and "/" not in _name and "\\" not in _name:
                        (_folder / _name).unlink(missing_ok=True)
                _manifest.unlink(missing_ok=True)
            except Exception:
                say("تعذّر تنظيف مخرجات الإنفوجرافيك القديمة — تُركت كما هي.")
        say("لا خطوات في الدليل بعد — حُذفت المخرجات القديمة حتى لا تُقدَّم كحالية.")
        return outputs

    (guide.folder / "plan.json").write_text(plan.model_dump_json(indent=2),
                                            encoding="utf-8")
    base = guide.folder / f"{safe_name(guide.title)}.docx"
    duration = sum(j.recording.duration_seconds for j in guide.journeys()) or 1.0
    metadata = VideoMetadata(
        filename=("تسجيل خطوات على الجهاز" if guide.language == "ar"
                  else "Recorded on the computer"),
        path=guide.folder, duration_seconds=max(1.0, duration),
        width=0, height=0, fps=0.0, codec="screen", has_audio=False, has_video=False)
    document_config = config.document
    from licensing import app_gate

    if app_gate.export_allowed("docx"):
        outputs.docx = DocumentGenerator(document_config).generate(
            plan, metadata, images_dir, base)
    elif app_gate.export_allowed("pdf"):
        # باقة PDF فقط: بلا DOCX قابل للتحرير.
        from document.exporters.pdf_export import generate_pdf_only

        outputs.docx = generate_pdf_only(
            plan, metadata, images_dir, base, document_config,
            generator=DocumentGenerator(document_config))
    else:
        raise ValueError(app_gate.upgrade_message("docx"))
    say(f"كُتب الدليل: {outputs.docx.name}")

    requested = list(formats if formats is not None else GUIDE_FORMATS)
    wanted = [f for f in requested if f in GUIDE_FORMATS]
    unknown = [f for f in requested if f not in GUIDE_FORMATS]
    if unknown:
        say(f"تحذير: صيغ غير معروفة تُجاهل: {', '.join(map(str, unknown))}")
    if wanted and outputs.docx.suffix.lower() == ".docx":
        ctx = ExportContext(plan=plan, metadata=metadata, images_dir=images_dir,
                            base_path=base, docx_path=outputs.docx,
                            document_config=document_config,
                            options={"procedures": len(plan.sections), "steps": steps})
        outputs.others = write_exports(ctx, wanted)
        if "pdf" in wanted and not any(p.suffix.lower() == ".pdf" for p in outputs.others):
            say("تحذير: تعذّر إنتاج PDF (LibreOffice أو Word غير متاح غالبًا) — "
                "بقية الصيغ كُتبت.")
    if infographics:
        from licensing import app_gate

        if not app_gate.feature_allowed("education"):
            # خارج التعليمية: بلا إنفوجرافيك.
            say(app_gate.upgrade_message("education"))
            return outputs
        from screenguide.infographic import write_infographics

        outputs.infographics = write_infographics(
            guide, log=say,
            anonymize=bool(getattr(document_config, "anonymize_names", True)))
    return outputs


def poster_for(guide: Guide, journey: Journey):
    """رحلةٌ واحدة ← ``Poster`` (صورة واحدة، لا رحلتان فيها)."""
    from screenguide.infographic import Poster, PosterStep
    from screenguide.pictures import step_picture

    recording = journey.recording
    steps = guide.steps(journey)
    poster_steps = []
    for step in steps:
        picture = None
        if step.picture:
            try:
                picture = step_picture(step.picture, step.box, step.number)
            except Exception:
                logger.exception("screen guide: corrupt poster shot %s", step.picture)
        poster_steps.append(PosterStep(number=step.number, instruction=step.text,
                                       result=None if step.edited else step.result,
                                       picture=picture, group=step.group))
    groups = {s.group for s in poster_steps if s.group}
    remaining = {s.original_index for s in steps}
    first_kept = bool(recording.steps) and recording.steps[0].index in remaining
    last_kept = bool(recording.steps) and recording.steps[-1].index in remaining
    start = prose.start_line(recording) if first_kept else None
    if start and recording.steps and recording.steps[0].app:
        app = recording.steps[0].app
        start = start.replace(prose.q(app, guide.language),
                              prose.q(guide.system_name(app), guide.language))
    return Poster(
        title=(guide.poster_titles.get(journey.id) or "").strip() or recording.title,
        steps=poster_steps,
        language=guide.language,
        source=guide.title if _key(guide.title) != _key(recording.title) else "",
        system=next(iter(groups)) if len(groups) == 1 else "",
        start=[start] if start else [],
        results=prose.result_lines(recording) if last_kept else [],
        made_on=date.today(),
    )
