"""إدارة نماذج Whisper: الاكتشاف المحلي والتنزيل بإذن صريح.

ADR-014: النموذج لا يُنزَّل تلقائيًا. ADR-002 يمنع أي اتصال شبكي ضمن
الـ pipeline؛ تنزيل النموذج هو الاستثناء الوحيد، ويشترط إذنًا صريحًا
من المستخدم مرة واحدة.
"""
from __future__ import annotations

import os
import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from core.exceptions import ModelUnavailableError
from utils.logger import logger


@dataclass(frozen=True)
class ModelSpec:
    name: str
    label_ar: str
    approx_size_gb: float
    quality_note: str


# مقاسة فعليًا على FLEURS العربية (مصرية)، 86 ثانية، CPU بنواتين، int8.
# النتيجة كانت مفاجئة: turbo تفوّق على large-v3 في **الدقة والسرعة معًا**
# على العربية، فهو الافتراضي. لا تغيّر الترتيب دون إعادة القياس.
#
#   النموذج           WER      دقة الكلمات   دقة الحروف   معامل الزمن
#   large-v3-turbo    7.46%      92.54%        98.64%       1.28x
#   large-v3          9.70%      90.30%        98.18%       3.33x
#   medium           12.69%      87.31%        97.43%       2.78x
#   small            21.64%      78.36%        95.01%      ~0.56x
#
# small قِيس في 3 ديسمبر 2026 على جهاز آخر مع turbo على الجهاز نفسه
# (turbo هناك 91.79%)، فمعامل زمنه منسوبٌ إلى turbo — docs/ASR_COMPARISON.md.
AVAILABLE_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec("large-v3-turbo", "الأدق والأسرع (موصى به)", 1.7,
              "دقة كلمات 92.5% · أسرع 2.6× من الكامل"),
    ModelSpec("large-v3", "كامل، أبطأ", 3.1,
              "دقة كلمات 90.3% · قد يتفوّق على تسجيلات صعبة جدًا"),
    ModelSpec("medium", "أخف حجمًا", 1.5,
              "دقة كلمات 87.3% · للأجهزة محدودة المساحة"),
    ModelSpec("small", "مسودات فقط", 0.5,
              "دقة كلمات 78.4% · أسرع ~2.3× من الموصى به · لا يصلح لمستند يُسلَّم"),
)

DEFAULT_MODEL = "large-v3-turbo"

# معامل الزمن الحقيقي المقاس (ثانية معالجة لكل ثانية صوت) على CPU بنواتين.
# يُستخدم لتقدير المدة قبل بدء العمل — بطاقة رسومية تقسمه على 5–15.
MEASURED_RTF_CPU: dict[str, float] = {
    "large-v3-turbo": 1.28,
    "large-v3": 3.33,
    "medium": 2.78,
    "small": 0.56,     # نسبةً إلى turbo على الجهاز نفسه (2.3× أسرع)
}


def estimate_processing_seconds(model_name: str, audio_seconds: float,
                                on_gpu: bool = False) -> float:
    """تقدير زمن التفريغ وحده قبل بدئه، ليعرف المستخدم ما ينتظره."""
    rtf = MEASURED_RTF_CPU.get(model_name, 3.0)
    if on_gpu:
        rtf /= 8.0
    return audio_seconds * rtf


