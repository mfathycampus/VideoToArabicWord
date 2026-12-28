"""H12 acceptance (2026-12-28): audit error must not carry file titles.

Live FAIL on v1.30.35: an old audit.jsonl line (2026-10-15) kept part
of a Schoology meeting file title inside the error message even though
the path was scrubbed. Root fix: the audit error field carries no free
text at all -- exception type and allowlisted codes only -- for new
lines, sanitized history, and CSV export alike.
"""
import json

from utils.audit import AuditRecord, _sanitize_export_row, _sanitize_history

TITLE = "اجتماع Schoology الأسبوعي مع الفريق"
TITLE2 = "محاضرة الأحياء الفصل الثالث"


def test_new_line_error_has_no_file_title():
    rec = AuditRecord(
        status="failed",
        error=f"FileNotFoundError: [Errno 2] No such file: '{TITLE}.mp4'")
    line = rec.as_line()
    assert TITLE not in line["error"]
    assert "Schoology" not in line["error"]
    assert "اجتماع" not in line["error"]
    assert "FileNotFoundError" in line["error"]


def test_new_line_error_arabic_title_no_extension():
    rec = AuditRecord(
        status="failed",
        error=f"RuntimeError: تعذرت معالجة {TITLE2} بسبب تلف الصوت")
    line = rec.as_line()
    assert TITLE2 not in line["error"]
    assert "الأحياء" not in line["error"]
    assert "RuntimeError" in line["error"]


def test_error_codes_survive():
    rec = AuditRecord(status="failed",
                      error="RuntimeError: [E8003] masking gate blocked")
    line = rec.as_line()
    assert "E8003" in line["error"]
    rec2 = AuditRecord(status="failed", error="egress_unknown: TimeoutError")
    assert "egress_unknown" in rec2.as_line()["error"]


def test_history_sanitize_masks_old_title(tmp_path):
    path = tmp_path / "audit.jsonl"
    old = {"at": "2026-10-15T10:00:00+0300", "status": "failed",
           "error": f"OSError: cannot open {TITLE}.mp4 for reading",
           "source_name": "x.mp4", "job_dir": "", "outputs": []}
    path.write_text(json.dumps(old, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    _sanitize_history(path)
    text = path.read_text(encoding="utf-8")
    assert TITLE not in text
    assert "Schoology" not in text
    row = json.loads(text.splitlines()[0])
    assert "OSError" in row["error"]


def test_export_row_masks_title():
    row = {"status": "failed",
           "error": f"ValueError: bad file {TITLE2}.docx here",
           "source_name": "", "job_dir": "", "outputs": []}
    out = _sanitize_export_row(row)
    assert TITLE2 not in out["error"]
    assert "الأحياء" not in out["error"]
    assert "ValueError" in out["error"]
