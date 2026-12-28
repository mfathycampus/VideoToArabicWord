"""H12 adversary 3 (2026-12-28): final independent round, new angles only.

Adversary 1 attacked free text inside ``error``; adversary 2 attacked the
other fields' values (dict keys of stage/category maps, scalar types,
fake numbers/bools, CSV formulas, single-surface history poison).
This round attacks what neither tried:

* unknown-field *keys* themselves (snake_case title as a column name),
* fractional-float digit channels (unrounded stage/duration seconds),
* digit channels inside format-kept fields (invalid ``at`` timestamps,
  unbounded ``app_version``/``os`` components),
* malformed-type crashes -- including a poisoned old history row that
  blocks every future audit append, and ``write()`` raising despite its
  "never raises" contract,
* the write-failure log line, the pre-existing rotated ``audit.1.jsonl``,
  permissions after history rewrite/rotation, and symlink following in
  CSV export / history rewrite,
* compliance tokens fabricated by free text that merely mentions them
  (``egress_unknown`` / ``[E8003]`` / ``[Errno 13]`` as a file name),
* environment-derived ``build``/``os`` in the raw new line, and the
  hash chain after a line longer than the 64 KiB tail window.

Criterion unchanged: no audit surface (new line, history on disk, CSV
export, audit log line) carries free text or a phone-sized digit string,
compliance facts are neither fabricated nor lost, and malformed input
never crashes or blocks the audit trail. Synthetic data only.
"""
import csv
import json
import logging
import os
import stat

import pytest

import utils.audit as audit_module
import utils.build_info as build_info
from utils.audit import (AuditRecord, _append_line, _mask_audit_error,
                         _sanitize_export_row, _sanitize_history,
                         export_csv, write)

TITLE = "اجتماع Schoology الأسبوعي مع الفريق"
TITLE_SNAKE = "schoology_weekly_meeting_with_team"
PHONE = "966551234567"