def estimate_total_processing_seconds(
        model_name: str, audio_seconds: float, *, on_gpu: bool = False,
        beam_size: int = 5, speakers_enabled: bool = True,
        speakers_count: int = 0, transcript_only: bool = False,
        measured_ratio: float | None = None,
        greedy_speedup: float = 1.24) -> float:
    """تقدير زمن المهمة كاملة لا التفريغ وحده (T-63).

    كانفا 2026-12-25: فيديو 24:23 قُدّر بنحو 15 دقيقة وأخذ نحو 46،
    لأن التقدير كان زمن التفريغ وحده. تمييز المتحدثين وحده نحو
    0.65× مدة الفيديو على المعالج (sherpa يعمل على المعالج حتى مع
    كرت شاشة للتفريغ)، واللقطات/OCR/الصياغة نحو 0.15× فوقها.
    سرعة الجهاز المقاسة زمن مهمة كامل فلا تُضاعف بأعباء فوقها.
    بهذا: كانفا (turbo، بحث سريع، متحدثون، معالج) نحو 45 دقيقة.
    """
    duration = max(0.0, float(audio_seconds or 0.0))
    if measured_ratio is not None and measured_ratio > 0:
        seconds = duration * float(measured_ratio)
        seconds = seconds * 0.9 if transcript_only else seconds
        return _estimate_floor(seconds, duration, on_gpu)
    seconds = estimate_processing_seconds(model_name, duration,
                                          on_gpu=on_gpu)
    if int(beam_size or 5) == 1 and greedy_speedup > 0:
        seconds /= greedy_speedup
    if transcript_only:
        return _estimate_floor(seconds * 0.9, duration, on_gpu)
    overhead = 0.15
    if speakers_enabled and int(speakers_count or 0) != 1:
        overhead += 0.65
    return _estimate_floor(seconds + duration * overhead, duration, on_gpu)


def _estimate_floor(seconds: float, duration: float, on_gpu: bool) -> float:
    """أرضية صدق للمقاطع القصيرة على المعالج (Q21/Q22).

    مقطع دقيقة قُدّر «~ثانية» وأخذ 63.4 ثانية: تحميل النموذج واستخراج
    الصوت واللقطات كلفة ثابتة لا تتناسب مع مدة المقطع، ونسبة سرعة
    مقيسة ملوثة بمهام مقصوصة خفضت التقدير أكثر. على المعالج لا
    نعد بأقل من 90٪ من مدة مقطع قصير؛ التقدير الأطول قليلًا أصدق
    من وعد بثانية ينكسر كل مرة.
    """
    if duration <= 0:
        return seconds
    if on_gpu:
        # كلفة التحميل الثابتة موجودة على كرت الشاشة أيضًا.
        return max(seconds, min(duration * 0.2, 180.0 + duration * 0.02))
    # أرضية ناعمة بلا جرف عند 600 ثانية: 540 عندها و~541 بعدها.
    return max(seconds, min(duration * 0.9, 540.0 + duration * 0.05))


# مجلدات مخبأ HuggingFace تأخذ الشكل:
#   models--Systran--faster-whisper-large-v3-turbo/snapshots/<sha>/model.bin
# وبعض الإعدادات تضع اسم النموذج مجلدًا مباشرًا. النمط يغطي الحالتين.
_MODEL_DIR_RE = re.compile(r"(?:faster-whisper|whisper)-(?P<name>[a-z0-9.\-]+)$")


def _matches_model_dir(path: Path, name: str) -> bool:
    """هل يعود هذا المسار لنموذج اسمه ``name`` بالضبط؟"""
    target = name.strip().lower()
    for part in path.parts:
        token = part.replace("--", "-").strip("-").lower()
        if token == target:
            return True
        match = _MODEL_DIR_RE.search(token)
        if match and match.group("name") == target:
            return True
    return False


def default_cache_root() -> Path:
    env = os.environ.get("VIDEO_AI_DOC_MODELS")
    if env:
        return Path(env)
    return Path.home() / ".cache" / "video_ai_doc" / "whisper"


def _directory_bytes(root: Path) -> int:
    """مجموع أحجام الملفات تحت مجلد — بما فيها ملفّات ``.incomplete``.

    ‏``snapshot_download`` يكتب الأجزاء الجارية بامتداد ``.incomplete``
    ثم يعيد تسميتها، فالمجموع ينمو باطّراد أثناء التنزيل.
    """
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:                 # ملف اختفى بين المسح والقياس
            continue
    return total


