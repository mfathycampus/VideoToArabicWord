"""إيقاف مؤقت وانقطاع كهرباء/شبكة بلا خصم مضاعف وبلا خسارة نتيجة مدفوعة.

العطل الأصلي (فحص 2026-12-25): الإيقاف المؤقت لا يغطي مراحل الذكاء
الاصطناعي فيكمل الخصم دفعةً بعد دفعة، والإلغاء لا يُفحص بعد عودة
HTTP فيُبتلع عند حدود الدفعة وتُفتح دفعة تالية (الملخّص التنفيذي)،
وإعادة التشغيل بعد انقطاع تعيد دفعات الصياغة بمفاتيح منع تكرار
جديدة فيخصم الخادم ثانية.

المزوّد الوهمي هنا يحاكي دفتر خصم الخادم المُدار: مفتاحٌ خُصم من
قبل يعود بـ``DuplicateChargeError`` (409) بلا خصم إضافي، ومفتاح
جديد يخصم مرة. «القتل» = استثناء قاطع بعد الخصم وقبل عودة الردّ،
و«إعادة التشغيل» = مخزن حفظ جديد على المجلد نفسه وبالهوية نفسها.
"""
import json
import threading

import pytest

import ai.providers as providers
from ai.checkpoint import AICheckpointStore
from core.exceptions import PipelineCancelledError
from utils.cancellation import CancellationToken


class SimulatedKill(BaseException):
    """قتل العملية/انقطاع الكهرباء أثناء HTTP — لا يُلتقط كخطأ مزوّد."""


class FakeManagedServer:
    """دفتر خصم الخادم: كل مفتاح جديد خصمٌ واحد، والمكرر رفض بلا خصم."""

    def __init__(self):
        self.info = providers.ProviderInfo(
            "maeen_managed", "مُدار وهمي", False, "")
        self.model = ""
        self.charged_keys = []       # مفاتيح خُصمت فعلًا، بالترتيب
        self.calls = []              # كل محاولة HTTP وصلت الخادم
        self.on_call = None          # خطّاف اختبار: (رقم النداء, المفتاح)

    def complete(self, system, user, max_tokens=2048, timeout=180):
        key = providers._IDEMPOTENCY_KEY.get()
        self.calls.append(key)
        if self.on_call is not None:
            self.on_call(len(self.calls), key, user)
        if key in self.charged_keys:
            raise providers.DuplicateChargeError(
                "هذا الطلب اكتمل وخُصم من رصيدك من قبل، ولم يُخصم "
                "شيء إضافي الآن.")
        self.charged_keys.append(key)
        return f"نتيجة:{user}"


@pytest.fixture()
def job(tmp_path):
    """مهمة بمخزن حفظ؛ ``restart`` يحاكي عملية جديدة بعد انقطاع."""
    directory = tmp_path / "job" / "ai_checkpoints"
    scope = "source-fp\0job-1\0job-dir"

    class Job:
        def __init__(self):
            self.token = None

        def start(self):
            self.token = providers.set_ai_checkpoint_store(
                AICheckpointStore(directory, scope))
            return self

        def restart(self):
            if self.token is not None:
                providers.reset_ai_checkpoint_store(self.token)
            return self.start()

        def stop(self):
            if self.token is not None:
                providers.reset_ai_checkpoint_store(self.token)
                self.token = None

    instance = Job().start()
    yield instance
    instance.stop()


def call(server, user, token=None):
    return providers.complete_with_retry(
        server, "نظام", user, cancel_token=token or CancellationToken())


# ── استئناف من نقطة الحفظ: صفر إرسال وصفر خصم للدفعات المكتملة ──────
def test_restart_resumes_from_checkpoint_without_recharging(job):
    server = FakeManagedServer()
    assert call(server, "دفعة 1") == "نتيجة:دفعة 1"
    assert call(server, "دفعة 2") == "نتيجة:دفعة 2"
    keys_before = list(server.charged_keys)
    assert len(keys_before) == 2

    job.restart()                      # قتل/انقطاع ثم إعادة تشغيل
    # إعادة تشغيل المهمة تعيد النداءات بالترتيب نفسه: المحفوظ يعود
    # من القرص بلا HTTP، والجديد وحده يُرسل ويُخصم.
    assert call(server, "دفعة 1") == "نتيجة:دفعة 1"
    assert call(server, "دفعة 2") == "نتيجة:دفعة 2"
    assert len(server.calls) == 2, "أُعيد إرسال دفعة محفوظة"
    assert call(server, "دفعة 3") == "نتيجة:دفعة 3"
    assert server.charged_keys[:2] == keys_before
    assert len(server.charged_keys) == 3


