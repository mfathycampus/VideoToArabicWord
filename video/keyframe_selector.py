"""اختيار الصور الممثلة للمشاهد.

المبدأ الذي تغيّر: لا نلتقط الإطار عند لحظة الانتقال، بل **بعد استقرار
الشاشة**. في تسجيلات الشاشة لحظة الانتقال هي بالضبط لحظة تحميل الصفحة،
فينتهي المستند بصور بيضاء ومربّعات «Loading».

الخوارزمية لكل مشهد:
    1. جرّب عدة لحظات موزّعة على المشهد، منحازة إلى نهايته.
    2. لكل لحظة: اقرأ الإطار وإطارًا بعده بقليل. الفرق بينهما = عدم
       استقرار (الشاشة ما زالت تتحرك أو تُحمّل).
    3. ارفض الإطارات الفارغة وشاشات التحميل بمقياس كثافة المحتوى.
    4. اختر أعلى درجة = محتوى غني + شاشة مستقرة.
    5. امنع التكرار ببصمة إدراكية تُقارَن بكل الصور المحفوظة، لا بالسابقة
       فقط.
"""
from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Callable, List, Optional

import cv2
import numpy as np
from PIL import Image

from config.schemas import KeyframeMetadata
from config.settings import KeyframeConfig
from core.exceptions import MediaValidationError
from utils.cancellation import CancellationToken
from utils.frames import RotationPlan
from utils.logger import logger
from utils.timestamps import safe_timestamp_for_filename
from video.frame_quality import (
    FrameQuality,
    dhash,
    difference,
    hamming_similarity,
    measure,
)
from video.scene_detector import Scene

#: نسخة منطق اختيار اللقطات. تُرفع عند أي تغيير فيما يُختار أو
#: يُرفض بالإعداد نفسه، وتُختم في keyframes.json عند الاستخراج.
#: مخرج فارغ بلا هذا الختم (أو بختم أقدم) لا يُوثق به عند
#: الاستئناف: PR #144 أضاف شبكة أمان الشرائح المربعة البسيطة بلا
#: رفع نسخة، فبقي كاش فارغ سابق بنفس بصمة المرحلة يُعاد استعماله
#: على v1.30.39 وخرج W38 بلا لقطات رغم الإصلاح (2026-12-29).
KEYFRAME_SELECTION_ALGORITHM = "2.0.0"