#: ما يقرؤه faster-whisper من مجلد النموذج. ‏``preprocessor_config.json``
#: اختياري (لا تحمله النماذج القديمة)، فلا يُشترط.
_MODEL_FILES = ("model.bin", "config.json", "tokenizer.json")


def _model_files_present(folder: Path) -> bool:
    """الملفات الأساسية موجودة ومقروءة (الروابط الرمزية تُتبَع)."""
    for name in _MODEL_FILES:
        try:
            if not (folder / name).is_file():
                return False
        except OSError:
            return False
    return True


class ModelManager:
    def __init__(self, cache_root: Optional[Path] = None) -> None:
        self.cache_root = cache_root or default_cache_root()

    def spec(self, name: str) -> ModelSpec:
        for candidate in AVAILABLE_MODELS:
            if candidate.name == name:
                return candidate
        raise ModelUnavailableError(f"نموذج غير معروف: {name}")

    def is_available(self, name: str) -> bool:
        """يفحص وجود النموذج محليًا دون أي اتصال شبكي.

        المطابقة **دقيقة** لا جزئية. المطابقة الجزئية القديمة
        (``name in str(path)``) كانت تعتبر ``large-v3`` مثبّتًا لمجرد
        وجود ``large-v3-turbo``، لأن الأول مقطع فرعي من الثاني. النتيجة:
        تمرّ ``ensure_available`` بلا سؤال، ثم ينزّل faster-whisper
        3.1 جيجابايت صامتًا — خرقٌ مباشر لـ ADR-014 و ADR-002.

        **تعريفٌ واحدٌ لـ«متوفّر»: ما يستطيع ``local_path`` تحميله.**
        كان هنا فحصٌ أرخَ: وجودُ ``model.bin`` وحده يكفي. و``local_path``
        أشدّ — يشترط ``config.json`` و``tokenizer.json`` معه. فحين تنقص
        لقطةٌ بعضَ ملفّاتها كان الاثنان يتناقضان: ``ensure_available``
        تقول «متوفّر محليًا» فلا تنزّل شيئًا، ثم يعود ``local_path``
        بـ ``None`` فيسقط التحميل إلى الاسم، فيفحص ``huggingface_hub``
        المخبأ ويرمي E4001 «The cached snapshot … is incomplete»
        **بالإنجليزية في منتصف التفريغ**، بعد أن استُخرج الصوت وضاع وقت
        المستخدم. ومخبأٌ ناقص قابلٌ للإصلاح بتنزيلٍ يُكمله، لا عطلٌ
        يستحقّ إسقاط المهمة.

        بتوحيد التعريف: اللقطة الناقصة = غير متوفّرة ⇒ تُكمَّل بالتنزيل
        إن أُذن، وإلا خرج للمستخدم نصٌّ عربيّ يقول ما ينقص وأين.
        """
        return self.local_path(name) is not None

    def incomplete_path(self, name: str) -> Optional[Path]:
        """مجلد لقطةٍ لهذا النموذج فيها ``model.bin`` وتنقصها ملفّات.

        يفرّق بين «غير مثبّت» و«مثبّت ناقص»، وهما حالتان مختلفتان
        تمامًا عند المستخدم: الأولى تنزيلٌ كامل، والثانية إكمالُ ما نقص.
        """
        root = self.cache_root
        if not root.exists():
            return None
        for path in root.rglob("model.bin"):
            folder = path.parent
            if _matches_model_dir(folder, name) and not _model_files_present(folder):
                return folder
        return None

    def missing_files(self, folder: Path) -> List[str]:
        """أسماء الملفّات الأساسية الغائبة عن هذا المجلد."""
        missing = []
        for name in _MODEL_FILES:
            try:
                if not (folder / name).is_file():
                    missing.append(name)
            except OSError:
                missing.append(name)
        return missing

    def local_path(self, name: str) -> Optional[Path]:
        """مجلد النموذج على القرص (فيه ``model.bin``)، أو ``None``.

        التفريغ يُحمِّل النموذج **من هذا المجلد مباشرةً** لا باسمه. التحميل
        بالاسم يمرّ بـ ``huggingface_hub`` حتى بلا اتصال، و``huggingface_hub``
        2.x صار يفحص اكتمال المخبأ بمسارات ``\\\\?\\`` الممتدّة على ويندوز،
        فرأى روابط اللقطة الرمزية (``snapshots/<sha>/model.bin`` ←
        ``blobs/…``) **مفقودة** وهي موجودة — فسقط التفريغ بـ E4001 «The
        cached snapshot … is incomplete» على نموذجٍ سليم كان يعمل أمس.
        المجلد المحلي لا يعرف المخبأ ولا الشبكة، فلا يتأثّر بأي إصدار منه.

        حين تتعدّد اللقطات يُفضَّل ما يشير إليه ``refs/main``.
        """
        root = self.cache_root
        if not root.exists():
            return None
        candidates = [path.parent for path in root.rglob("model.bin")
                      if _matches_model_dir(path.parent, name)
                      and _model_files_present(path.parent)]
        if not candidates:
            return None

        def preferred(folder: Path) -> tuple:
            ref = folder.parent.parent / "refs" / "main"
            try:
                current = ref.read_text(encoding="utf-8").strip() == folder.name
            except OSError:
                current = False
            try:
                stamp = (folder / "model.bin").stat().st_mtime
            except OSError:
                stamp = 0.0
            return (current, stamp)

        return max(candidates, key=preferred)

    def model_bytes(self, name: str) -> int:
        """ما على القرص من هذا النموذج وحده، بأجزائه الجارية (``.incomplete``).

        مقياس التقدّم في تنزيلٍ يُستأنف: نموّ المجلد كله منذ البداية يُظهر
        0٪ لتنزيلٍ توقّف عند نصفه، وهذا يُظهر النصف الذي نزل فعلًا.
        """
        root = self.cache_root
        if not root.exists():
            return 0
        try:
            folders = [p for p in root.iterdir()
                       if p.is_dir() and _matches_model_dir(Path(p.name), name)]
        except OSError:
            return 0
        return sum(_directory_bytes(folder) for folder in folders)

    def free_space_gb(self) -> float:
        root = self.cache_root
        while not root.exists() and root.parent != root:
            root = root.parent
        return shutil.disk_usage(root).free / (1024 ** 3)

    def repair_broken_links(self, name: str) -> int:
        """يصلح روابط لقطة المخبأ المكسورة لهذا النموذج، ويعيد عددها.

        العطل كما وقع عند المالك (24 ديسمبر 2026، v1.30.4): النموذج
        منزَّل أصلًا وبياناته في ``blobs``، لكن روابط
        ``snapshots/<sha>/model.bin`` وإخوتها مكسورة فلا تُفتح. عندها
        يقول ``is_available`` «غير مثبّت» فيُطلب تنزيل 1.7 جيجابايت،
        ثم لا يصلح التنزيل شيئًا: ``snapshot_download`` يرى الرابط
        موجودًا (lexists) فيتخطّاه، ويسقط التحميل بـ
        ``Unable to open file 'model.bin'``.

        الإصلاح: رابط مكسور هدفه موجود في ``blobs`` باسم الهدف نفسه
        يُعاد ربطه محليًا بلا شبكة؛ ورابط هدفه غائب فعلًا يُحذف وحده
        ليعيد التنزيل التالي إنشاءه من الـblob أو من الشبكة. لا يُمسّ
        ملف حقيقي ولا رابط سليم، ولا شيء خارج مجلدات لقطات هذا
        النموذج داخل ``cache_root``.
        """
        root = self.cache_root
        if not root.exists():
            return 0
        repaired = 0
        try:
            repos = [p for p in root.iterdir()
                     if p.is_dir() and _matches_model_dir(Path(p.name), name)]
        except OSError:
            return 0
        for repo in repos:
            snapshots = repo / "snapshots"
            if not snapshots.is_dir():
                continue
            for snapshot in snapshots.iterdir():
                if not snapshot.is_dir():
                    continue
                for entry in snapshot.iterdir():
                    try:
                        if not entry.is_symlink() or entry.exists():
                            continue
                        target_name = Path(os.readlink(entry)).name
                        blob = repo / "blobs" / target_name
                        entry.unlink()
                        repaired += 1
                        if target_name and blob.is_file():
                            try:
                                os.symlink(os.path.relpath(blob, snapshot),
                                           entry)
                            except OSError:
                                # ويندوز بلا صلاحية روابط: نسخة حقيقية
                                # تعمل، وإن كلّفت مساحة الـblob مرة أخرى.
                                shutil.copy2(blob, entry)
                    except OSError as exc:
                        logger.warning(
                            f"تعذّر إصلاح رابط النموذج {entry}: {exc}")
        if repaired:
            logger.info(
                f"أُصلح {repaired} رابط لقطة مكسور للنموذج {name}.")
        return repaired

    def ensure_available(
        self,
        name: str,
        allow_download: bool = False,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Path:
        """يضمن توفّر النموذج. لا ينزّل إلا بـ ``allow_download=True``."""
        spec = self.spec(name)
        if self.is_available(name):
            logger.info(f"النموذج {name} متوفر محليًا.")
            return self.cache_root

        if allow_download and self.repair_broken_links(name):
            # روابط مكسورة وبياناتها في blobs: الإصلاح المحلي قد يكفي
            # وحده، فلا تنزيل ولا مساحة إضافية ولا شبكة.
            if self.is_available(name):
                logger.info(
                    f"النموذج {name} اكتمل بإصلاح روابط المخبأ محليًا.")
                if progress_callback:
                    progress_callback("اكتمل إصلاح ملفّات النموذج محليًا.")
                return self.cache_root

        damaged = self.incomplete_path(name)
        if not allow_download:
            if damaged is not None:
                raise ModelUnavailableError(
                    f"ملفّات النموذج «{spec.label_ar}» ({name}) ناقصة على القرص.\n"
                    f"الناقص: {'، '.join(self.missing_files(damaged))}\n"
                    f"المجلد: {damaged}\n"
                    "فعّل «السماح بتنزيل النموذج» ليُكمِل البرنامج ما نقص، "
                    "أو احذف المجلد أعلاه ليُنزَّل من جديد."
                )
            raise ModelUnavailableError(
                f"النموذج «{spec.label_ar}» ({name}) غير مثبّت.\n"
                f"الحجم المطلوب: ~{spec.approx_size_gb:.1f} جيجابايت.\n"
                f"المسار: {self.cache_root}\n"
                "التنزيل يحتاج اتصالًا بالإنترنت وإذنًا صريحًا منك."
            )

        free = self.free_space_gb()
        if free < spec.approx_size_gb * 1.3:
            raise ModelUnavailableError(
                f"المساحة الحرة غير كافية: {free:.1f}GB متاحة، "
                f"والمطلوب ~{spec.approx_size_gb * 1.3:.1f}GB.")

        if progress_callback:
            progress_callback(
                (f"إكمال ملفّات النموذج «{spec.label_ar}» الناقصة "
                 f"({'، '.join(self.missing_files(damaged))})…")
                if damaged is not None else
                (f"تنزيل النموذج «{spec.label_ar}» "
                 f"(~{spec.approx_size_gb:.1f}GB)… يُنفَّذ مرة واحدة فقط."))
        logger.info(f"تنزيل النموذج {name} إلى {self.cache_root}")
        self.cache_root.mkdir(parents=True, exist_ok=True)

        self._download_with_progress(name, spec, progress_callback)

        if not self.is_available(name):
            # تنزيل «نجح» وملفّات اللقطة ما زالت لا تُفتح (روابط
            # مكسورة لم تُصلح) ليس نجاحًا: بلا هذا يمضي خط الأنابيب
            # ويسقط التفريغ برسالة إنجليزية من ctranslate2.
            still = self.incomplete_path(name)
            detail = (f"الناقص: {'، '.join(self.missing_files(still))} "
                      f"في {still}" if still is not None
                      else f"لا لقطة كاملة في {self.cache_root}")
            raise ModelUnavailableError(
                f"انتهى تنزيل النموذج «{spec.label_ar}» ({name}) "
                f"وملفّاته ما زالت غير قابلة للفتح. {detail}. "
                "احذف مجلد النموذج أعلاه وأعد المحاولة ليُنزَّل من جديد.")

        if progress_callback:
            progress_callback("اكتمل تنزيل النموذج.")
        return self.cache_root

    # ------------------------------------------------------------------
    def _download(self, name: str) -> None:
        """التنزيل الفعلي — نقطة واحدة تُستبدل في الاختبار."""
        from faster_whisper import WhisperModel
        # التحميل نفسه يجلب النموذج ويخزّنه في download_root
        model = WhisperModel(name, device="cpu", compute_type="int8",
                             download_root=str(self.cache_root))
        del model

    def _download_with_progress(self, name, spec, progress_callback,
                                poll_seconds: float = 1.0) -> None:
        """ينزّل في خيط جانبي ويبلّغ التقدّم من نموّ مجلد التخزين.

        **لماذا القياس بحجم المجلد لا بخطّاف من المكتبة:** تنزيل
        ‏faster-whisper يمرّ عبر ``huggingface_hub.snapshot_download``،
        و``download_model`` تثبّت ``tqdm_class=disabled_tqdm`` في كودها
        ولا تمرّر وسائط إضافية. فلا سبيل إلى خطّاف تقدّم إلا بمناداة
        ‏``snapshot_download`` مباشرةً بمعرّف المستودع المأخوذ من
        ``faster_whisper.utils._MODELS`` — اسمٌ خاصّ يتغيّر بلا إشعار،
        وربطُ برنامجٍ يعمل بلا إنترنت بمفصل داخلي كهذا مقايضةٌ سيّئة.
        ونموّ المجلد يعمل مع أي محرّك ومع أي إصدار.

        **وما لا يقدّمه هذا:** الإلغاء أثناء التنزيل. إيقاف الطلب في
        منتصفه يحتاج التحكّم في التدفّق نفسه، وهو ما تخلّينا عنه أعلاه
        عمدًا. والمستخدم يملك إغلاق النافذة — وهي الآن تسأله قبل أن
        توقف شيئًا. أمّا الفراغ الطويل بلا إشارة، وهو ما كان يجعل
        المعلّم يظنّ البرنامج معلّقًا فيقتله بعد نصف تنزيل، فهذا ما
        يعالجه القياس هنا.
        """
        expected = max(1, int(spec.approx_size_gb * (1024 ** 3)))
        started = _directory_bytes(self.cache_root)
        failure: list[BaseException] = []

        def _worker() -> None:
            try:
                self._download(name)
            except BaseException as exc:                 # noqa: BLE001
                failure.append(exc)

        thread = threading.Thread(target=_worker, name="model-download",
                                  daemon=True)
        thread.start()

        last_reported = -1
        while thread.is_alive():
            thread.join(poll_seconds)
            if not progress_callback:
                continue
            grown = max(0, _directory_bytes(self.cache_root) - started)
            # الحجم المتوقّع تقريبي، فلا نعلن 100٪ قبل أن ينتهي الخيط
            percent = min(99, int(100 * grown / expected))
            if percent > last_reported:
                last_reported = percent
                progress_callback(
                    f"تنزيل «{spec.label_ar}» — {grown / (1024 ** 2):,.0f} "
                    f"من ~{expected / (1024 ** 2):,.0f} ميجابايت ({percent}٪)")

        if failure:
            raise ModelUnavailableError(
                f"فشل تنزيل النموذج {name}: {failure[0]}") from failure[0]
