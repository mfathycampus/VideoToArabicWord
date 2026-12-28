"""P-06: البيتا المجانية بلا بيع — صفر أرقام فلوس أو CTA شراء للعميل."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIRS = ("ui", "licensing", "document", "ai", "screenguide")
FORBIDDEN = (
    "ريال",
    "ر.س",
    "دولار",
    "رقِّ باقتك",
    "رقِّ الباقة",
    "فعّل باقة مدفوعة",
    "باقة مدفوعة",
    "اشحن",
    "شحن الرصيد",
    "طلب الشحن",
    "بطلب واتساب",
    "اشترك الآن",
    "ساعة إضافية (60 دقيقة) بـ",
)
# أسطح الخادم المكشوفة بلا اعتماد: هيكل دخول الإدارة والخصوصية والشروط.
# صفحة الإدارة الكاملة لا تُسلَّم إلا من /admin/page بعد اعتماد Bearer،
# ويُثبت ذلك اختبار الخادم سلوكيًا؛ هنا لا نعاملها سطح عميل.
EXPOSED_SECTIONS = (
    ("const ADMIN_SHELL", "const PAGE_STYLE", "server/worker.js ADMIN_SHELL"),
    ("const PRIVACY_PAGE", "const TERMS_PAGE", "server/worker.js PRIVACY_PAGE"),
    ("const TERMS_PAGE", "// 1.22.4:", "server/worker.js TERMS_PAGE"),
)
EXPOSED_NEEDLES = (
    "الأساسية 70",
    "الذكاء الاصطناعي 99",
    "التعليمية والفرق 199",
    "ريال",
    "ر.س",
    "دولار",
    "سعر",
    "شحن",
    "تسعير",
    "تكلفة",
    "إنفاق",
    "نقدًا",
    "بيعه",
    "قبل البيع",
    " $",
    "($",
    "cost_sar",
    "balance_usd",
    "usd_sar",
)


def _hits() -> list[str]:
    hits: list[str] = []
    for dirname in PY_DIRS:
        for path in sorted((ROOT / dirname).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for needle in FORBIDDEN:
                        if needle in node.value:
                            hits.append(
                                f"{path.relative_to(ROOT)}: {needle} :: "
                                f"{node.value[:120]}"
                            )
    text = (ROOT / "server" / "worker.js").read_text(encoding="utf-8")
    # إصابات الخادم تُفشل مباشرة، لا تُعاد ترشيحها ضد قائمة أخرى.
    for needle in ("رقِّ باقتك", "اشحن رصيدك", "extra_hour_price_sar: 9"):
        if needle in text:
            hits.append(f"server/worker.js: {needle}")
    for start, end, label in EXPOSED_SECTIONS:
        section = text.split(start, 1)[1].split(end, 1)[0]
        for needle in EXPOSED_NEEDLES:
            if needle in section:
                hits.append(f"{label}: {needle}")
    # بوابة تسليم صفحة الإدارة: الهيكل وحده بلا رمز، والصفحة بعد اعتماد.
    if "return new Response(ADMIN_SHELL" not in text:
        hits.append("server/worker.js: /admin لا يرجع هيكل الدخول")
    if 'path === "/admin/page"' not in text:
        hits.append("server/worker.js: لا مسار معتمد لصفحة الإدارة")
    return hits


def test_no_money_or_purchase_cta_in_customer_text() -> None:
    assert _hits() == []


def test_plan_details_hide_extra_hour_price() -> None:
    source = (ROOT / "licensing" / "app_gate.py").read_text(encoding="utf-8")
    details = source.split("def license_details_text", 1)[1].split(
        "\ndef managed_allowed", 1)[0]
    assert "extra_hour_price_sar" not in details
    assert "ريال" not in details and "واتساب" not in details
