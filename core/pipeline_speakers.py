"""مرحلة تمييز المتحدّثين بعد التفريغ — 1.28.0، انظر ``audio/diarization``.

**ليست مرحلة في ``Stage``:** ناتجها (``speakers.json``) يُحفظ ببصمة
مستقلّة = بصمة التفريغ + إعداد ``speakers``. فتفعيلها على مهمّة محفوظة
يعيد التمييز (ثوانٍ لكل دقيقة) وما بعده، لا التفريغ (ساعات).

**لا تُفشل المهمّة:** تسجيلٌ بلا متحدّثين مميَّزين أفضل من لا مستند.
كل فشل يصير ملاحظةً تصل المستخدم بعد الانتهاء ويُكمَل بلا تسميات.
"""
from __future__ import annotations

from utils.heartbeat import heartbeat_action

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from config.schemas import TranscriptionResult
from config.settings import ClipRange
from core.job_state import Stage
from utils.logger import logger

SPEAKERS_ARTIFACT = "speakers"


class SpeakersMixin:
    # يملكها ``VideoToDocPipeline``؛ تُعلَن هنا لفحص الأنواع.
    config: Any
    ffmpeg: Any
    _speaker_notes: List[str]
    #: يُستبدل في الاختبارات: ``(wav, num_speakers=, threshold=) -> [Turn]``.
    diarization_runner: Optional[Callable[..., Any]] = None

    def _speakers_fp(self, job) -> Optional[str]:
        settings = getattr(self.config, "speakers", None)
        if settings is None or not settings.enabled:
            return None
        ref = job.state.artifacts.get("transcription")
        payload = {
            "transcription": ref.processing_fingerprint if ref else None,
            "speakers": settings.model_dump(mode="json"),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()

    @heartbeat_action('speakers')
    def _stage_speakers(self, job, transcript: TranscriptionResult, video_path: Path,
                        temp_dir: Path, cancel_token, emit, allow_model_download: bool,
                        clip: Optional[ClipRange] = None
                        ) -> Tuple[TranscriptionResult, Optional[str]]:
        """يعيد ``(التفريغ بمتحدّثيه، بصمة التمييز)``، أو التفريغ كما هو و``None``."""
        self._speaker_notes = []
        settings = getattr(self.config, "speakers", None)
        if settings is None or not settings.enabled or not transcript.segments:
            return transcript, None
        if settings.count == 1:
            # متحدّث واحد معروف: لا أسماء تُضاف أصلًا، فلا تمييز ولا تنزيل نموذج.
            self._speaker_note(
                "عدد المتحدّثين واحد — تُخطّي التمييز توفيرًا للوقت، "
                "والمستند بلا أسماء كما كان سيخرج.")
            return transcript, None
        from audio import diarization as dz

        fp = self._speakers_fp(job)
        try:
            if job.has_artifact(SPEAKERS_ARTIFACT, fp):
                turns = dz.turns_from_json(
                    json.dumps(job.load_artifact(SPEAKERS_ARTIFACT)["turns"]))
                logger.info("تخطّي تمييز المتحدّثين — ناتج صالح موجود.")
            else:
                turns = self._run_diarization(
                    job, video_path, temp_dir, cancel_token, emit,
                    allow_model_download, clip or ClipRange(start_seconds=0.0),
                    transcript)
                job.save_artifact(
                    SPEAKERS_ARTIFACT, "speakers.json",
                    json.dumps({"turns": json.loads(dz.turns_to_json(turns))}),
                    processing_fingerprint=fp)
        except InterruptedError as exc:
            # إلغاء المستخدم وحده يوقف؛ InterruptedError من غيره لا
            # يُسقط مهمة وعدت الوحدة ألا تُفشلها.
            if cancel_token.is_cancelled():
                cancel_token.raise_if_cancelled()
            self._speaker_note(
                f"تعذّر تمييز المتحدّثين ({exc}) — المستند بلا أسماء.")
            return transcript, None
        except dz.DiarizationUnavailable as exc:
            self._speaker_note(str(exc))
            return transcript, None
        except Exception as exc:                          # noqa: BLE001
            logger.exception("فشل تمييز المتحدّثين")
            self._speaker_note(f"تعذّر تمييز المتحدّثين ({exc}) — المستند بلا أسماء.")
            return transcript, None

        if not settings.count:
            raw = len({t.speaker for t in turns})
            turns = dz.fold_minor_speakers(turns)
            kept = len({t.speaker for t in turns})
            if kept < raw:
                self._speaker_note(
                    f"قُدِّر {raw} متحدّثًا، كثيرٌ منهم ثوانٍ معدودة — دُمج الضئيلون "
                    f"فبقي {kept}. إن عرفت العدد فحدّده في «عدد المتحدّثين» "
                    "وأعد المعالجة لنتيجة أدقّ.")
        labelled = dz.assign_speakers(transcript, turns, settings.main_label,
                                      settings.other_label,
                                      getattr(settings, "neutral_label", "") or None)
        found = (labelled.engine or {}).get("speakers") or []
        if len(found) < 2:
            # ليس فشلًا: محاضرة بلا أسئلة. يُقال حتى لا يُظنّ أن الخيار لا يعمل.
            self._speaker_note("لم يُميَّز إلا صوت واحد — المستند بلا أسماء متحدّثين.")
        else:
            logger.info("المتحدّثون: " + "، ".join(found))
        return labelled, fp

    def _run_diarization(self, job, video_path, temp_dir, cancel_token, emit,
                         allow_model_download, clip: ClipRange, transcript=None):
        from audio import diarization as dz

        settings = self.config.speakers
        emit(Stage.TRANSCRIPTION, 0.97, "تجهيز نموذج تمييز المتحدّثين…")
        if self.diarization_runner is None:
            if not dz.engine_installed():
                raise dz.DiarizationUnavailable(
                    "مكتبة تمييز المتحدّثين غير مثبّتة في هذه النسخة.")
            dz.ensure_models(allow_model_download,
                             progress=lambda m: emit(Stage.TRANSCRIPTION, 0.97, m))
        audio_path = Path(temp_dir) / "audio_16k.wav"
        if not audio_path.exists():
            # التفريغ محفوظ والمجلّد المؤقّت نُظّف بعد تشغيل سابق.
            audio_path.parent.mkdir(parents=True, exist_ok=True)
            self.ffmpeg.extract_audio(
                video_path, audio_path, start_seconds=clip.start_seconds,
                end_seconds=clip.end_seconds,
                denoise=self.config.application.denoise_audio,
                normalize=getattr(self.config.application, "normalize_audio", True),
                audio_index=getattr(self, "_audio_stream_index", 0))
        emit(Stage.TRANSCRIPTION, 0.98, "تمييز المتحدّثين…")
        # كشف سريع في التقدير التلقائي: عيّنات من كلام التفريغ بزمن الصوت
        # المستخرج (يبدأ من الصفر)، فإن كان صوتًا واحدًا تُخطّي التمييز الكامل.
        probe = []
        if not settings.count and transcript is not None:
            offset0 = clip.start_seconds or 0.0
            probe = dz.probe_windows(
                [(seg.start - offset0, seg.end - offset0)
                 for seg in transcript.segments])
        turns = dz.diarize(
            audio_path, settings.count, settings.threshold,
            cancel_check=cancel_token.is_cancelled,
            runner=self.diarization_runner, probe=probe or None)
        # الصوت المستخرج يبدأ من الصفر، والمقاطع بزمن المصدر الأصلي.
        offset = clip.start_seconds or 0.0
        if offset:
            turns = [dz.Turn(t.start + offset, t.end + offset, t.speaker) for t in turns]
        return turns

    def _speaker_note(self, text: str) -> None:
        note = f"speakers: {text}"
        logger.warning(note)
        self._speaker_notes.append(note)
