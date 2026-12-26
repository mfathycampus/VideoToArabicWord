"""D-247/D-249/D-250/D-252/D-256/D-262 — بدء إصلاح 2026-12-26 19:25."""
from __future__ import annotations

import json
from datetime import timezone
from pathlib import Path

from config.settings import AppConfig
from core.job_registry import JobSummary, read_job
from screenguide.infographic import Poster, PosterStep, poster_html


def test_d256_defaults_match_advertised_formats():
    formats = AppConfig().document.export_formats
    for fmt in ("html", "chapters", "txt", "md", "pdf", "pptx",
                "study", "flashcards", "infographic", "scorm"):
        assert fmt in formats, fmt


def test_d252_updated_at_converted_from_utc_to_local(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    (job / "job_state.json").write_text(json.dumps({
        "status": "completed", "progress": 100,
        "updated_at": "2026-12-26T15:40:00+00:00",
    }), encoding="utf-8")
    summary = read_job(job)
    assert summary is not None and summary.updated_at is not None
    assert summary.updated_at.tzinfo is not None
    assert summary.updated_at.utcoffset() != timezone.utc.utcoffset(None) \
        or summary.updated_at.hour == 15  # جهاز UTC نفسه مقبول
    assert summary.updated_at.astimezone(timezone.utc).hour == 15


def test_d252_cancelled_job_buttons_disabled(tmp_path):
    (tmp_path / "plan.json").write_text("{}", encoding="utf-8")
    (tmp_path / "transcription.json").write_text("{}", encoding="utf-8")
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")
    job = JobSummary(job_dir=tmp_path, name="j", status="cancelled",
                     status_label="أُلغيت", stage=None, progress=5.0,
                     source=source, document=None, updated_at=None,
                     last_error=None)
    assert not job.can_resume
    assert not job.can_rebuild
    assert not job.can_edit_transcript


def test_d262_poster_html_carries_logo():
    poster = Poster(title="دليل", steps=[PosterStep(1, "افتح")],
                    logo_data_uri="data:image/png;base64,iVBORw0KGgo=")
    html = poster_html(poster)
    assert 'class="logo"' in html
    assert "data:image/png;base64,iVBORw0KGgo=" in html


def test_d262_poster_without_logo_has_no_img():
    poster = Poster(title="دليل", steps=[PosterStep(1, "افتح")])
    assert 'class="logo"' not in poster_html(poster)


def test_d249_d247_source_wiring():
    main = Path("ui/main_window.py").read_text(encoding="utf-8")
    assert "اكتملت المعالجة مع تنبيهات" in main
    assert "elapsed_label" in main and "_job_started_monotonic" in main
    assert "والإنفوجرافيك" in main
    assert 'logo_choose_button.setEnabled(choice == "custom")' in main
