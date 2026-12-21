"""بوابة ما قبل الدفع مرآة CI — وإن انحرفت المرآة سقط هذا الاختبار.

وُلدت بعد PR #84: أربع دفعات فاشلة لأن الفحص المحلي كان منتقى
(بوابة واحدة كل مرة) وبيئته ناقصة وشجرته غير المدفوعة. هذه
الاختبارات تثبّت القواعد الثلاث: كل البوابات، فشل مغلق عند نقص
البيئة، وشجرة نظيفة مطابقة.
"""
import sys
from pathlib import Path

from tools import check_before_push as gate

ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_gate_mirrors_every_ci_job():
    """كل أمر حاسم في ci.yml له مقابل في البوابة — لا بوابة منسية."""
    commands = [" ".join(g.command) for g in gate.build_gates("py", "lockpy")]
    joined = "\n".join(commands)
    for needle in ("ruff check", "tools/typecheck.py", "node --test",
                   "tools/doctor.py", "pytest", "--cov-fail-under=80",
                   "tools/run_acceptance.py", "--pytest-junit"):
        assert needle in joined, f"بوابة غائبة من المرآة: {needle}"
        assert needle.split("=")[0] in CI, f"CI تغيّر: {needle} لم يعد فيه"


def test_ci_env_forces_required_fixtures():
    """Tesseract والتمييز مطلوبان لا متخطَّيان — كما في وظيفة Linux."""
    assert gate.CI_ENV["VTAD_REQUIRE_TESSERACT"] == "1"
    assert gate.CI_ENV["VTAD_REQUIRE_DIARIZATION"] == "1"
    assert 'VTAD_REQUIRE_DIARIZATION: "1"' in CI


def test_dirty_tree_blocks(monkeypatch):
    monkeypatch.setattr(gate, "_git", lambda *a: {
        ("rev-parse", "HEAD"): "abc123",
        ("branch", "--show-current"): "feature/x",
        ("status", "--porcelain"): " M core/pipeline.py",
    }.get(a, ""))
    report = gate.Report()
    gate.check_tree(report)
    assert not report.ok
    assert any("غير نظيفة" in b for b in report.blockers)


def test_branch_behind_remote_blocks(monkeypatch):
    """دفعة لقطة على البعيد ليست محليًا — الفحص عليها كذب."""
    answers = {
        ("rev-parse", "HEAD"): "abc123",
        ("branch", "--show-current"): "feature/x",
        ("status", "--porcelain"): "",
        ("rev-parse", "--abbrev-ref", "--symbolic-full-name",
         "@{upstream}"): "origin/feature/x",
        ("rev-list", "--count", "HEAD..origin/feature/x"): "3",
    }
    monkeypatch.setattr(gate, "_git", lambda *a: answers.get(a, ""))
    report = gate.Report()
    gate.check_tree(report)
    assert any("متأخر 3" in b for b in report.blockers)


def test_missing_lock_env_blocks_not_skips(tmp_path):
    # sys.executable لا "python3.12" حرفيًا: الاسم الحرفي غائب على
    # Windows ووظيفة Ubuntu/Python 3.10، فأسقط CI في ثلاث مصفوفات
    # ونجح في Ubuntu 3.12 وحدها حيث المفسّر مثبَّت بهذا الاسم.
    report = gate.Report()
    gate.check_environment(report, sys.executable,
                           str(tmp_path / "nope" / "python"))
    assert any("مفسّر القفل غائب" in b for b in report.blockers)
    assert not report.ok


def test_missing_interpreter_blocks_not_crashes(tmp_path):
    """مفسّر غائب مانعٌ مبلَّغ — البوابة تفشل مغلقة ولا تنهار."""
    report = gate.Report()
    gate.check_environment(report, str(tmp_path / "no-such-python"),
                           str(tmp_path / "nope" / "python"))
    assert report.blockers
    assert not report.ok


def test_all_gates_run_even_when_first_fails(monkeypatch):
    """الفشل يُجمع دفعة واحدة — لا إصلاح على دفعات كما في PR #84."""
    ran = []

    class Proc:
        returncode = 1
        stdout = "boom"
        stderr = ""

    def fake_run(cmd, env=None, cwd=gate.ROOT):
        ran.append(cmd)
        return Proc()

    monkeypatch.setattr(gate, "_run", fake_run)
    report = gate.Report()
    gate.run_gates(report, "py", "lockpy")
    assert len(ran) == len(gate.build_gates("py", "lockpy")) == 6
    assert all(g.ok is False for g in report.gates)
    assert not report.ok


def test_unproven_matrix_is_declared():
    """Windows و3.10 لا يُدّعى إثباتهما محليًا."""
    report = gate.Report()
    assert any("Windows" in u for u in report.unproven)
    assert any("3.10" in u for u in report.unproven)
