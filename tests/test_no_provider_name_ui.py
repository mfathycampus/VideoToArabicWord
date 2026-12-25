"""قاعدة محمد: لا يُذكر اسم مزوّد المعالجة في كلام «معين».

النصوص الظاهرة للعميل (خيارات الواجهة، تسميات المزوّدين، ملاحظات
الخصوصية، حوار موافقة المُدار) تقول «معالجة بالذكاء الاصطناعي» دون اسم.
أسماء مزوّدي مفتاح الجهة في قوائم الإعداد اليدوي وحدها خارج هذا الفحص.
"""
import pathlib

from ai.providers import ANTHROPIC_MODEL_CHOICES, PROVIDER_CHOICES, build_provider

BANNED = ("Claude", "Anthropic", "Sonnet", "Haiku")
ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_provider_choices_and_model_labels_have_no_provider_name():
    labels = [label for _, label in PROVIDER_CHOICES]
    labels += [label for _, label in ANTHROPIC_MODEL_CHOICES]
    for label in labels:
        assert not any(name in label for name in BANNED), label


def test_provider_labels_and_privacy_notes_have_no_provider_name():
    for name, _ in PROVIDER_CHOICES:
        info = build_provider(name).info
        for text in (info.label_ar, info.privacy_note):
            assert not any(b in text for b in BANNED), (name, text)


def test_managed_consent_dialog_has_no_provider_name():
    source = (ROOT / "ui" / "rewrite_panel.py").read_text(encoding="utf-8")
    consent = source.split("def ensure_managed_consent(self)")[1].split("\n    def ")[0]
    assert not any(name in consent for name in BANNED)
    assert "للمعالجة بالذكاء الاصطناعي" in consent
