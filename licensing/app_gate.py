"""الواجهة التي يستعملها التطبيق: فحصٌ واحد، وتفعيلٌ واحد.

بقية الحزمة تفاصيل. هذا الملف كل ما يحتاجه ``app.py`` والواجهة.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from licensing import client
from licensing.fingerprint import device_fingerprint, legacy_fingerprint
from licensing.gate import Status, Verdict, evaluate, record_use
from licensing.lease import LeaseError
from licensing.signing import verify
from licensing.state import StateStore
from utils.heartbeat import heartbeat_action
from utils.logger import logger

_device: Optional[str] = None
_legacy: Optional[tuple] = None
_store: Optional[StateStore] = None

#: D-449: كتابة حالة الترخيص (3 مواضع) لا تجري على خيط الواجهة
#: أبدًا — tick الرصيد كل 4 ثوانٍ يستدعي check() فحجبت كتابة
#: بطيئة الواجهة 11 ثانية. التسجيل في خيط عامل واحد مدمج
#: الطلبات، وقفل واحد يحميه من سباق تثبيت عقد جديد فيرجع بعقد
#: قديم فوق الجديد.
_record_lock = threading.Lock()
_record_state_lock = threading.Lock()
_record_thread: Optional[threading.Thread] = None
_record_pending_now: Optional[float] = None


def _record_use_worker() -> None:
    global _record_thread, _record_pending_now
    while True:
        with _record_state_lock:
            now = _record_pending_now
            _record_pending_now = None
            if now is None:
                _record_thread = None
                return
        try:
            with _record_lock:
                record_use(store(), now)
        except Exception:                              # noqa: BLE001
            logger.exception("تعذّر تسجيل استخدام الترخيص")


def _record_use_async(now: Optional[float] = None) -> None:
    """يجدول تسجيل «رأيت هذا الوقت» خارج خيط الواجهة، مدمجًا."""
    global _record_thread, _record_pending_now
    with _record_state_lock:
        _record_pending_now = time.time() if now is None else now
        if _record_thread is not None and _record_thread.is_alive():
            return
        _record_thread = threading.Thread(
            target=_record_use_worker, name="license-record-use",
            daemon=True)
        _record_thread.start()


def _flush_record_use(timeout: float = 5.0) -> None:
    """ينتظر اكتمال التسجيل المجدول (اختبارات/إغلاق نظيف)."""
    with _record_state_lock:
        thread = _record_thread
    if thread is not None:
        thread.join(timeout)


def machine_ids() -> tuple:
    """كل بصمات هذا الجهاز: الحالية أولًا، ثم ما سبقها (1.22.7).

    عقدٌ صدر لأيٍّ منها عقدٌ لهذا الجهاز. عقدٌ نُسخ من جهاز آخر لا يطابق أيًّا
    منها، فيُرفض كما كان.
    """
    global _device, _legacy
    if _device is None:
        _device = device_fingerprint()
    if _legacy is None:
        try:
            _legacy = (legacy_fingerprint(),)
        except Exception:                              # noqa: BLE001
            _legacy = ()
    return (_device, *(d for d in _legacy if d and d != _device))


def device_id() -> str:
    """البصمة التي يعرف بها الخادم هذا الجهاز الآن.

    هي بصمة العقد المثبَّت إن كانت من بصمات هذا الجهاز (عقدٌ صدر قبل 1.22.7
    ببصمة قديمة، ولم يُجدَّد بعد)، وإلا البصمة الحالية. يُرسَل هذا لا غيره في
    ترويسة «المُدار» والإحصاءات: الخادم لا يعرف الجديدة قبل الانتقال.
    """
    ids = machine_ids()
    try:
        bound = verify(store().read().get("lease") or "").device
    except Exception:                                  # noqa: BLE001
        return ids[0]
    return bound if bound in ids else ids[0]


def _previous_id() -> str:
    """بصمة قديمة لهذا الجهاز ما زال العقد المثبَّت مربوطًا بها، أو ""."""
    bound = device_id()
    return bound if bound != machine_ids()[0] else ""


def _previous_kw() -> dict:
    previous = _previous_id()
    return {"previous": previous} if previous else {}


def store() -> StateStore:
    global _store
    if _store is None:
        ids = machine_ids()
        _store = StateStore(ids[0], legacy_devices=ids[1:])
    return _store


def licensing_enabled() -> bool:
    """نسخة التطوير بلا مفتاح عام مضمَّن لا تُقفل نفسها."""
    from licensing.keys import PUBLIC_KEY_B64

    return bool(PUBLIC_KEY_B64)


def check(app_version: str = "", now: Optional[float] = None) -> Verdict:
    """الحالة الآن، مع تسجيل «رأيت هذا الوقت» في كل المواضع."""
    if not licensing_enabled():
        return Verdict(Status.ACTIVE, "نسخة تطوير بلا ترخيص.", None, 10 ** 6, 0)
    verdict = evaluate(store(), device_id(), now)
    # يُسجَّل دائمًا — حتى قبل التفعيل: وقتٌ لم يُسجَّل لا يكشف إرجاع
    # الساعة. لكن خارج خيط الواجهة (D-449): check() يُستدعى من tick
    # الرصيد كل 4 ثوانٍ وكتابة الحالة البطيئة حجبت الواجهة 11 ثانية.
    _record_use_async(now)
    return verdict


def current_code() -> Optional[str]:
    """كود التفعيل من العقد المحفوظ، أو ``None`` إن لم يُفعَّل شيء.

    يستعمله المزوّد المُدار بدل مفتاح Claude. لا شبكة هنا ولا رمي.
    """
    try:
        lease = verify(store().read().get("lease") or "")
    except Exception:                                  # noqa: BLE001
        return None
    return lease.code or None


def current_tier() -> str:
    """طبقة الترخيص من العقد الموقَّع: ``trial`` أو ``solo`` أو ``team`` أو ``managed``.

    العقود القديمة بلا حقل ``tier`` تُستنتج من اسم الخطة (تبدأ بـ«تجربة»).
    فارغة إن لم يُفعَّل شيء أو في نسخة التطوير. لا شبكة ولا رمي.
    """
    if not licensing_enabled():
        return ""
    try:
        lease = verify(store().read().get("lease") or "")
    except Exception:                                  # noqa: BLE001
        return ""
    return tier_of(lease)


_PLAN_LABELS = {"free": "المجانية", "solo": "الأساسية",
                "managed": "الذكاء الاصطناعي",
                "education": "التعليمية والفرق", "trial": "التجريبية",
                "team": "الفرق"}


def mask_code(code: str) -> str:
    """الكود للعرض: آخر أربعة فقط — الصريح لا يظهر على الشاشة أبدًا."""
    code = (code or "").strip()
    if not code:
        return "غير مفعّل"
    if len(code) <= 4:
        return "•" * len(code)
    return f"••••{code[-4:]}"


def plan_label(lease) -> str:
    """اسم الباقة كما يُعرض للعميل من العقد الموقَّع وحده (H30).

    طبقة معروفة ← اسمها الرسمي؛ وإلا اسم الخطة في العقد كما هو؛
    عقد بلا طبقة وبلا اسم ← «غير مسمّاة في العقد» صراحة، لا اسم
    مخترع. بلا عقد ← فارغ. لا كود هنا أبدًا.
    """
    if lease is None:
        return ""
    return _PLAN_LABELS.get(tier_of(lease)) \
        or (getattr(lease, "plan", "") or "").strip() \
        or "غير مسمّاة في العقد"


def license_details_text(lease) -> str:
    """تفاصيل الباقة كما يراها العميل في الإعدادات (D-325/D-345).

    من العقد الموقَّع وصلاحياته وحدها: اسم الباقة وحد الأجهزة والدقائق
    الشهرية والانتهاء والكود مقنّعًا. عقد قديم بلا طبقة/حد يُقال صراحة
    «غير مسمّاة/غير محدد» — لا ادعاء «غير محدود» بلا دليل في العقد.
    """
    if lease is None:
        return "لا كود مفعّل على هذا الجهاز بعد."
    from licensing.entitlements import resolve

    tier = tier_of(lease)
    plan = plan_label(lease)
    ent = resolve(tier, getattr(lease, "extra", None) or {})
    devices = ent.get("devices") or 0
    lines = [f"الباقة: {plan}",
             f"حد الأجهزة: {devices if devices else 'غير محدد في العقد'}"]
    minutes = ent.get("managed_minutes") or 0
    if minutes:
        lines.append("دقائق المعالجة بالذكاء الاصطناعي شهريًا: "
                     f"{minutes}")
    if ent.get("priority_support"):
        lines.append("دعم الأولوية: متاح")
    if getattr(lease, "expires_at", 0):
        from datetime import datetime, timezone

        expiry = (datetime.fromtimestamp(lease.expires_at, tz=timezone.utc)
                  .astimezone().strftime("%Y-%m-%d"))
        lines.append(f"ينتهي: {expiry}")
    lines.append(f"كود التفعيل: {mask_code(getattr(lease, 'code', ''))}")
    return "\n".join(lines)


def managed_allowed() -> bool:
    """هل يُعرض «معين المُدار» في الواجهة؟ فقط لكودٍ أُصدر من باقة «مُدار».

    كود «مفتاحك» أو التجربة لا رصيد له عند الخادم: عرض الخيار له يقود
    المستخدم إلى رفضٍ لا يفهم سببه.
    """
    return _lease_usable() and current_tier() in ("managed", "free", "education")


def is_trial() -> bool:
    return current_tier() == "trial"


def is_free() -> bool:
    return current_tier() == "free"


_MANAGED_CREDIT_TIERS = ("free", "managed", "education")


def managed_credit_unknown(known_minutes, stale: bool = False) -> bool:
    """رصيد مُدار بلا قراءة حديثة صالحة: غير مقروء أو آخر معروف قديم.

    D-214: مهمة 31 دقيقة بدأت برصيد «آخر معروف» 30 بعد فشل قراءة
    شبكي ووصلت 12٪ قبل الإلغاء — آخر معروف للعرض موسومًا فقط، لا
    إذن بدء. باقة بلا رصيد مُدار لا تُمنع بهذا الحارس.
    """
    if current_tier() not in _MANAGED_CREDIT_TIERS:
        return False
    return bool(stale) or client.valid_credit_minutes(known_minutes) is None


def managed_credit_exhausted(known_minutes, stale: bool = False) -> bool:
    """يمنع بدء معالجة مُدارة جديدة، لا المحلية: نفاد أو رصيد غير معروف.

    Fail-closed (D-214): ``None``/قيمة شاذة/قراءة قديمة (``stale``)
    تمنع البدء صفر خصم حتى تنجح قراءة حديثة، بدل البدء ثم الموت
    في المنتصف أو تجاوز حد الباقة المعلن.
    """
    if current_tier() not in _MANAGED_CREDIT_TIERS:
        return False
    if managed_credit_unknown(known_minutes, stale):
        return True
    valid = client.valid_credit_minutes(known_minutes)
    return valid is None or valid <= 0


def managed_credit_insufficient(known_minutes, needed_minutes,
                                stale: bool = False) -> bool:
    """رصيد لا يكفي مدة المهمة — أو غير معروف — يمنع بدءها قبل التفريغ.

    Fail-closed (D-214): رصيد غير مقروء/قديم أو مدة مهمة مجهولة
    يمنعان المُدارة (المحلية متاحة) لأن حد الدقائق المعلن صارم:
    30 تعني 30. باقة بلا رصيد مُدار (الأساسية) لا تُمنع بهذا الحارس.
    """
    if current_tier() not in _MANAGED_CREDIT_TIERS:
        return False
    if managed_credit_unknown(known_minutes, stale):
        return True
    needed = client.valid_credit_minutes(needed_minutes)
    if needed is None or needed <= 0:
        return True
    valid = client.valid_credit_minutes(known_minutes)
    return valid is None or valid < needed


def entitlements() -> dict:
    """صلاحيات العقد الموقّع كاملة (انظر ``licensing.entitlements``)."""
    from licensing.entitlements import resolve

    lease = current_lease()
    extra = (getattr(lease, "extra", None) or {}) if lease else {}
    tier = current_tier()
    if not _lease_usable():
        # كود منتهٍ/ملغي/محجوب يقفل الخصائص، لا يعرض صلاحيات باقته.
        locked = {**resolve(""), "exports": [], "scorm": False,
                  "study": False,
                  "education": False, "flashcards": False, "batch": False,
                  "translation": False, "screen_guide": False,
                  "screen_guide_trial_uses": 0, "devices": 0,
                  "managed_minutes": 0, "extra_hour_price_sar": 0,
                  "priority_support": False, "watermark": False}
        return {"tier": tier, **locked,
                "managed_remaining": None, "reset_date": None}
    return {"tier": tier, **resolve(tier, extra),
            "managed_remaining": extra.get("managed_remaining"),
            "reset_date": extra.get("reset_date")}


def _resolved():
    from licensing.entitlements import resolve

    lease = current_lease()
    extra = (getattr(lease, "extra", None) or {}) if lease else {}
    return resolve(current_tier(), extra)


def _lease_usable() -> bool:
    if not licensing_enabled():
        return True
    verdict = check()
    return verdict.status in (Status.ACTIVE, Status.NEEDS_RECHECK)


def export_allowed(fmt: str) -> bool:
    from licensing.entitlements import can_export

    return _lease_usable() and can_export(_resolved(), fmt)


def feature_allowed(feature: str) -> bool:
    from licensing.entitlements import feature_allowed as _allowed

    return _lease_usable() and _allowed(_resolved(), feature)


def screen_guide_status() -> tuple[bool, bool]:
    """(مسموح الآن، هل هذه تجربة) — المجانية والتعليمية مفتوحتان."""
    if not _lease_usable():
        return False, False
    ent = _resolved()
    return bool(ent["screen_guide"]), False


def consume_screen_guide_trial() -> None:
    """يستهلك التجربة المجانية بعد نجاح تسجيل فعلي، لا عند فتح النافذة."""
    allowed, trial = screen_guide_status()
    if allowed and trial:
        with _record_lock:  # لا سباق مع كتابة التسجيل الخلفية (D-449)
            state = store().read()
            state["screen_guide_trial_used"] = int(
                state.get("screen_guide_trial_used") or 0) + 1
            store().write(state)


def upgrade_message(feature: str) -> str:
    from licensing.entitlements import upgrade_message as _message

    return _message(feature)


def watermarked() -> bool:
    return bool(entitlements()["watermark"])


def refresh_online(app_version: str = "") -> Verdict:
    """يجدّد العقد من الخادم. يُستدعى عند ``NEEDS_RECHECK`` أو بطلب المستخدم."""
    state = store().read()
    text = state.get("lease") or ""
    try:
        lease = verify(text)
    except LeaseError:
        return check(app_version)
    current, previous = machine_ids()[0], _previous_id()
    try:
        renewed = client.recheck(lease.code, current, app_version,
                                 **({"previous": previous} if previous else {}))
    except client.ActivationError as exc:
        if previous and not exc.offline:
            # خادمٌ لا يعرف الانتقال بعد (أقدم من 1.22.7): يُجدَّد بالبصمة
            # القديمة كما كان، ويُعاد الانتقال في التجديد التالي.
            logger.info(f"تعذّر نقل الترخيص إلى البصمة الجديدة: {exc}")
            try:
                return _install(client.recheck(lease.code, previous, app_version),
                                app_version)
            except client.ActivationError as retry:
                exc = retry
        logger.info(f"تعذّر تجديد الترخيص: {exc}")
        if not exc.offline:
            # رفضٌ صريح من الخادم (تصفير/إلغاء/انتهاء): لا يعود العقد
            # المحلي القديم بعد إعادة التحقق. تحت قفل التسجيل نفسه
            # (D-449): تسجيل خلفي مجدول لا يكتب الحالة القديمة فوق
            # المسح فيعود العقد الملغي.
            with _record_lock:
                state = store().read()
                state.update({"lease": "", "days": []})
                store().write(state)
            return Verdict(Status.NEEDS_ACTIVATION, str(exc))
        return check(app_version)
    return _install(renewed, app_version)


@heartbeat_action('license')
def activate(code: str, app_version: str = "") -> Verdict:
    """تفعيل بكود عبر الخادم."""
    lease_text = client.activate(code, machine_ids()[0], app_version,
                                 **_previous_kw())
    return _install(lease_text, app_version)


def current_lease():
    """العقد المثبَّت الآن (``Lease``) أو ``None``. لا شبكة ولا رمي."""
    try:
        return verify(store().read().get("lease") or "")
    except Exception:                                  # noqa: BLE001
        return None


def fetch_lease(code: str, app_version: str = "") -> str:
    """يفعّل الكود عند الخادم ويعيد العقد **دون تثبيته** — لتغيير الكود.

    الواجهة تقارنه بالحالي أولًا (‏``describe_change``)؛ إن رفض المستخدم
    بقي العقد الحالي كما هو.
    """
    lease_text = client.activate(code, machine_ids()[0], app_version,
                                 **_previous_kw())
    lease = verify(lease_text)
    if lease.device and lease.device not in machine_ids():
        raise LeaseError("هذا الترخيص صادر لجهاز آخر.")
    return lease_text


def install_lease(lease_text: str, app_version: str = "") -> Verdict:
    """يثبّت عقدًا موقَّعًا مكان الحالي — يصير هو المرجع لكل شيء فورًا."""
    return _install(lease_text, app_version)


def tier_of(lease) -> str:
    """طبقة عقدٍ بعينه (انظر ``current_tier``)."""
    extra = getattr(lease, "extra", None) or {}
    plan = getattr(lease, "plan", "") or ""
    tier = str(extra.get("tier") or "")
    if not tier and plan.startswith("تجربة"):
        tier = "trial"
    if not tier and plan.startswith("مجاني"):
        tier = "free"
    if not tier and (extra.get("managed") or plan.startswith("مُدار")):
        tier = "managed"
    return tier


@heartbeat_action('license')
def activate_offline(lease_text: str, app_version: str = "") -> Verdict:
    """تفعيل بعقدٍ موقَّع يُلصَق نصًّا — لجهازٍ بلا إنترنت."""
    return _install(lease_text, app_version)


def _install(lease_text: str, app_version: str) -> Verdict:
    lease = verify(lease_text)                      # يرفع LeaseError إن فسد
    if lease.device and lease.device not in machine_ids():
        raise LeaseError("هذا الترخيص صادر لجهاز آخر.")
    # القفل نفسه: تسجيل خلفي مجدول قبل التثبيت لا يكتب حالة قديمة
    # فوق العقد الجديد (D-449).
    with _record_lock:
        record_use(store(), time.time(), lease_text)
        if store().read().get("lease") != lease_text:
            record_use(store(), time.time(), lease_text)
        if store().read().get("lease") != lease_text:
            raise LeaseError(
                "تعذّر تثبيت كود التفعيل الجديد على هذا الجهاز.")
    verdict = evaluate(store(), device_id())
    logger.info(f"الترخيص: {verdict.status.value} — {verdict.message}")
    return verdict

