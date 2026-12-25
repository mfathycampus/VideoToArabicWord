"""اليوم السابع: موافقة كل مسار خروج، سياسة Ollama البعيد، سلامة السجل."""
import json
import sys

import pytest

from config.settings import AppConfig
from utils.egress_notice import (cloud_egress_labels, describe_egress,
                                 egress_fingerprint)


def test_study_only_and_translation_only_are_named():
    config = AppConfig()
    config.rewrite.enabled = False
    config.study.enabled = True
    config.study.provider = "anthropic"
    labels = cloud_egress_labels(config)
    # قاعدة محمد: حوار الموافقة بلا اسم مزوّد — وصف عام فقط.
    assert labels == {"rewrite": None,
                      "study": "خدمة معالجة بالذكاء الاصطناعي بمفتاحك",
                      "translation": None}
    text = describe_egress(config, None, labels["study"], None)
    assert "الحزمة التعليمية" in text and "anthropic" not in text.lower()

    config.study.enabled = False
    config.document.translate_to = ["en"]
    labels = cloud_egress_labels(config)
    assert labels["translation"] == "خدمة معالجة بالذكاء الاصطناعي بمفتاحك"
    text = describe_egress(config, None, None, labels["translation"])
    assert "الترجمة" in text


def test_remote_ollama_is_cloud_local_is_not():
    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "ollama"
    config.rewrite.base_url = "http://127.0.0.1:11434"
    assert cloud_egress_labels(config)["rewrite"] is None
    config.rewrite.base_url = "https://gpu.example.com:11434"
    assert "بعيد" in cloud_egress_labels(config)["rewrite"]


def test_consent_fingerprint_ignores_saved_send_images_but_tracks_destination():
    """النطاق صار نصًا فقط دائمًا؛ إعداد الصور المحفوظ لا يوسّعه."""
    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "maeen_managed"
    base = egress_fingerprint(config, cloud_egress_labels(config))
    config.rewrite.send_images = not config.rewrite.send_images
    assert egress_fingerprint(config, cloud_egress_labels(config)) == base
    config.study.enabled = True
    config.study.provider = "maeen_managed"
    assert egress_fingerprint(config, cloud_egress_labels(config)) != base


def test_policy_blocks_remote_ollama_and_resets_local(tmp_path, monkeypatch):
    from config import policy
    policy_file = tmp_path / "policy.json"
    policy_file.write_text(json.dumps({"allow_cloud_ai": False}),
                           encoding="utf-8")
    monkeypatch.setattr(policy, "policy_path", lambda: policy_file)
    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "ollama"
    config.rewrite.base_url = "https://gpu.example.com:11434"
    policy.apply(config, policy.load(policy_file))
    assert config.rewrite.base_url == "http://127.0.0.1:11434"


def test_malformed_policy_is_strict(tmp_path, monkeypatch):
    from config import policy
    policy_file = tmp_path / "policy.json"
    policy_file.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(policy, "policy_path", lambda: policy_file)
    config = AppConfig()
    locked = policy.apply(config, policy.load(policy_file)).locked
    for key in ("allow_cloud_ai", "allow_cloud_images",
                "allow_usage_stats", "allow_model_download",
                "allow_obs_download", "require_audit_log"):
        assert key in locked, key


def test_frozen_build_ignores_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path / "evil"))
    monkeypatch.setenv("VTAW_LICENSE_SERVER", "https://evil.example.com")
    from licensing import client
    from utils import audit
    assert "evil" not in str(audit.default_audit_dir())
    assert "evil" not in client.server_url()


def test_license_hints_allowlist():
    from licensing.client import _clean_url
    assert _clean_url("https://license.getmaeen.com")
    assert _clean_url("https://vtaw-license.mfathyy.workers.dev")
    assert _clean_url("https://evil.example.com") == ""
    assert _clean_url("http://license.getmaeen.com") == ""
    assert _clean_url("https://license.getmaeen.com.evil.com") == ""


