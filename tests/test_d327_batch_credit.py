"""D-327: رصيد bulk بالمُدار لا يرفض كاذبًا بسبب مكرر/تالف.

عيب جهاز الشغل 2026-12-26 على v1.30.30: عينة (صالح+مكرر مطابق+
تالف) برصيد ظاهر 1792.33 ودفعة نحو دقيقتين رُفضت «رصيد الدقائق
لا يكفي» ووقفت كلها؛ بالمحلي اكتملت وسمّى الملخص الثلاثة. السبب:
التالف جعل المدة مجهولة فالمطلوب None وحارس D-214 يرفض المجهول،
والمكرر حُسب مرتين. المكرر يُتخطى بلا خصم والتالف يفشل منفردًا
قبل أي معالجة مُدارة، فلا يدخلان المطلوب ولا يجعلانه مجهولًا.
المجهول بحق (أداة فحص غائبة) يبقى fail-closed كما D-214.
"""
import pytest

from core.batch import batch_credit_minutes
from core.exceptions import FFmpegExecutionError, FFprobeNotFoundError
from licensing import app_gate


@pytest.fixture
def probe(monkeypatch):
    """مدة بالاسم: valid=120ث، corrupt يرفضه ffprobe، no-tool بلا أداة."""
    import utils.media_probe as media_probe

    def fake_probe_raw(path):
        return {"name": path.name}

    def fake_facts(data, allow_audio_only=False):
        name = data["name"]
        if name.startswith("corrupt"):
            raise FFmpegExecutionError("invalid data")
        if name.startswith("no-tool"):
            raise FFprobeNotFoundError("ffprobe missing")
        if name.startswith("zero"):
            return {"duration_seconds": 0}
        return {"duration_seconds": 120}

    monkeypatch.setattr(media_probe, "probe_raw", fake_probe_raw)
    monkeypatch.setattr(media_probe, "extract_video_facts", fake_facts)


def _sample(tmp_path):
    valid = tmp_path / "valid.mp4"
    valid.write_bytes(b"same-content")
    dup = tmp_path / "dup.mp4"
    dup.write_bytes(b"same-content")
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"not media")
    return [valid, dup, corrupt]


def test_duplicate_and_corrupt_do_not_block_managed_batch(
        tmp_path, probe, monkeypatch):
    needed, unknown, excluded = batch_credit_minutes(_sample(tmp_path))
    assert needed == pytest.approx(2.0)   # الصالح وحده، لا 4 بالمكرر
    assert unknown == 0
    assert excluded == 2                  # مكرر + تالف بلا خصم
    monkeypatch.setattr(app_gate, "current_tier", lambda: "education")
    # رصيد الجهاز الحي يوم العيب: لا رفض كاذب بعد اليوم
    assert not app_gate.managed_credit_insufficient(1792.33, needed)
    # ونقص حقيقي ما زال يمنع بالأرقام نفسها
    assert app_gate.managed_credit_insufficient(1.5, needed)


def test_all_corrupt_or_duplicate_needs_zero_credit(tmp_path, probe):
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"x")
    zero = tmp_path / "zero.mp4"
    zero.write_bytes(b"y")
    needed, unknown, excluded = batch_credit_minutes([corrupt, zero])
    assert (needed, unknown, excluded) == (0.0, 0, 2)


def test_missing_probe_tool_stays_fail_closed(tmp_path, probe):
    valid = tmp_path / "valid.mp4"
    valid.write_bytes(b"a")
    no_tool = tmp_path / "no-tool.mp4"
    no_tool.write_bytes(b"b")
    needed, unknown, _excluded = batch_credit_minutes([valid, no_tool])
    assert needed is None and unknown == 1
