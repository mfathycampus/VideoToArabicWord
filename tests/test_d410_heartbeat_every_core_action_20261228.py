import json

import pytest

from utils.heartbeat import ALLOWED_STEPS, HeartbeatRecorder


CORE = {
    "startup", "ui", "validation", "metadata", "audio_extraction",
    "transcription", "speakers", "scene_detection", "keyframes",
    "matching", "document", "export", "license", "update",
    "recording", "batch", "merge", "rebuild", "ocr", "masking",
    "translation",
}


def rows(tmp_path):
    return [json.loads(x) for x in
            (tmp_path / "heartbeat.jsonl").read_text().splitlines()]


def test_closed_list_covers_every_core_action():
    assert CORE <= ALLOWED_STEPS


def test_action_records_start_end_and_failure_with_duration_and_code(tmp_path):
    rec = HeartbeatRecorder(tmp_path, app_version="1.2.3")
    with rec.action("export"):
        pass
    err = RuntimeError("C:/Users/Secret/lecture.docx")
    err.error_code = "E8003"
    with pytest.raises(RuntimeError):
        with rec.action("masking"):
            raise err
    got = rows(tmp_path)
    assert [(r["event"], r["step"]) for r in got] == [
        ("step_started", "export"), ("step_completed", "export"),
        ("step_started", "masking"), ("step_failed", "masking")]
    assert all("duration_bucket" in r for r in got[1::2])
    assert got[-1]["error_code"] == "E8003"
    assert "Secret" not in json.dumps(got)


def test_ui_hang_report_names_last_step_before_hang(tmp_path):
    rec = HeartbeatRecorder(tmp_path)
    with rec.action("transcription"):
        pass
    rec.step_started("keyframes")
    rec.ui_hang(12)
    hang = rows(tmp_path)[-1]
    assert hang["event"] == "ui_hang"
    assert hang["last_step"] == "keyframes"
    assert hang["last_event"] == "step_started"
    sent = []
    assert rec.flush(consent=True, sender=sent.append) == 1
    assert sent[0]["last_step"] == "keyframes"


def test_unknown_action_is_rejected_without_running_body(tmp_path):
    rec = HeartbeatRecorder(tmp_path)
    ran = []
    with pytest.raises(ValueError):
        with rec.action("customer name"):
            ran.append(True)
    assert ran == []


def test_nested_hang_names_outer_active_step(tmp_path):
    rec = HeartbeatRecorder(tmp_path)
    with rec.action("export"):
        with rec.action("masking"):
            pass
        rec.ui_hang(12)
    hang = rows(tmp_path)[-2]
    assert hang["last_step"] == "export"
    assert hang["last_event"] == "step_started"


def test_disable_env_blocks_flush_and_sanitize_drops_free_text(tmp_path, monkeypatch):
    rec = HeartbeatRecorder(tmp_path)
    (tmp_path / "heartbeat.jsonl").write_text(json.dumps({
        "event": "step_failed", "step": "document",
        "app_version": "CLIENT NAME", "platform": "C:/Users/Ahmed",
        "python": "diagnosis", "at": "secret", "duration_bucket": "x"}) + "\n")
    sent = []
    monkeypatch.setenv("VTAD_DISABLE_DIAGNOSTICS", "1")
    assert rec.flush(consent=True, sender=sent.append) == 0
    monkeypatch.delenv("VTAD_DISABLE_DIAGNOSTICS")
    assert rec.flush(consent=True, sender=sent.append) == 1
    assert sent == [{"event": "step_failed", "step": "document"}]