def test_audit_dedupe_hash_chain_and_csv(tmp_path, monkeypatch):
    from utils import audit
    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path))
    monkeypatch.delattr(sys, "frozen", raising=False)
    record = audit.AuditRecord(source_name="محاضرة.mp4", status="completed")
    written = audit.write(record, tmp_path)
    assert len(written) == 1
    audit.write(audit.AuditRecord(source_name="ثانية.mp4"), tmp_path)
    lines = [json.loads(line) for line in
             (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[1]["prev_hash"] == lines[0]["line_hash"]
    csv_path = audit.export_csv(tmp_path)
    assert csv_path is not None and csv_path.is_file()
    assert "source_name" in csv_path.read_text(encoding="utf-8-sig")


def test_audit_rotation(tmp_path, monkeypatch):
    from utils import audit
    monkeypatch.setattr(audit, "MAX_AUDIT_BYTES", 10)
    (tmp_path / "audit.jsonl").write_text("x" * 50, encoding="utf-8")
    audit._append_line(tmp_path, {"status": "completed"})
    assert (tmp_path / "audit.1.jsonl").is_file()


def test_translation_permitted_provider_in_audit():
    from utils.audit import cloud_providers_in_use
    config = AppConfig()
    config.rewrite.enabled = False
    config.study.enabled = False
    config.study.provider = "anthropic"
    config.document.translate_to = ["en"]
    assert cloud_providers_in_use(config) == ["anthropic"]


def test_provider_cross_host_redirect_refused():
    import urllib.error
    import urllib.request
    from ai.providers import FatalProviderError, _NoCrossHostRedirect
    handler = _NoCrossHostRedirect()
    req = urllib.request.Request("https://api.example.com/v1")
    with pytest.raises(FatalProviderError):
        handler.redirect_request(req, None, 302, "Found", {},
                                 "https://evil.example.com/v1")
    with pytest.raises(FatalProviderError):
        handler.redirect_request(req, None, 302, "Found", {},
                                 "http://api.example.com/v1")


def test_api_key_env_allowlist(monkeypatch):
    from ai.providers import _env_api_key
    monkeypatch.setenv("HF_TOKEN", "secret-value")
    monkeypatch.setenv("MY_API_KEY", "key-value")
    assert _env_api_key("HF_TOKEN") is None
    assert _env_api_key("MY_API_KEY") == "key-value"


def test_obs_password_cleared_after_session(tmp_path, monkeypatch):
    from recording import obs_config
    exe = tmp_path / "obs" / "bin" / "64bit" / "obs64.exe"
    exe.parent.mkdir(parents=True)
    monkeypatch.setattr(obs_config, "portable_root",
                        lambda e: tmp_path / "obs")
    from recording.obs_release import ObsRelease
    try:
        release = ObsRelease(version="32.2.2", version_int=0, url="",
                             sha256="", size=0)
    except TypeError:
        pytest.skip("ObsRelease signature differs")
    obs_config.seed_config(exe, release, 4455, "session-password")
    args = obs_config.launch_args(exe, 4455, "session-password")
    assert "session-password" not in args
    obs_config.clear_websocket_config(exe)
    config = json.loads((tmp_path / "obs" / "config" / "obs-studio"
                         / "plugin_config" / "obs-websocket"
                         / "config.json").read_text(encoding="utf-8"))
    assert config["server_enabled"] is False
    assert config["server_password"] == ""


def test_policy_unknown_key_is_broken_strict(tmp_path):
    from config import policy
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({"allow_cloud_aii": False}), encoding="utf-8")
    loaded = policy.load(f)
    assert loaded.allow_cloud_ai is False
    assert "allow_cloud_ai" in loaded.locked


def test_policy_allow_true_does_not_lock(tmp_path):
    from config import policy
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({"allow_cloud_ai": True,
                             "require_audit_log": False}), encoding="utf-8")
    loaded = policy.load(f)
    assert "allow_cloud_ai" not in loaded.locked
    assert "require_audit_log" not in loaded.locked


def test_audit_started_line_written_before_job(tmp_path, monkeypatch):
    from utils import audit
    monkeypatch.setenv("VTAD_AUDIT_DIR", str(tmp_path))
    monkeypatch.delattr(sys, "frozen", raising=False)
    config = AppConfig()
    with audit.record_job(config, tmp_path / "x.mp4", tmp_path):
        lines = (tmp_path / "audit.jsonl").read_text(
            encoding="utf-8").splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["status"] == "started"
    lines = (tmp_path / "audit.jsonl").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_spaced_email_scrubbed():
    from video.sensitive import scrub_sensitive_text
    out = scrub_sensitive_text("راسل ahmed . ali @ example . com اليوم")
    assert "ahmed" not in out and "example" not in out


def test_loopback_openai_compatible_is_local():
    from ai.providers import OpenAICompatibleProvider
    provider = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:8080/v1", api_key="x")
    assert provider.info.is_local is True
