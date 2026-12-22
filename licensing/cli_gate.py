"""بوابات سطر الأوامر: الباقة وموافقة الخروج — كما في الواجهة.

كانت الدفعات والمراقب الليلي من سطر الأوامر بلا بوابة باقة وبلا
موافقة خروج: الخطة المجانية تعالج مجلدًا كاملًا، وإعداد سحابي محفوظ
يرسل ليلًا بلا موافقة تسمّي الوجهة (بند مفتوح من اليوم السابع).
"""
from __future__ import annotations


def reapply_policy(config) -> None:
    """سياسة الجهاز بعد أعلام CLI، لا قبلها فقط.

    الأعلام تُدمج بعد تحميل الإعداد، فعلم مزوّد سحابي أو صيغ تصدير
    أو مجلد إخراج كان يتجاوز سياسة أسقطته عند التحميل.
    """
    from config.settings import _with_policy

    _with_policy(config)


def batch_gate_error() -> str:
    """رسالة ترقية إن كانت الدفعات خارج الباقة، وإلا سلسلة فارغة."""
    from licensing import app_gate

    if app_gate.feature_allowed("batch"):
        return ""
    return app_gate.upgrade_message("batch")


def egress_consent_error(config, allowed: bool) -> str:
    """لا إرسال سحابي من سطر الأوامر بلا علم صريح في الأمر نفسه.

    العلم في الأمر المجدول هو الموافقة: من كتبه رأى الوجهات هنا.
    بلا علم: توقف قبل أي معالجة برسالة تسمّي كل وجهة ونوع بياناتها.
    """
    from utils.egress_notice import cloud_egress_labels, describe_egress

    labels = cloud_egress_labels(config)
    if not any(labels.values()) or allowed:
        return ""
    notice = describe_egress(
        config, labels["rewrite"], labels["study"],
        labels["translation"]).replace("\nهل توافق؟", "")
    return (notice + "\n\nلم يبدأ شيء. إن وافقت على هذا الإرسال "
            "أعد الأمر مضيفًا: --allow-cloud-egress")