def dumped(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def assert_no_title_or_phone(value):
    text = dumped(value)
    assert "Schoology" not in text
    assert "schoology" not in text
    assert "اجتماع" not in text
    assert PHONE not in text


# ------------------------------------------------- unknown-field keys
def test_unknown_snake_case_key_must_not_carry_title_in_export_row():
    # Adversary 1 checked the unknown field's *value*; the key itself is
    # free text when it is snake_case, and it survives verbatim.
    out = _sanitize_export_row({TITLE_SNAKE: 1, "layla_altest_phone": 2})
    assert_no_title_or_phone(out)
    assert "layla" not in dumped(out)


def test_unknown_snake_case_key_must_not_persist_in_history(tmp_path):
    path = tmp_path / "audit.jsonl"
    row = {"status": "failed", "error": "RuntimeError: [تفاصيل محذوفة]",
           TITLE_SNAKE: 1, "source_name": "", "job_dir": "", "outputs": []}
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    _sanitize_history(path)
    assert_no_title_or_phone(path.read_text(encoding="utf-8"))


def test_unknown_snake_case_key_stays_out_of_csv(tmp_path):
    # The CSV surface already restricts headers to known fields; pin it.
    row = {"status": "failed", "error": "RuntimeError: [تفاصيل محذوفة]",
           TITLE_SNAKE: 1}
    (tmp_path / "audit.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    target = export_csv(tmp_path)
    text = target.read_text(encoding="utf-8-sig")
    assert_no_title_or_phone(text)
    with open(target, encoding="utf-8-sig", newline="") as handle:
        assert TITLE_SNAKE not in (csv.DictReader(handle).fieldnames or [])


# ------------------------------------------- fractional-float channel
def test_stage_seconds_fraction_must_not_encode_phone_in_new_line():
    # duration/elapsed are rounded in as_line; stage_seconds is not, so
    # the fractional part is an unbounded digit channel.
    line = AuditRecord(
        stage_seconds={"transcription": 0.966551234567}).as_line()
    assert "966551" not in dumped(line["stage_seconds"])


@pytest.mark.parametrize("row", [
    {"duration_seconds": 2940.966551234567},
    {"elapsed_seconds": 601.966551234567},
    {"stage_seconds": {"document": 3.966551234567}},
])
def test_export_float_fraction_must_not_encode_phone(row):
    assert "966551" not in dumped(_sanitize_export_row(dict(row)))


def test_float_fraction_must_not_persist_in_history_or_csv(tmp_path):
    path = tmp_path / "audit.jsonl"
    row = {"status": "completed", "error": "",
           "duration_seconds": 1.966551234567,
           "stage_seconds": {"document": 0.966551234567}}
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    _sanitize_history(path)
    assert "966551" not in path.read_text(encoding="utf-8")
    target = export_csv(tmp_path)
    assert "966551" not in target.read_text(encoding="utf-8-sig")


def test_legitimate_stage_seconds_survive():
    line = AuditRecord(stage_seconds={"transcription": 12.5}).as_line()
    assert line["stage_seconds"] == {"transcription": 12.5}
    out = _sanitize_export_row({"duration_seconds": 2940.25})
    assert out["duration_seconds"] == 2940.25


# -------------------------------------- digit channels in kept fields
@pytest.mark.parametrize("row", [
    # Semantically impossible timestamp: every component is a digit
    # chunk of the phone, yet the format regex keeps it verbatim.
    {"at": "9665-51-23T45:67:89+0123"},
    {"app_version": "966.551.234567"},
    {"os": "Windows 966551234567.123"},
])
def test_kept_field_format_must_not_encode_phone(row):
    out = _sanitize_export_row(dict(row))
    assert_no_title_or_phone(out)
    # Separators do not close the channel: strip them and the phone
    # must still not be reconstructable from the kept value.
    digits = "".join(ch for ch in dumped(out) if ch.isdigit())
    assert PHONE not in digits


def test_kept_field_digit_channel_must_not_persist_in_history(tmp_path):
    path = tmp_path / "audit.jsonl"
    row = {"at": "9665-51-23T45:67:89+0123",
           "app_version": "966.551.234567",
           "os": "Windows 966551234567.123", "status": "failed"}
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    _sanitize_history(path)
    text = path.read_text(encoding="utf-8")
    assert_no_title_or_phone(text)
    # The line_hash legitimately contains digits; check the kept
    # fields themselves, separator-stripped.
    row = json.loads(text.splitlines()[0])
    for key in ("at", "app_version", "os"):
        digits = "".join(ch for ch in str(row.get(key, ""))
                         if ch.isdigit())
        assert PHONE not in digits, key


def test_legitimate_kept_fields_survive_export():
    row = {"at": "2026-10-15T10:00:00+0300", "app_version": "1.30.35",
           "os": "Windows 10.0.22631"}
    out = _sanitize_export_row(dict(row))
    for key, value in row.items():
        assert out[key] == value, key


# --------------------------------------------- malformed-type crashes
@pytest.mark.parametrize("kwargs", [
    {"cloud_providers": [["anthropic"]]},
    {"cloud_providers": [{"anthropic": True}]},
    {"permitted_providers": [["openai"]]},
    {"outputs": 966551234567},
    {"outputs": None},
])
def test_new_line_malformed_types_neither_crash_nor_leak(kwargs):
    line = AuditRecord(**kwargs).as_line()  # must not raise
    assert_no_title_or_phone(line)


@pytest.mark.parametrize("row", [
    {"cloud_providers": [["anthropic"]]},
    {"permitted_providers": [{"openai": 1}]},
    {"outputs": {"nested": [TITLE]}},
])
def test_export_malformed_types_neither_crash_nor_leak(row):
    assert_no_title_or_phone(_sanitize_export_row(dict(row)))


def test_write_never_raises_on_malformed_record(tmp_path, monkeypatch):
    # write() documents "لا يرمي أبدًا"; as_line() runs outside its try.
    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path / "central"))
    result = write(AuditRecord(status="failed", outputs=123),
                   tmp_path / "job")
    assert isinstance(result, list)