def test_same_key_across_restart_when_killed_during_http(job):
    """خصم الخادم ثم ماتت العملية قبل عودة الردّ: نفس المفتاح، صفر ثانٍ."""
    server = FakeManagedServer()

    def kill_after_charge(number, key, user):
        if number == 1:
            # الخادم خصم فعلًا ثم انقطعت الكهرباء قبل وصول الردّ.
            server.charged_keys.append(key)
            raise SimulatedKill()

    server.on_call = kill_after_charge
    with pytest.raises(SimulatedKill):
        call(server, "دفعة 1")
    assert len(server.charged_keys) == 1
    first_key = server.calls[0]

    server.on_call = None
    job.restart()
    # الاستئناف يحمل المفتاح نفسه حرفيًا فيرفضه الخادم بلا خصم ثانٍ،
    # وتُوسم الدفعة مفقودة النتيجة بدل إعادة إرسالها كل مرة.
    with pytest.raises(providers.DuplicateChargeError):
        call(server, "دفعة 1")
    assert server.calls[1] == first_key, "مفتاح جديد لنفس الدفعة"
    assert len(server.charged_keys) == 1, "خصم مضاعف"

    job.restart()
    calls_before = len(server.calls)
    with pytest.raises(providers.DuplicateChargeError):
        call(server, "دفعة 1")
    assert len(server.calls) == calls_before, "دفعة مفقودة أُعيد إرسالها"
    assert len(server.charged_keys) == 1


def test_pending_intent_written_before_http(job, tmp_path):
    """سجلّ النيّة على القرص قبل مغادرة أي بايت — شاهد ما قد يُخصم."""
    server = FakeManagedServer()
    seen = {}

    def inspect(number, key, user):
        path = tmp_path / "job" / "ai_checkpoints" / f"{key}.json"
        seen["record"] = json.loads(path.read_text(encoding="utf-8"))

    server.on_call = inspect
    call(server, "دفعة 1")
    assert seen["record"]["status"] == "pending"
    # وبعد العودة صارت النتيجة محفوظة.
    path = (tmp_path / "job" / "ai_checkpoints"
            / f"{server.charged_keys[0]}.json")
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["status"] == "done"
    assert record["result"] == "نتيجة:دفعة 1"
    # نصّ الطلب لا يُحفظ — بصمته فقط (النتيجة وحدها محفوظة).
    assert "نظام" not in path.read_text(encoding="utf-8")
    assert set(record) == {"schema", "key", "fingerprint", "status",
                           "result", "at"}


def test_identical_batches_are_distinct_but_stable(job):
    """دفعتان متماثلتان نداءان مختلفان، وترتيبهما ثابت عبر الاستئناف."""
    server = FakeManagedServer()
    assert call(server, "نفس النص") == "نتيجة:نفس النص"
    assert call(server, "نفس النص") == "نتيجة:نفس النص"
    assert len(set(server.charged_keys)) == 2

    job.restart()
    assert call(server, "نفس النص") == "نتيجة:نفس النص"
    assert call(server, "نفس النص") == "نتيجة:نفس النص"
    assert len(server.calls) == 2, "أُعيد إرسال دفعة متماثلة محفوظة"
    assert len(server.charged_keys) == 2


def test_different_job_scope_gets_different_key(tmp_path):
    server = FakeManagedServer()
    for scope in ("job-a", "job-b"):
        token = providers.set_ai_checkpoint_store(AICheckpointStore(
            tmp_path / scope, scope))
        try:
            call(server, "دفعة 1")
        finally:
            providers.reset_ai_checkpoint_store(token)
    assert len(set(server.charged_keys)) == 2


def test_truncated_reply_checkpointed_not_recharged(job):
    server = FakeManagedServer()

    def truncate(number, key, user):
        server.charged_keys.append(key)
        raise providers.ResponseTruncatedError("قُطع", partial="جزئي")

    server.on_call = truncate
    with pytest.raises(providers.ResponseTruncatedError):
        call(server, "دفعة 1")

    server.on_call = None
    job.restart()
    with pytest.raises(providers.ResponseTruncatedError) as caught:
        call(server, "دفعة 1")
    assert caught.value.partial == "جزئي"
    assert len(server.calls) == 1, "أُعيد دفع نداء مقطوع مدفوع"
    assert len(server.charged_keys) == 1


# ── الإيقاف المؤقت يغطي مراحل الذكاء الاصطناعي ──────────────────────
def test_pause_blocks_ai_call_until_resume(job):
    server = FakeManagedServer()
    token = CancellationToken()
    token.pause()
    done = threading.Event()
    outcome = {}

    def run():
        outcome["result"] = call(server, "دفعة 1", token)
        done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert not done.wait(timeout=0.5), "نداء AI غادر رغم الإيقاف المؤقت"
    assert server.calls == [], "خصم أثناء الإيقاف المؤقت"
    token.resume()
    assert done.wait(timeout=5)
    assert outcome["result"] == "نتيجة:دفعة 1"
    assert len(server.charged_keys) == 1


def test_pause_during_ai_stops_next_batch_charge(job):
    """إيقاف أثناء دفعة جارية: تكتمل وتُحفظ، ولا دفعة تالية تُخصم."""
    server = FakeManagedServer()
    token = CancellationToken()

    def pause_midway(number, key, user):
        if number == 1:
            token.pause()

    server.on_call = pause_midway
    assert call(server, "دفعة 1", token) == "نتيجة:دفعة 1"

    done = threading.Event()

    def run():
        call(server, "دفعة 2", token)
        done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert not done.wait(timeout=0.5), "الدفعة التالية غادرت رغم الإيقاف"
    assert len(server.charged_keys) == 1, "خصم ثانٍ بعد الإيقاف المؤقت"
    token.resume()
    assert done.wait(timeout=5)
    assert len(server.charged_keys) == 2


