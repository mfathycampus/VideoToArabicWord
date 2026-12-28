"""P-06: البيتا المجانية بلا بيع — صفر أرقام فلوس أو CTA شراء للعميل."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIRS = ("ui", "licensing", "document", "ai", "screenguide")
FORBIDDEN = (
    "ريال",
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


def _customer_strings() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for dirname in PY_DIRS:
        for path in sorted((ROOT / dirname).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    found.append((str(path.relative_to(ROOT)), node.value))
    worker = ROOT / "server" / "worker.js"
    text = worker.read_text(encoding="utf-8")
    for needle in ("رقِّ باقتك", "اشحن رصيدك", "extra_hour_price_sar: 9"):
        if needle in text:
            found.append(("server/worker.js", needle))
    # صفحة الإدارة تُسلَّم بلا اعتماد، فهي سطح مكشوف لا داخلي محمي.
    admin = text.split("const ADMIN_PAGE", 1)[1].split("const PAGE_STYLE", 1)[0]
    for needle in ("الأساسية 70", "الذكاء الاصطناعي 99",
                   "التعليمية والفرق 199", "ريال", "ر.س", "سعر",
                   "شحن", "تسعير", "تكلفة", "إنفاق", " $", "($"):
        if needle in admin:
            found.append(("server/worker.js ADMIN_PAGE", needle))
    return found


def test_no_money_or_purchase_cta_in_customer_text() -> None:
    hits = [
        f"{path}: {needle} :: {value[:120]}"
        for path, value in _customer_strings()
        for needle in FORBIDDEN
        if needle in value
    ]
    assert hits == []


def test_plan_details_hide_extra_hour_price() -> None:
    source = (ROOT / "licensing" / "app_gate.py").read_text(encoding="utf-8")
    assert "extra_hour_price_sar" not in source