def test_poisoned_history_row_must_not_block_future_appends(
        tmp_path, monkeypatch):
    # One old row with a nested provider list makes _sanitize_history
    # raise on every append: the audit trail silently stops forever.
    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path / "central"))
    job = tmp_path / "job"
    job.mkdir()
    (job / "audit.jsonl").write_text(
        json.dumps({"status": "failed",
                    "cloud_providers": [["anthropic"]]}) + "\n",
        encoding="utf-8")
    written = write(AuditRecord(status="completed"), job)
    assert job / "audit.jsonl" in written
    lines = (job / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert any(json.loads(line).get("status") == "completed"
               for line in lines)


# ------------------------------------------- log / rotated / permissions
def test_write_failure_log_must_not_carry_directory_title(
        tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path / "central"))
    blocker = tmp_path / TITLE  # a file where a directory is expected
    blocker.write_text("x", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="video_ai_doc"):
        write(AuditRecord(status="failed"), blocker)
    assert_no_title_or_phone(caplog.text)


def test_preexisting_rotated_history_must_not_stay_poisoned(tmp_path):
    # audit.1.jsonl from an old version: appends sanitize only the main
    # file (rotation branch aside), so the rotated title lives forever.
    (tmp_path / "audit.1.jsonl").write_text(
        json.dumps({"status": "failed",
                    "error": f"RuntimeError: {TITLE}"},
                   ensure_ascii=False) + "\n", encoding="utf-8")
    (tmp_path / "audit.jsonl").write_text(
        json.dumps({"status": "failed",
                    "error": "RuntimeError: [تفاصيل محذوفة]"}) + "\n",
        encoding="utf-8")
    _append_line(tmp_path, AuditRecord(status="completed").as_line())
    assert_no_title_or_phone(
        (tmp_path / "audit.1.jsonl").read_text(encoding="utf-8"))


def test_history_rewrite_must_not_loosen_permissions(tmp_path):
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps({"status": "failed",
                                "error": "RuntimeError: x"}) + "\n",
                    encoding="utf-8")
    path.chmod(0o600)
    _sanitize_history(path)
    if os.name != 'nt':  # Windows: ACL لا بتات POSIX
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def test_rotation_rewrite_must_not_loosen_permissions(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_module, "MAX_AUDIT_BYTES", 10)
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps({"status": "failed",
                                "error": "RuntimeError: x"}) + "\n",
                    encoding="utf-8")
    path.chmod(0o600)
    _append_line(tmp_path, AuditRecord(status="completed").as_line())
    rotated = tmp_path / "audit.1.jsonl"
    assert rotated.is_file()
    if os.name != 'nt':
        assert stat.S_IMODE(rotated.stat().st_mode) & 0o077 == 0
    if os.name != 'nt':  # Windows: ACL لا بتات POSIX
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