# ── فحص الإلغاء بعد عودة HTTP ───────────────────────────────────────
def test_cancel_after_http_saves_result_and_stops(job):
    """إلغاء أثناء HTTP: النتيجة المدفوعة تُحفظ، ولا دفعة تالية."""
    server = FakeManagedServer()
    token = CancellationToken()
    server.on_call = lambda number, key, user: token.cancel()

    with pytest.raises(PipelineCancelledError):
        call(server, "دفعة 1", token)
    assert len(server.charged_keys) == 1

    # الاستئناف بعد الإلغاء يقرأ النتيجة المحفوظة: صفر إرسال وخصم.
    server.on_call = None
    job.restart()
    assert call(server, "دفعة 1") == "نتيجة:دفعة 1"
    assert len(server.calls) == 1
    assert len(server.charged_keys) == 1


def test_cancel_during_http_error_prevents_retry(job, monkeypatch):
    monkeypatch.setattr(providers, "BACKOFF_SECONDS", 0)
    server = FakeManagedServer()
    token = CancellationToken()

    def fail_and_cancel(number, key, user):
        token.cancel()
        raise providers.RewriteUnavailableError("عابر", retryable=True)

    server.on_call = fail_and_cancel
    with pytest.raises(PipelineCancelledError):
        call(server, "دفعة 1", token)
    assert len(server.calls) == 1, "أُعيدت محاولة بعد الإلغاء"


def test_cancel_while_paused_releases_ai_call(job):
    server = FakeManagedServer()
    token = CancellationToken()
    token.pause()
    outcome = {}

    def run():
        try:
            call(server, "دفعة 1", token)
        except PipelineCancelledError:
            outcome["cancelled"] = True

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    token.cancel()
    thread.join(timeout=5)
    assert outcome.get("cancelled") is True
    assert server.calls == []


# ── الإلغاء لا يُبتلع عند حدود دفعة الصياغة ─────────────────────────
def test_rewriter_cancel_does_not_charge_outline(job):
    """كان الإلغاء أثناء دفعة يُبتلع فتُفتح دفعة الملخّص وتُخصم."""
    from ai.rewriter import RewriteConfig, TranscriptRewriter
    from config.schemas import AudioSegment, TranscriptionResult

    server = FakeManagedServer()
    token = CancellationToken()

    def cancel_and_reply(number, key, user):
        token.cancel()
        if key not in server.charged_keys:
            server.charged_keys.append(key)
        return json.dumps({
            "title": "قسم", "summary": "ملخص",
            "paragraphs": ["فقرة عربية كاملة عن الدرس."],
            "steps": [], "notes": [], "figures": []},
            ensure_ascii=False)

    # complete مخصص: يلغي ثم يردّ JSON صالحًا كنداء حقيقي اكتمل.
    server.complete = lambda system, user, max_tokens=2048, timeout=180: \
        cancel_and_reply(len(server.calls) + 1,
                         providers._IDEMPOTENCY_KEY.get(), user)
    transcript = TranscriptionResult(
        language="ar", full_text_raw="شرح", full_text_clean="شرح",
        segments=[AudioSegment(
        id=1, start=0.0, end=30.0,
        text_raw="شرح الدرس الأول بالتفصيل الكافي هنا",
        text_clean="شرح الدرس الأول بالتفصيل الكافي هنا")])
    rewriter = TranscriptRewriter(server, RewriteConfig(enabled=True))
    # كما يفعل الـ pipeline: التوكن في سياق النداءات.
    providers.set_cancel_token(token)
    try:
        with pytest.raises(PipelineCancelledError):
            rewriter.build_plan(transcript, [], "درس", cancel_token=token)
    finally:
        providers.set_cancel_token(None)
    assert len(server.charged_keys) == 1, "خُصم الملخّص بعد الإلغاء"


def test_stale_pending_not_resent_after_server_memory_window(job, tmp_path):
    """pending أقدم من ذاكرة الخادم: لا إعادة إرسال قد تخصم ثانية."""
    import time as time_module

    server = FakeManagedServer()

    def kill(number, key, user):
        server.charged_keys.append(key)
        raise SimulatedKill()

    server.on_call = kill
    with pytest.raises(SimulatedKill):
        call(server, "دفعة 1")
    # تقدّم الزمن يومين: الخادم قد نسي المفتاح.
    path = (tmp_path / "job" / "ai_checkpoints"
            / f"{server.charged_keys[0]}.json")
    record = json.loads(path.read_text(encoding="utf-8"))
    record["at"] = time_module.time() - 48 * 3600
    path.write_text(json.dumps(record, ensure_ascii=False),
                    encoding="utf-8")

    server.on_call = None
    job.restart()
    with pytest.raises(providers.DuplicateChargeError):
        call(server, "دفعة 1")
    assert len(server.calls) == 1, "أُعيد إرسال pending قديم"
    assert len(server.charged_keys) == 1, "خصم مضاعف"
