"""عيوب tester 2026-12-25: اسم مزوّد في الموافقة، ترجمة بلا UI،
صف عناوين CSV البطاقات يدخل Anki كبطاقة زائدة."""
import csv
import io

from config.settings import AppConfig
from utils.egress_notice import (cloud_egress_labels, describe_egress,
                                 egress_fingerprint)

BANNED = ("anthropic", "claude", "openai", "ollama", "azure", "gemini",
          "cohere", "sonnet", "haiku")


def test_consent_dialog_names_no_provider_for_any_cloud_path():
    for provider in ("anthropic", "openai_compatible", "azure_openai"):
        config = AppConfig()
        config.rewrite.enabled = True
        config.rewrite.provider = provider
        config.study.enabled = True
        config.study.provider = provider
        config.document.translate_to = ["en"]
        labels = cloud_egress_labels(config)
        text = describe_egress(config, labels["rewrite"], labels["study"],
                               labels["translation"])
        assert not any(name in text.lower() for name in BANNED), text
        assert "خدمة معالجة بالذكاء الاصطناعي بمفتاحك" in text


def test_remote_local_model_server_named_by_host_not_brand():
    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "ollama"
    config.rewrite.base_url = "https://gpu.example.com:11434"
    label = cloud_egress_labels(config)["rewrite"]
    assert "gpu.example.com" in label and "ollama" not in label.lower()


def test_fingerprint_still_distinguishes_generic_destinations():
    config = AppConfig()
    config.rewrite.enabled = True
    config.rewrite.provider = "anthropic"
    base = egress_fingerprint(config, cloud_egress_labels(config))
    config.rewrite.provider = "openai_compatible"
    assert egress_fingerprint(config, cloud_egress_labels(config)) != base


def test_flashcards_csv_has_anki_directives_and_no_header_card(tmp_path):
    from config.settings import DocumentConfig
    from document.exporters import ExportContext
    from document.exporters.study_export import export_flashcards
    from tests.test_study_pack import _built_pack, _plan
    from tests.test_exporters import _metadata

    ctx = ExportContext(
        plan=_plan(), metadata=_metadata(tmp_path), images_dir=tmp_path,
        base_path=tmp_path / "درس.docx", document_config=DocumentConfig(),
        options={"study_pack": _built_pack()})
    path = export_flashcards(ctx)
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM لExcel
    text = raw.decode("utf-8-sig")
    lines = text.splitlines()
    # D-308/D-313: مجموعة ووسم باسم الدرس ووقت مصدر داخل الظهر —
    # عمود SourceTime وحده كان يسقط عند استيراد Basic.
    assert lines[:7] == ["#separator:comma", "#html:false",
                         "#notetype:Basic", "#deck:معين::الشبكات",
                         "#columns:Front,Back,Tags,Deck",
                         "#tags column:3", "#deck column:4"]
    assert "الوجه,الظهر,التوقيت" not in text
    rows = list(csv.reader(io.StringIO("\n".join(lines[7:]))))
    assert rows and all(len(row) == 4 for row in rows)
    assert all(row[3] == "معين::الشبكات" for row in rows)
    assert all("وقت المصدر في التسجيل:" in row[1] for row in rows)
    assert all(row[0] and row[1] for row in rows)


def test_translation_ui_choices_match_translator_languages():
    """قائمة الواجهة لا تعد بلغة لا يعرفها المحرك ولا تخفي لغة يعرفها."""
    import pathlib
    import re

    from ai.translator import LANGUAGES

    source = (pathlib.Path(__file__).parent.parent
              / "ui" / "main_window.py").read_text(encoding="utf-8")
    block = source.split("TRANSLATION_CHOICES = (")[1].split("\n    )")[0]
    codes = [c for c in re.findall(r'\("([a-z]{0,2})",', block) if c]
    assert codes == list(LANGUAGES)
    assert "_build_translation_row" in source
    assert "self.config.document.translate_to = [code] if code else []" in source
