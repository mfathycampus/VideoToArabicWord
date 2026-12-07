"""ينزّل نموذجَي تمييز المتحدّثين (46MB) — للتطوير وCI.

البرنامج نفسه ينزّلهما عند أول استعمال بإذن المستخدم؛ هذه الأداة لمن يريد
تجهيز الجهاز مسبقًا، ولـ CI حيث يشغّل اختبارًا حقيقيًّا على ملفٍّ مرجعي.

    python tools/setup_diarization.py            # النموذجان
    python tools/setup_diarization.py --reference # + الملف المرجعي (للاختبار)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio import diarization as dz  # noqa: E402
from utils.console import enable_utf8_console  # noqa: E402


def main(argv=None) -> int:
    enable_utf8_console()          # كونسول ويندوز cp1252 يسقط عند أول حرف عربي
    argv = sys.argv[1:] if argv is None else argv
    extra = (dz.REFERENCE_WAV,) if "--reference" in argv else ()
    root = dz.ensure_models(True, progress=print, extra=extra)
    for model in (*dz.MODELS, *extra):
        path = dz.model_path(model, root)
        print(f"✓ {path} ({path.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
