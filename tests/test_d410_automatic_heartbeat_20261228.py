import json

from config.settings import ApplicationConfig
from utils.heartbeat import HeartbeatRecorder, diagnostics_enabled


def test_consent_is_explicit_and_off_by_default():
    cfg = type("C", (), {"application": ApplicationConfig()})()
    assert diagnostics_enabled(cfg) is False
    cfg.application.share_diagnostics = True
    assert diagnostics_enabled(cfg) is False  # لم يُسأل بعد
    cfg.application.diagnostics_asked = True
    assert diagnostics_enabled(cfg) is True
    cfg.application.share_diagnostics = False
    assert diagnostics_enabled(cfg) is False


def test_step_failure_is_allowlisted_and_content_free(tmp_path):
    rec = HeartbeatRecorder(tmp_path, app_version="1.2.3")
    rec.step_failed(
        "transcription",
        RuntimeError(r"C:\Users\Secret Name\lecture.docx token=abc"),
        duration_seconds=61,
    )
    rows = [json.loads(x) for x in (tmp_path / "heartbeat.jsonl").read_text().splitlines()]
    assert rows[0]["event"] == "step_failed"
    assert rows[0]["step"] == "transcription"
    assert rows[0]["error_type"] == "RuntimeError"
    blob = json.dumps(rows)
    assert "Secret" not in blob and "lecture" not in blob and "abc" not in blob


def test_unknown_step_and_free_text_are_rejected(tmp_path):
    rec = HeartbeatRecorder(tmp_path)
    assert rec.step_failed("customer name", RuntimeError("x")) is False
    assert not (tmp_path / "heartbeat.jsonl").exists()


def test_flush_requires_consent_and_sender(tmp_path):
    rec = HeartbeatRecorder(tmp_path)
    rec.step_failed("document", ValueError("private"))
    sent = []
    assert rec.flush(consent=False, sender=sent.append) == 0
    assert sent == []
    assert rec.flush(consent=True, sender=None) == 0
    assert rec.flush(consent=True, sender=sent.append) == 1
    assert sent[0]["step"] == "document"
    assert rec.flush(consent=True, sender=sent.append) == 0


def test_flush_resanitizes_stored_rows_and_skips_corrupt(tmp_path):
    rec = HeartbeatRecorder(tmp_path)
    (tmp_path / "heartbeat.jsonl").write_text(
        "not-json\n" + json.dumps({
            "event": "step_failed", "step": "document",
            "customer": "Secret", "path": "C:/secret.docx",
            "error_code": "Ahmed123"}) + "\n")
    sent = []
    assert rec.flush(consent=True, sender=sent.append) == 1
    assert "Secret" not in json.dumps(sent)
    assert "error_code" not in sent[0]
