"""قرار الخصوصية 2026-12-25: النص فقط يخرج، والصور تُقرأ محليًا.

الصوت والفيديو والصور لا تخرج من الجهاز أبدًا؛ للمعالجة بالذكاء
الاصطناعي يذهب نص التفريغ ونص الشاشة المقروء محليًا بـOCR فقط.
هذه الاختبارات تحرس القرار عند كل حدود: المزوّدون، المؤلّف المرئي،
الـpipeline (بما فيه تسجيل بلا صوت)، وتصنيف المحلي/السحابي.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from config.schemas import REDACTION_ALGORITHM_VERSION

from ai.providers import (
    AnthropicProvider,
    AzureOpenAIProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderInfo,
    RewriteUnavailableError,
    complete_with_retry,
    image_part,
    settings_is_local,
    text_part,
)
from ai.visual_author import VisualAuthor
from tests.test_visual_author import FakeVision, _frames, _transcript

IMAGE_PROMPT = [text_part("نص"), image_part("QUJD")]


def test_every_cloud_provider_rejects_images():
    cloud = [
        AnthropicProvider(api_key="sk-test"),
        OpenAICompatibleProvider(model="m", base_url="https://api.example.com/v1",
                                 api_key="k"),
        AzureOpenAIProvider(endpoint="https://res.example.com",
                            deployment="d", api_key="k"),
        AzureOpenAIProvider(endpoint="http://127.0.0.1:9999",
                            deployment="d", api_key="k"),  # Azure سحابي دائمًا
        OllamaProvider(model="qwen2.5vl:7b",
                       host="https://gpu.example.com:11434"),
    ]
    for provider in cloud:
        assert provider.info.is_local is False, provider.info
        with pytest.raises(RewriteUnavailableError, match="الصور لا تُرسل"):
            provider.complete("s", IMAGE_PROMPT)


def test_complete_with_retry_rejects_cloud_images_without_calling():
    fake = FakeVision(["{}"])
    fake.info = ProviderInfo(name="anthropic", label_ar="x",
                             is_local=False, privacy_note="")
    with pytest.raises(RewriteUnavailableError, match="الصور لا تُرسل"):
        complete_with_retry(fake, "s", IMAGE_PROMPT)
    assert fake.calls == []          # لم يُستدعَ المزوّد أصلًا


def test_local_vision_still_works(tmp_path):
    frames = _frames(tmp_path, 1)
    fake = FakeVision([{"sections": [{"title": "قسم", "blocks": [
        {"type": "figure", "id": 1, "caption": "لقطة"}]}]}])
    assert VisualAuthor.usable(fake, frames)
    plan = VisualAuthor(fake).build_plan(
        _transcript([(1.0, "نص")]), frames, tmp_path, "ملف")
    assert plan.generated_by.endswith("+vision")
    kinds = [p["type"] for p in fake.calls[0][1]]
    assert "image" in kinds          # محليًا الصورة مسموحة


def test_visual_author_refuses_cloud_provider(tmp_path):
    frames = _frames(tmp_path, 1)
    fake = FakeVision(["{}"])
    fake.info = ProviderInfo(name="anthropic", label_ar="x",
                             is_local=False, privacy_note="")
    assert not VisualAuthor.usable(fake, frames)
    with pytest.raises(RewriteUnavailableError, match="محلي فقط"):
        VisualAuthor(fake).build_plan(
            _transcript([(1.0, "نص")]), frames, tmp_path, "ملف")
    assert fake.calls == []


@pytest.mark.parametrize("provider,base_url,local", [
    ("ollama", "", True),
    ("ollama", "http://127.0.0.1:11434", True),
    ("ollama", "https://gpu.example.com:11434", False),
    ("openai_compatible", "http://localhost:1234/v1", True),
    ("openai_compatible", "https://api.openai.com/v1", False),
    ("openai_compatible", "", False),
    ("anthropic", "http://127.0.0.1:9999", False),
    ("maeen_managed", "", False),
    ("azure_openai", "http://127.0.0.1:9999", False),
])
def test_settings_is_local_matrix(provider, base_url, local):
    settings = SimpleNamespace(provider=provider, base_url=base_url)
    assert settings_is_local(settings) is local


def _host(monkeypatch, fake):
    from ai import providers
    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin

    monkeypatch.setattr(providers, "provider_from_settings", lambda s: fake)

    class Host(OutputsMixin):
        def __init__(self):
            from document.planner import TimelinePlanner

            self.config = AppConfig()
            self.config.rewrite.enabled = True
            self.config.rewrite.send_images = True   # إعداد محفوظ قديم
            # مراجعة بشرية مؤكدة كما في الواجهة التفاعلية؛ بلا
            # مراجعة يمنع default-deny المخرج (test_d404).
            self.masking_review_callback = lambda *a, **k: True
            self.planner = TimelinePlanner(
                section_minutes=self.config.document.section_minutes,
                paragraph_max_chars=self.config.document.paragraph_max_chars,
                adaptive_sections=self.config.document.adaptive_sections,
                screen_text_titles=self.config.document.screen_text_titles)

    class Meta:
        has_video = True
        duration_seconds = 60.0

    return Host(), Meta()


def test_silent_recording_cloud_plan_from_ocr_text_only(tmp_path, monkeypatch):
    """بلا صوت + مزوّد مُدار: Q9 صفر خصم — لا يُستدعى المزوّد أصلًا،
    والخطة محلية من اللقطات ونص الشاشة، وبلا أي صورة تخرج."""
    # بوابة التمويه تعيد قراءة اللقطة النهائية بـOCR قبل التخطيط:
    # تُحقن قراءة نظيفة بدل Tesseract حقيقي غائب في CI على Windows.
    import video.ocr as ocr_module
    monkeypatch.setattr(ocr_module, "extract_text_and_words",
                        lambda _path, timeout_seconds=20.0: ("", []))
    frames = _frames(tmp_path, 2)
    for frame, text in zip(frames, ["Admin | Lesson Feedback",
                                    "اختر المدرسة ثم احفظ"]):
        frame.ocr_text = text
        frame.redacted = True
        frame.privacy_scanned = True
        frame.redaction_algorithm = REDACTION_ALGORITHM_VERSION
    reply = {"title": "قسم", "summary": "",
             "paragraphs": ["فقرة من نص الشاشة."],
             "steps": ["اضغط Admin."]}
    fake = FakeVision([reply] * 5)
    fake.info = ProviderInfo(name="maeen_managed", label_ar="مُدار",
                             is_local=False, privacy_note="")
    host, meta = _host(monkeypatch, fake)
    plan = host._build_plan(
        _transcript([]), frames, tmp_path / "ملف.mp4", meta,
        lambda *a: None, images_dir=tmp_path)
    assert not plan.generated_by.endswith("+vision")
    assert fake.calls == [], "صامت + مُدار = صفر استدعاء وصفر خصم (Q9)"
    plan_text = "\n".join(
        [plan.abstract or ""]
        + [section.title for section in plan.sections]
        + [block.text + " " + (block.caption or "")
           for section in plan.sections for block in section.blocks])
    assert "اختر المدرسة" in plan_text        # نص الشاشة في الخطة محليًا
    assert "base64" not in plan_text and "QUJD" not in plan_text


def test_screen_text_needed_when_rewrite_enabled():
    from core.pipeline_media import MediaStagesMixin

    class Host(MediaStagesMixin):
        pass

    host = Host.__new__(Host)
    host.config = SimpleNamespace(
        rewrite=SimpleNamespace(enabled=True),
        study=SimpleNamespace(enabled=False),
        document=SimpleNamespace(withhold_sensitive_screens=False,
                                 anonymize_names=False))
    # حتى مع تعطيل الحجب والإخفاء: OCR يُقرأ محليًا لأن النص وحده يخرج.
    assert host._screen_text_needed() is True
    assert host._privacy_scan_required() is False
    host.config.rewrite.enabled = False
    assert host._screen_text_needed() is False
    host.config.study.enabled = True
    assert host._screen_text_needed() is True