def effective_keyframe_limit(duration_seconds: float,
                             max_keyframes: int) -> int:
    """سقف اللقطات الفعلي: معيار تغطية يحكمه، و``max_keyframes`` سقفٌ صلب.

    الصيغة القديمة ``max(max_keyframes, min(coverage, 60))`` جعلت
    الافتراضي 150 هو الحاكم دائمًا: اجتماع 85 دقيقة خرج بـ150 صورة
    وPDF من 100 صفحة (2026-12-24). الآن لقطة محتملة كل دقيقتين
    بسقف 60 وأرضية 24 (شرح قصير كثيف الخطوات لا يُخنق)، وملف
    الاجتماع بسقفه 12 يبقى 12 كما قصد الملف.
    """
    coverage = int(max(0.0, duration_seconds) // 120) + 1
    return min(max_keyframes, max(24, min(coverage, 60)))


class KeyframeSelector:
    def __init__(self, config: Optional[KeyframeConfig] = None,
                 crop_box=None) -> None:
        self.config = config or KeyframeConfig()
        #: صندوق قصّ زينة الشاشة (``video/screen_crop``). يُطبَّق في
        #: ``_read_at`` — أي **قبل** فحص الجودة والبصمة و OCR والحفظ.
        #: القصّ بعد الحفظ كان سيترك شريط المهام يُحسب في بصمة التكرار،
        #: وساعةٌ تتغيّر فيه تجعل كل لقطتين مختلفتين فينجو المكرَّر.
        self.crop_box = crop_box

    # ------------------------------------------------------------------
    def _read_at(self, cap, timestamp: float, fps: float,
                 rotation_plan: RotationPlan, video_path: Optional[Path] = None,
                 ffmpeg=None, temp_dir: Optional[Path] = None
                 ) -> Optional[np.ndarray]:
        """يقرأ إطارًا، مع مسار احتياطي عبر FFmpeg.

        ضروري لا تحسينيّ: بُنى OpenCV كثيرة لا تفكّ ترميز AV1 وتعيد
        «Failed to get pixel format»، فيخرج المستند بلا صور إطلاقًا رغم
        سلامة الفيديو. FFmpeg يفكّه ويحترم الدوران أصلًا.
        """
        # البحث بالزمن لا برقم الإطار: timestamp×fps بمتوسط المعدّل
        # يقع على إطار آخر تمامًا في VFR (تسجيلات هاتف/شاشة). البحث
        # برقم الإطار يبقى احتياطيًا لحاوية لا تبحث بالزمن.
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, timestamp * 1000.0))
        ok, frame = cap.read()
        if not (ok and frame is not None):
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(timestamp * fps)))
            ok, frame = cap.read()
        if ok and frame is not None:
            return self._crop(rotation_plan.apply(frame))

        if ffmpeg is not None and video_path is not None:
            scratch = Path(temp_dir) if temp_dir else Path(tempfile.gettempdir())
            scratch.mkdir(parents=True, exist_ok=True)
            target = scratch / "_probe_frame.png"
            try:
                ffmpeg.extract_frame(video_path, timestamp, target)
                frame = cv2.imread(str(target))
                return self._crop(frame)   # FFmpeg يطبّق الدوران بنفسه
            except Exception as exc:
                logger.debug(f"تعذّر استخراج الإطار عبر FFmpeg: {exc}")
            finally:
                target.unlink(missing_ok=True)
        return None

    def _crop(self, frame):
        """يقصّ زينة الشاشة إن وُجد صندوق قصّ صالح لهذا الارتفاع."""
        box = self.crop_box
        if frame is None or box is None or not getattr(box, "active", False):
            return frame
        if box.height and frame.shape[0] != box.height:
            # ارتفاعٌ مختلف عمّا عُوير عليه الصندوق: لا نقصّ بالتخمين.
            return frame
        if hasattr(box, "matches") and not box.matches(frame):
            return frame
        return box.apply(frame)

    # فوق هذه المسافة يصير البحث العشوائي أرخص من التقدّم إطارًا إطارًا.
    # ‏250 إطارًا تقارب طول مجموعة الصور (GOP) المعتادة في H.264، وهي
    # المسافة التي يضطر البحث لفكّ ترميزها على أي حال.
    MAX_SEQUENTIAL_GAP = 250

    def _read_pair(self, cap, first: float, second: Optional[float],
                   fps: float, rotation_plan: RotationPlan,
                   video_path: Optional[Path] = None, ffmpeg=None,
                   temp_dir: Optional[Path] = None
                   ) -> tuple[Optional[np.ndarray], Optional[np.ndarray]]:
        """يقرأ لحظتين متقاربتين بقفزة واحدة بدل قفزتين.

        هذا هو العطل B7 نفسه الذي أُصلح في كاشف المشاهد ونجا منه المنتقي:
        ``cap.set`` داخل الحلقة يفرض على OpenCV فكّ الترميز من أقرب إطار
        مفتاحي في **كل** استدعاء. مع خمسة مرشّحين وثلاث قراءات لكلٍّ منهم
        كانت النتيجة خمس عشرة قفزة لكل مشهد — على محاضرة بمئات المشاهد
        تصير المرحلة أبطأ من التفريغ نفسه، وشريط التقدّم ساكن فتبدو
        متجمّدة.

        اللحظة الثانية تقع بعد الأولى بأقل من ثانية عادةً، فالتقدّم إليها
        بـ ``grab()`` (بلا نسخ إلى numpy) أرخص بكثير من قفزة ثانية.
        """
        # بالزمن لا برقم الإطار — VFR، انظر ``_read_at``.
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, first * 1000.0))
        ok, frame = cap.read()

        if ok and frame is not None:
            frame = self._crop(rotation_plan.apply(frame))
            # المؤشر الآن عند الإطار التالي بالضبط — وهذا وحده ما يجعل
            # التقدّم التسلسلي صحيحًا.
            sequential = True
        else:
            # مسار FFmpeg الاحتياطي: موضع المؤشر غير معروف بعده، فلا
            # يجوز التقدّم منه تسلسليًا.
            frame = self._read_at(cap, first, fps, rotation_plan,
                                  video_path, ffmpeg, temp_dir)
            sequential = False

        if frame is None or second is None or second <= first:
            return frame, None

        # تقدير عدد الإطارات بالمتوسط يكفي لقرار «قفزة أم تقدّم»؛
        # التقدّم نفسه يتوقف بزمن الإطار الملتقط لا بعدّها.
        gap = int(round((second - first) * fps))
        if gap <= 0:
            return frame, None
        if not sequential or gap > self.MAX_SEQUENTIAL_GAP:
            # مسافة بعيدة أو مؤشر مجهول: القفزة أرخص وأسلم
            return frame, self._read_at(cap, second, fps, rotation_plan,
                                        video_path, ffmpeg, temp_dir)

        probe = None
        for _ in range(self.MAX_SEQUENTIAL_GAP):
            if not cap.grab():
                return frame, None
            msec = cap.get(cv2.CAP_PROP_POS_MSEC)
            if msec == msec and msec >= second * 1000.0:
                ok, probe = cap.retrieve()
                break
        if probe is None:
            # زمن الحاوية لا يتقدّم كما يجب: قفزة صريحة أضمن.
            return frame, self._read_at(cap, second, fps, rotation_plan,
                                        video_path, ffmpeg, temp_dir)
        if not ok or probe is None:
            return frame, None
        # الإطار المرجعي يُقصّ أيضًا: مقارنة مقصوصٍ بغير مقصوص تُنتج
        # فرقًا وهميًّا بحجم الشريط، فيُعدّ كل إطار «غير مستقرّ».
        return frame, self._crop(rotation_plan.apply(probe))

    def _candidate_times(self, scene: Scene) -> List[float]:
        """لحظات مرشّحة داخل المشهد، منحازة إلى ما بعد الانتقال.

        البداية مستبعدة عمدًا: هناك تقع شاشة التحميل.
        """
        span = max(0.0, scene.end - scene.start)
        count = max(1, self.config.candidates_per_scene)
        if span < 0.6:
            return [scene.start + span / 2.0]
        # مرشّحات مبكرة أيضًا: قائمة تُفتح أول المشهد ثم تُغلق هي
        # الخطوة نفسها، ونافذة 45-92% وحدها تفقدها.
        fractions = sorted({0.18, 0.32}
                           | {float(f) for f in np.linspace(0.45, 0.92, count)})
        return [scene.start + span * f for f in fractions]

    #: حارس محتوى حقيقي لمرشّح رُفض «فارغًا»: شريحة نصية بسيطة على
    #: لوحة كبيرة (مربع 1080×1080، W38) كثافتها النسبية دون العتبة
    #: ولونها الغالب فوقها، لكن حوافّها وحدّتها وتباينها حقيقية
    #: (مقيس: كثافة 0.0017–0.0022، حدّة 127–161، تباين ~20) بينما
    #: صندوق تحميل وحيد (كثافة 0.0005، حدّة 6، تباين 3) وإطار منتظم
    #: (صفر كلها) لا يجتازان. لا يُستخدم إلا إن خرج الفيديو كله
    #: بلا لقطة واحدة — انظر شبكة الأمان في ``extract``.
    RESCUE_MIN_DENSITY = 0.0008
    RESCUE_MIN_SHARPNESS = 40.0
    RESCUE_MIN_CONTRAST = 8.0

    def _evaluate(self, cap, timestamp: float, fps: float,
                  rotation_plan: RotationPlan, scene_end: float,
                  video_path: Optional[Path] = None, ffmpeg=None,
                  temp_dir: Optional[Path] = None,
                  scene_reference: Optional[np.ndarray] = None,
                  blank_pool: Optional[list] = None
                  ) -> Optional[tuple[float, np.ndarray, FrameQuality, float]]:
        """يعيد (درجة, إطار, جودة) أو None إن كان الإطار غير صالح.

        ``scene_reference``: إطار الحالة المستقرة قرب نهاية المشهد. يُقرأ
        **مرة واحدة لكل مشهد** في ``extract`` بدل مرة لكل مرشّح — فهو
        نفسه لكل مرشّحي المشهد، وقراءته خمس مرات كانت هدرًا خالصًا.
        ``blank_pool``: إن مُرّرت، تُجمع فيها المرشّحات المرفوضة
        «فارغة» ذات المحتوى الحقيقي لشبكة أمان صفر-لقطات.
        """
        settle_probe = min(timestamp + self.config.settle_probe_seconds,
                           scene_end - 0.4)
        frame, near_probe = self._read_pair(
            cap, timestamp, settle_probe if settle_probe > timestamp else None,
            fps, rotation_plan, video_path, ffmpeg, temp_dir)
        if frame is None:
            return None

        quality = measure(frame)
        if quality.is_blank(self.config.min_content_density,
                            self.config.max_dominant_color_ratio):
            if (blank_pool is not None
                    and quality.content_density >= self.RESCUE_MIN_DENSITY
                    and quality.sharpness >= self.RESCUE_MIN_SHARPNESS
                    and quality.contrast >= self.RESCUE_MIN_CONTRAST):
                blank_pool.append(
                    (quality.score(), frame, timestamp, 0.0, quality))
            return None
        if quality.brightness < self.config.min_brightness \
                and quality.content_density < 0.01:
            # شاشة داكنة غنية بالمحتوى (محرّر كود) لا تُرفض لظلامها.
            return None
        if quality.sharpness < self.config.min_variance:
            return None

        # الاستقرار يُقاس مرّتين:
        #   (أ) مقابل إطار قريب  → يمسك الحركة اللحظية
        #   (ب) مقابل نهاية المشهد → يمسك شاشة التحميل تحديدًا: محتواها
        #       يصل لاحقًا داخل المشهد نفسه، فتختلف كثيرًا عن حالته
        #       المستقرة الأخيرة. الفحص القريب وحده لا يراها لأن شاشة
        #       التحميل ساكنة تمامًا أثناء انتظارها.
        instability = 0.0
        if near_probe is not None:
            instability = max(instability, difference(frame, near_probe))
        # هامش قبل نهاية المشهد: النهاية نفسها هي لحظة الانتقال التالي،
        # فمقارنتها تُظهر اختلافًا في كل مرة وتعاقب الإطارات السليمة بلا سبب.
        if scene_reference is not None and scene_end - 0.4 > timestamp:
            instability = max(instability, difference(frame, scene_reference))

        score = quality.score()
        if instability > self.config.max_instability:
            # عقوبة متدرّجة: الشاشة ما زالت تتحرك
            score -= min(8.0, instability * 200.0)
        return score, frame, quality, instability

    @staticmethod
    def _drop_weak_outliers(candidates: list, floor_ratio: float) -> list:
        """يُسقط المرشّحين الأضعف بكثير من وسيط المجموعة.

        شاشة تحميل قد تتجاوز العتبة المطلقة بفارق ضئيل (قِيس: 0.0197
        مقابل حدّ 0.018)، لكنها تبقى شاذّة أمام بقية صور الفيديو نفسه.
        العتبة النسبية تمسكها دون رقم سحري جديد.
        """
        if len(candidates) < 4:
            return candidates
        scores = sorted(c["score"] for c in candidates)
        median = scores[len(scores) // 2]
        threshold = median * floor_ratio

        def keep(candidate: dict) -> bool:
            if candidate["score"] >= threshold:
                return True
            # قسم داكن غنيّ وسط فيديو فاتح درجته أدنى بنيويًا لا
            # لأنه فارغ — إسقاطه يُغيّب قسمًا كاملًا بصمت (عيّنة
            # اليوم 2: 2.13 مقابل وسيط 3.75). الداكن الغنيّ يُعرَف
            # بكثافة محتوى حقيقية ولون غالب غير مهيمن؛ شاشة تحميل
            # داكنة كثافتها قرب الصفر فلا يشملها الإعفاء.
            return (candidate.get("brightness", 255.0) < 80.0
                    and candidate.get("content_density", 0.0) >= 0.008
                    and candidate.get("dominant_color_ratio", 1.0) < 0.9)

        return [c for c in candidates if keep(c)]

    @staticmethod
    def _drop_transient_overlays(candidates: list) -> tuple[list, int]:
        """يُسقط تراكبًا عابرًا عاد بعده المشهد كما كان.

        قائمة منسدلة فُتحت ثانية واحدة ثم أُغلقت على الشاشة نفسها
        (عيّنة اليوم 2): اختيرت لقطتها فحجبت زر الحفظ وحقل المدة،
        والشاشة المستقرة قبلها وبعدها واحدة. الشروط ضيّقة عمدًا —
        قائمة تبقى مفتوحة أطول هي خطوة بذاتها في تسجيلات حقيقية
        (انظر ``vision_dedup_similarity``) فلا تُمسّ:
        مشهد ≤1.2ث، والمرشّح التالي شبه مطابق للسابق، والحالي يختلف
        عن السابق اختلافًا محليًا (تراكب) لا شاشة جديدة كاملة.
        """
        if len(candidates) < 3:
            return candidates, 0

        def local_diff(a: dict, b: dict) -> float:
            return float(np.mean(cv2.absdiff(a["thumb"], b["thumb"]))) / 255.0

        kept: list = []
        dropped = 0
        for index, candidate in enumerate(candidates):
            scene = candidate["scene"]
            transient = (
                0 < index < len(candidates) - 1
                and scene.end - scene.start <= 1.2
                and local_diff(candidates[index + 1],
                               candidates[index - 1]) <= 0.008
                and 0.008 < local_diff(candidate,
                                       candidates[index - 1]) <= 0.08)
            if transient:
                dropped += 1
                continue
            kept.append(candidate)
        return kept, dropped

    # ------------------------------------------------------------------
    def extract(
        self,
        video_path: Path,
        scenes: List[Scene],
        output_dir: Path,
        cancel_token: Optional[CancellationToken] = None,
        fps_hint: Optional[float] = None,
        rotation_plan: Optional[RotationPlan] = None,
        ffmpeg=None,
        temp_dir: Optional[Path] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None,
    ) -> List[KeyframeMetadata]:
        rotation_plan = rotation_plan or RotationPlan(0, "none")
        output_dir.mkdir(parents=True, exist_ok=True)
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise MediaValidationError(f"تعذر فتح الفيديو: {video_path}")

        keyframes: List[KeyframeMetadata] = []
        rejected = {"blank": 0, "duplicate": 0, "too_close": 0,
                    "unreadable": 0, "transient": 0}

        try:
            fps = fps_hint if (fps_hint and fps_hint > 0) else cap.get(cv2.CAP_PROP_FPS)
            if not fps or fps <= 0 or fps != fps:
                raise MediaValidationError("معدل إطارات غير صالح.")

            # --- المرور الأول: تقييم المرشّحين (بلا حفظ) ---
            # نحتفظ بالبصمة والدرجة فقط، لا بالإطارات: 150 إطارًا بدقة
            # كاملة تتجاوز جيجابايت من الذاكرة.
            candidates: list[dict] = []
            # أفضل مرفوض «فارغ» ذي محتوى حقيقي من كل مشهد — شبكة
            # أمان إن رُفضت كل المشاهد (شريحة بسيطة على لوحة كبيرة).
            rescue_candidates: list[dict] = []
            last_time = -1e9
            total_scenes = max(1, len(scenes))
            last_emit = -1.0
            for index, scene in enumerate(scenes, start=1):
                if cancel_token:
                    cancel_token.raise_if_cancelled()
                    cancel_token.wait_if_paused()

                # تقدّم حقيقي: بلا هذا يبقى الشريط ساكنًا طوال المرحلة
                # فتبدو متجمّدة، ويُلغي المستخدم عملًا سليمًا.
                if progress_callback:
                    fraction = index / total_scenes
                    if fraction - last_emit >= 0.01 or index == total_scenes:
                        last_emit = fraction
                        progress_callback(
                            fraction * 0.85,
                            f"اختيار الصور: المشهد {index} من {total_scenes}")

                # مرجع الحالة المستقرة: إطار واحد لكل مشهد لا لكل مرشّح
                scene_reference = None
                if scene.end - 0.4 > scene.start:
                    scene_reference = self._read_at(
                        cap, scene.end - 0.4, fps, rotation_plan,
                        video_path, ffmpeg, temp_dir)

                evaluated_all = []
                blank_pool: list = []
                for timestamp in self._candidate_times(scene):
                    evaluated = self._evaluate(cap, timestamp, fps,
                                               rotation_plan, scene.end,
                                               video_path, ffmpeg, temp_dir,
                                               scene_reference=scene_reference,
                                               blank_pool=blank_pool)
                    if evaluated is not None:
                        evaluated_all.append(
                            (evaluated[0], evaluated[1], timestamp,
                             evaluated[3], evaluated[2]))
                if blank_pool:
                    r_score, r_frame, r_time, _r_inst, r_quality = max(
                        blank_pool, key=lambda e: (round(e[0], 1), e[2]))
                    rescue_candidates.append({
                        "score": r_score, "timestamp": r_time,
                        "scene": scene,
                        "signature": dhash(r_frame),
                        "unstable": False, "rescued": True,
                        "thumb": cv2.resize(
                            cv2.cvtColor(r_frame, cv2.COLOR_BGR2GRAY),
                            (64, 36), interpolation=cv2.INTER_AREA),
                        "brightness": r_quality.brightness,
                        "content_density": r_quality.content_density,
                        "dominant_color_ratio":
                            r_quality.dominant_color_ratio,
                    })
                # المستقرّ يهزم المتحرك الغني متى وُجد مستقرّ.
                stable = [e for e in evaluated_all
                          if e[3] <= self.config.max_instability]
                pool = stable or evaluated_all
                # تعادل تقريبي في الدرجة: الأحدث يفوز — الشاشة أشدّ
                # استقرارًا آخر المشهد، واختيار أبكر مرشّح متعادل كان
                # يُسقط المشهد التالي بقاعدة التباعد (قسم داكن بعد
                # شاشة مستقرة: مرشّحه المبكر على بُعد 1.8ث منها).
                best = (max(pool, key=lambda e: (round(e[0], 1), e[2]))
                        if pool else None)

                if best is None:
                    rejected["blank"] += 1
                    logger.debug(f"المشهد {scene.scene_id}: لا إطار صالح")
                    continue

                score, frame, chosen_time, instability, quality = best
                # التباعد يُقاس بين اللحظتين المختارتين فعليًا. قياسه من
                # بداية المشهد إلى اللحظة المختارة السابقة خطأ: اللحظة
                # المختارة تقع متأخرة داخل مشهدها، فيبدو المشهد التالي
                # «متقاربًا» ويُرفض بلا سبب.
                if chosen_time - last_time < self.config.min_seconds_between_keyframes:
                    rejected["too_close"] += 1
                    continue

                candidates.append({
                    "score": score, "timestamp": chosen_time, "scene": scene,
                    "signature": dhash(frame),
                    "unstable": instability > self.config.max_instability,
                    "thumb": cv2.resize(
                        cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36),
                        interpolation=cv2.INTER_AREA),
                    "brightness": quality.brightness,
                    "content_density": quality.content_density,
                    "dominant_color_ratio": quality.dominant_color_ratio,
                })
                last_time = chosen_time

            # --- التصفية: التراكب العابر، الشواذ الضعيفة، التكرار، السقف ---
            candidates, rejected["transient"] = \
                self._drop_transient_overlays(candidates)
            before = len(candidates)
            filtered = self._drop_weak_outliers(
                candidates, self.config.relative_score_floor)
            # شبكة أمان: إن أسقطت التصفية كل شيء، أبقِ الأقوى. مستند بلا
            # صور أسوأ من مستند بصورة واحدة متواضعة.
            if not filtered and candidates:
                filtered = [max(candidates, key=lambda c: c["score"])]
            rejected["blank"] += before - len(filtered)
            candidates = filtered

            # شبكة أمان صفر-لقطات (W38): كل المشاهد رُفضت «فارغة»
            # رغم محتوى حقيقي — شريحة نصية بسيطة على لوحة مربعة
            # كبيرة تُخفّض كثافتها النسبية ويرفع لونها الغالب فوق
            # العتبتين معًا. مستند بلا صور أسوأ من لقطة شريحة بسيطة،
            # بنفس مبدأ شبكة الشواذ أعلاه. لا تعمل إن وُجدت لقطة
            # واحدة سليمة، ولا تنقذ فارغًا/تحميلًا حقيقيًا (حارس
            # المحتوى في ``_evaluate``). المُنقَذ يمرّ بمنع التكرار
            # أدناه وبفحص الخصوصية بعده كأي لقطة.
            if not candidates and rescue_candidates:
                candidates = rescue_candidates
                rejected["blank"] = max(
                    0, rejected["blank"] - len(candidates))
                logger.info(
                    f"شبكة أمان: أُنقذت {len(candidates)} لقطة شريحة "
                    "بسيطة كانت ستخرج بلا صور إطلاقًا.")

            unique: list[dict] = []
            for candidate in candidates:
                duplicate = False
                for kept in unique:
                    if hamming_similarity(candidate["signature"],
                                          kept["signature"]) \
                            < self.config.dedup_similarity:
                        continue
                    # تغيّر محلي صغير (خانة/قيمة/تبويب) خطوةٌ لا تكرار.
                    local = float(np.mean(cv2.absdiff(
                        candidate["thumb"], kept["thumb"]))) / 255.0
                    if local <= 0.008:
                        duplicate = True
                        break
                if duplicate:
                    rejected["duplicate"] += 1
                    continue
                unique.append(candidate)

            duration = max((sc.end for sc in scenes), default=0.0)
            effective_max = effective_keyframe_limit(
                duration, self.config.max_keyframes)
            if len(unique) > effective_max:
                # سقف موزّع زمنيًا: الأقوى داخل كل نافذة، فلا يملأ
                # النصف الغني السقف ويبقى الثاني بلا لقطات.
                limit = effective_max
                buckets: list[list[dict]] = [[] for _ in range(limit)]
                for position, candidate in enumerate(unique):
                    buckets[min(limit - 1,
                                position * limit // len(unique))].append(
                        candidate)
                unique = sorted(
                    (max(bucket, key=lambda c: c["score"])
                     for bucket in buckets if bucket),
                    key=lambda c: c["timestamp"])
                logger.warning(
                    f"بلغ سقف الصور ({limit}) — أُبقيت موزّعة على الزمن.")

            # --- المرور الثاني: قراءة الإطارات المقبولة وحفظها ---
            for index, candidate in enumerate(unique, start=1):
                if cancel_token:
                    cancel_token.raise_if_cancelled()
                if progress_callback:
                    progress_callback(
                        0.85 + 0.15 * index / max(1, len(unique)),
                        f"حفظ الصور: {index} من {len(unique)}")
                frame: Optional[np.ndarray] = self._read_at(
                    cap, candidate["timestamp"], fps,
                                      rotation_plan, video_path, ffmpeg,
                                      temp_dir)
                if frame is None:
                    rejected["unreadable"] += 1
                    continue
                scene = candidate["scene"]
                path = self._save(frame, output_dir, index, candidate["timestamp"])
                image_width, image_height = Image.open(path).size
                keyframes.append(KeyframeMetadata(
                    image_id=index,
                    timestamp=candidate["timestamp"],
                    filename=path.name,
                    scene_id=scene.scene_id,
                    change_score=scene.change_score,
                    width=image_width, height=image_height,
                    selection_reason=("sparse_slide_rescue"
                                      if candidate.get("rescued") else
                                      "unstable_frame"
                                      if candidate.get("unstable") else
                                      "stable_frame_major" if scene.is_major
                                      else "stable_frame"),
                    checksum=hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                ))
        finally:
            cap.release()

        logger.info(
            f"حُفظت {len(keyframes)} صورة من {len(scenes)} مشهد "
            f"(مستبعَد: {rejected['blank']} فارغ/تحميل، "
            f"{rejected['duplicate']} مكرر، {rejected['too_close']} متقارب، "
            f"{rejected['transient']} تراكب عابر)")
        return keyframes

    # ------------------------------------------------------------------
    def _save(self, frame_bgr: np.ndarray, output_dir: Path,
              image_id: int, timestamp: float) -> Path:
        image = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        if image.width > self.config.max_width:
            ratio = self.config.max_width / float(image.width)
            image = image.resize(
                (self.config.max_width, max(1, int(image.height * ratio))),
                Image.Resampling.LANCZOS)

        extension = self.config.format.lower()
        stamp = safe_timestamp_for_filename(timestamp)
        path = output_dir / f"{image_id:04d}_{stamp}.{extension}"
        if extension in ("jpg", "jpeg"):
            image.save(path, quality=self.config.jpg_quality, optimize=True,
                       progressive=True)
        else:
            image.save(path, optimize=True)
        return path
