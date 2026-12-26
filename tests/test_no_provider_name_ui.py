"""قاعدة محمد: لا يُذكر اسم مزوّد المعالجة في كلام «معين».

النصوص الظاهرة للعميل (خيارات الواجهة، تسميات المزوّدين، ملاحظات
الخصوصية، حوار موافقة المُدار) تقول «معالجة بالذكاء الاصطناعي» دون اسم.
أسماء مزوّدي مفتاح الجهة في قوائم الإعداد اليدوي وحدها خارج هذا الفحص.
"""
import pathlib

from ai.providers import (
    ANTHROPIC_MODEL_CHOICES,
    GENERIC_API_KEY_PLACEHOLDER,
    PROVIDER_CHOICES,
    api_key_placeholder,
    build_provider,
)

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


def test_t56_settings_surfaces_hide_model_key_and_local_provider_names():
    """T-56 حيًا على v1.30.27: اسم نموذج وبادئتا مفتاح/مساحة وOllama.

    الإخفاء في النص الظاهر فقط؛ قيم الاختيار الداخلية (بيانات القوائم)
    تبقى كما هي حتى لا تنكسر وظيفة اختيار النموذج أو المفتاح.
    """
    for rel in ("ui/main_window.py", "ui/rewrite_panel.py"):
        source = (ROOT / rel).read_text(encoding="utf-8")
        for banned in ("sk-ant", "wrkspc_", "ollama pull",
                       "النموذج: {model}", "مخصّص — {model}"):
            assert banned not in source, (rel, banned)
    choices = dict(PROVIDER_CHOICES)
    assert "Ollama" not in choices["ollama"]
    assert "محلي" in choices["ollama"]
    info = build_provider("ollama").info
    assert "Ollama" not in info.label_ar
    assert "Ollama" not in info.privacy_note
    # وظيفة الاختيار محفوظة: القيم الداخلية لم تتغير، التسميات عامة فقط.
    assert [value for value, _ in ANTHROPIC_MODEL_CHOICES][0] == ""
    assert all("Ollama" not in label for _, label in PROVIDER_CHOICES)


def test_api_key_placeholder_resets_after_switching_from_org_path():
    """مراجعة 02:13: بادئة مفتاح الجهة كانت تبقى بعد التبديل لمسار آخر.

    النص يُحسب من المزوّد الحالي وحده، فتسلسل التبديل لا يسرّب نص
    المسار السابق إلى حقل مفتاح الوصول.
    """
    assert "sk-…" in api_key_placeholder("openai_compatible", "sk-…")
    for name in ("anthropic", "maeen_managed", "ollama", ""):
        text = api_key_placeholder(name, "sk-…")
        assert text == GENERIC_API_KEY_PLACEHOLDER, name
        assert "sk-" not in text and "AIza" not in text
    assert "الجهة السحابي" in api_key_placeholder("azure_openai")
    assert api_key_placeholder("anthropic") == GENERIC_API_KEY_PLACEHOLDER
    assert not any(b in GENERIC_API_KEY_PLACEHOLDER for b in BANNED)


def test_sync_compat_box_sets_placeholder_unconditionally():
    """التوصيل: كل مزامنة تضبط placeholder من المزوّد الحالي بلا شرط،
    ومثال عنوان المورد السحابي عام بلا اسم مزوّد في النطاق."""
    source = (ROOT / "ui" / "rewrite_panel.py").read_text(encoding="utf-8")
    sync = source.split("def _sync_compat_box(self)")[1].split("\n    def ")[0]
    assert "api_key_placeholder(name)" in sync            # مسار الجهة السحابي
    assert "api_key_placeholder(name, key_hint)" in sync  # وبقية المسارات
    assert 'if name == "openai_compatible":\n            self.api_key_input' not in sync
    assert "openai.azure.com" not in source
    main = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "GENERIC_API_KEY_PLACEHOLDER" in main