# ------------------------------------------------------------ symlinks
def test_export_csv_must_not_follow_symlink_over_victim(tmp_path):
    (tmp_path / "audit.jsonl").write_text(
        json.dumps({"status": "failed", "error": ""}) + "\n",
        encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL", encoding="utf-8")
    try:
        (tmp_path / "audit.csv").symlink_to(victim)
    except OSError:
        pytest.skip("symlinks unavailable")
    export_csv(tmp_path)
    assert victim.read_text(encoding="utf-8") == "ORIGINAL"


def test_history_rewrite_must_not_follow_tmp_symlink_over_victim(tmp_path):
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps({"status": "failed",
                                "error": "RuntimeError: x"}) + "\n",
                    encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL", encoding="utf-8")
    try:
        path.with_suffix(".jsonl.tmp").symlink_to(victim)
    except OSError:
        pytest.skip("symlinks unavailable")
    _sanitize_history(path)
    assert victim.read_text(encoding="utf-8") == "ORIGINAL"


# -------------------------------------- fabricated compliance tokens
@pytest.mark.parametrize("error,token", [
    # The token is part of a file name in free text, not a fact the
    # pipeline emitted; masking must not promote it to a compliance
    # label/code. Real forms are anchored (head / after the type).
    ("RuntimeError: failed on egress_unknown.mp4", "egress_unknown"),
    ("ValueError: egress_unknown is the file name", "egress_unknown"),
    ("RuntimeError: file [E8003] meeting.mp4 is missing", "[E8003]"),
    ("RuntimeError: file [Errno 13] meeting.mp4 is locked", "[Errno 13]"),
])
def test_free_text_mention_must_not_fabricate_token(error, token):
    assert token not in _mask_audit_error(error)


def test_real_anchored_tokens_still_survive():
    assert "[E8003]" in _mask_audit_error(
        "RuntimeError: [E8003] masking gate blocked")
    assert "[Errno 2]" in _mask_audit_error(
        "FileNotFoundError: [Errno 2] No such file")
    assert "egress_unknown" in _mask_audit_error(
        "RuntimeError: boom | egress_unknown: TimeoutError")


# --------------------------------------- environment-derived raw fields
def test_build_env_value_must_not_enter_raw_line_verbatim(monkeypatch):
    # Export validates build; the raw new line takes MOEEN_BUILD_ID /
    # BUILD_ID file content verbatim.
    monkeypatch.setenv("MOEEN_BUILD_ID", TITLE)
    build_info.build_id.cache_clear()
    try:
        line = AuditRecord().as_line()
    finally:
        build_info.build_id.cache_clear()
    assert_no_title_or_phone(line["build"])


def test_os_release_must_not_enter_raw_line_verbatim(monkeypatch):
    monkeypatch.setattr(audit_module.platform, "system", lambda: "Linux")
    monkeypatch.setattr(audit_module.platform, "release", lambda: TITLE)
    assert_no_title_or_phone(AuditRecord().as_line()["os"])


def test_own_os_value_survives_export_roundtrip():
    # Whatever as_line() emits for os must be a value export keeps;
    # otherwise every exported row silently loses the OS fact.
    line = AuditRecord().as_line()
    assert _sanitize_export_row(dict(line))["os"] == line["os"]


# ------------------------------------------------- outputs / hash chain
def test_outputs_count_is_bounded_in_new_line():
    # Every other list/map in the line is allowlist-bounded; outputs is
    # not, so one record can mint a megabyte audit line.
    line = AuditRecord(outputs=["x"] * 5000).as_line()
    assert len(line["outputs"]) <= 256


def test_hash_chain_survives_line_longer_than_tail_window(tmp_path):
    # _last_line_hash reads only the last 64 KiB; a longer previous
    # line makes prev_hash silently wrong (chain broken, not detected).
    row = {"status": "completed", "error": "",
           "outputs": ["sha256:abcdef012345"] * 5000}
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    _append_line(tmp_path, AuditRecord(status="completed").as_line())
    lines = path.read_text(encoding="utf-8").splitlines()
    first, second = json.loads(lines[0]), json.loads(lines[1])
    # Sanitizing caps outputs, so the persisted line is short again;
    # the chain must still link to the sanitized first line.
    assert second["prev_hash"] == first["line_hash"]


def test_outputs_string_and_dict_are_hashed_not_leaked():
    # Holds today; pin the shapes adversary 2 did not try for outputs.
    assert_no_title_or_phone(AuditRecord(outputs=TITLE).as_line())
    assert_no_title_or_phone(AuditRecord(outputs={TITLE: 1}).as_line())
    assert_no_title_or_phone(_sanitize_export_row({"outputs": TITLE}))
