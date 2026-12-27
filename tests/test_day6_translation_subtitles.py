"""مراجعة اليوم السادس: الترجمة وملفات SRT/VTT.

العينات هنا إجرائية ومحاضرة، وبمزوّد وهمي حتمي: تثبت العقد
والتوقيت والبوابات والخصوصية، ولا تدّعي جودة ترجمة بشرية أو قبول
VLC/YouTube حيًا.
"""
from __future__ import annotations

import pytest

from ai.providers import ProviderInfo
from ai.translator import (
    TranslationConfig,
    TranslationReport,
    _parse,
    translate_cues,
    translate_subtitles,
)
from config.schemas import AudioSegment, TranscriptionResult, WordTimestamp
from document.subtitles import build_cues, render_srt, render_vtt, write_subtitles


def _seg(i, start, end, text, words=None, speaker=None):
    return AudioSegment(id=i, start=start, end=end, text_raw=text,
                        text_clean=text, words=words or [], speaker=speaker)


def _transcript(*segments):
    return TranscriptionResult(
        language="ar", full_text_raw="", full_text_clean="",
        segments=list(segments))


class Provider:
    info = ProviderInfo("fake", "وهمي", True, "")

    def __init__(self, mode="good"):
        self.mode = mode
        self.calls = 0
        self.prompts = []

    def is_available(self):
        return True

    def complete(self, _system, user, **_kwargs):
        self.calls += 1
        self.prompts.append(user)
        lines = [line for line in user.splitlines()
                 if line.split("|", 1)[0].isdigit()]
        if self.mode == "garbage":
            return "لا أرقام هنا"
        if self.mode == "split-once" and len(lines) > 1:
            return "رد مقطوع بلا ترقيم كامل"
        return "\n".join(
            f"{line.split('|', 1)[0]}|Translated cue {line.split('|', 1)[0]}"
            for line in lines)


def test_corrupt_and_overlapping_timings_do_not_drop_speech():
    transcript = _transcript(
        _seg(1, 10, 12, "متأخر"),
        _seg(2, 0, 2, "مبكر"),
        _seg(3, 0, 2, "متزامن"),
        _seg(4, float("inf"), float("inf"), "فاسد"),
        _seg(5, -5, -1, "قبل البداية"),
    )
    cues = build_cues(transcript)
    assert [text for _s, _e, text in cues] == [
        "مبكر / متزامن", "متأخر"]
    assert all(end > start >= 0 for start, end, _t in cues)
    assert all(prev[1] <= cur[0] for prev, cur in zip(cues, cues[1:]))


def test_long_fast_text_is_split_into_readable_cues_and_lines():
    text = " ".join(["اضغط", "زر", "الحفظ", "قبل", "إغلاق", "النافذة"] * 8)
    cues = build_cues(_transcript(_seg(1, 0, 4, text)))
    assert len(cues) > 1
    assert " ".join(cue[2] for cue in cues) == text
    srt = render_srt(_transcript(_seg(1, 0, 4, text)))
    assert all(len(line) <= 42 for line in srt.splitlines()
               if line and not line[0].isdigit())


def test_long_segment_word_timings_cap_cue_duration():
    words = [WordTimestamp(word=f"كلمة{i}", start=i, end=i + 0.9)
             for i in range(20)]
    cues = build_cues(_transcript(_seg(
        1, 0, 20, " ".join(w.word for w in words), words=words)))
    assert len(cues) >= 3
    assert all(end - start <= 7.0 for start, end, _t in cues)
    assert "كلمة19" in " ".join(text for _s, _e, text in cues)


def test_few_words_in_long_segment_do_not_linger():
    cues = build_cues(_transcript(_seg(1, 0, 30, "واحد اثنان")))
    assert cues
    assert all(end - start <= 7.0 for start, end, _t in cues)


def test_special_characters_cannot_become_vtt_markup():
    transcript = _transcript(_seg(
        1, 0, 2, "<b>حفظ</b> & لا تضغط --> 00:00:01,000"))
    vtt = render_vtt(transcript)
    srt = render_srt(transcript)
    assert "&lt;b&gt;حفظ&lt;/b&gt;" in vtt and "&amp;" in vtt
    assert " --> 00:00:01,000" not in vtt.splitlines()[-2]
    assert "<b>" not in srt and "-->" not in srt.splitlines()[-1]


def test_generic_speaker_is_not_presented_as_a_person():
    transcript = _transcript(
        _seg(1, 0, 2, "مرحبًا", speaker="متحدث 1"),
        _seg(2, 2, 4, "أهلًا", speaker="طالب"),
    )
    srt = render_srt(transcript)
    assert "متحدث 1:" not in srt
    assert "طالب: أهلًا" in srt


def test_write_subtitles_dedupes_formats_and_scrubs_secrets(tmp_path):
    transcript = _transcript(_seg(
        1, 0, 2, "راسلني على test@example.com أو 05551234567"))
    written = write_subtitles(
        transcript, tmp_path / "درس.docx", ["SRT", "srt", ".vtt"])
    assert [p.name for p in written] == ["درس.srt", "درس.vtt"]
    body = written[0].read_text(encoding="utf-8")
    assert "test@example.com" not in body
    assert "05551234567" not in body
    with pytest.raises(ValueError, match="غير مدعومة"):
        write_subtitles(transcript, tmp_path / "درس.docx", ["txt"])


@pytest.mark.parametrize("raw", [
    "1|أ\n1|ب\n2|ج",       # مكرر
    "1|أ\n2|ب\n99|زائد",  # زائد
    "1| \n2|ب",            # فارغ فعليًا لا يطابق النمط
    "1|أ",                  # ناقص
])
def test_model_reply_numbering_is_strict(raw):
    assert _parse(raw, [1, 2]) is None


def test_malformed_batch_is_split_and_retried_smaller():
    cues = [(0, 2, "الأولى"), (2, 4, "الثانية"), (4, 6, "الثالثة")]
    provider = Provider("split-once")
    report = TranslationReport()
    out = translate_cues(cues, provider, TranslationConfig(), report=report)
    assert [text for _s, _e, text in out] == [
        "Translated cue 1", "Translated cue 2", "Translated cue 3"]
    assert report.translated == 3 and report.fallback == 0
    assert provider.calls > 1


def test_untranslatable_cues_are_counted_not_hidden():
    cues = [(0, 2, "الأولى"), (2, 4, "الثانية")]
    report = TranslationReport()
    out = translate_cues(
        cues, Provider("garbage"), TranslationConfig(), report=report)
    assert [text for _s, _e, text in out] == ["الأولى", "الثانية"]
    assert report.fallback == 2 and report.translated == 0


def test_unknown_language_or_format_never_calls_provider(tmp_path):
    transcript = _transcript(_seg(1, 0, 2, "مرحبًا"))
    provider = Provider()
    with pytest.raises(ValueError, match="غير مدعومة"):
        translate_subtitles(
            transcript, tmp_path / "درس.docx", provider,
            TranslationConfig(target="xx"))
    with pytest.raises(ValueError, match="غير مدعومة"):
        translate_subtitles(
            transcript, tmp_path / "درس.docx", provider,
            TranslationConfig(target="en"), formats=["txt"])
    assert provider.calls == 0


def test_anonymization_happens_before_provider_sees_text():
    provider = Provider()
    out = translate_cues(
        [(0, 3, "أنا محمد فتحي، رقمي 05551234567 وبريدي a@b.com")],
        provider, TranslationConfig(anonymize_names=True))
    prompt = "\n".join(provider.prompts)
    assert "05551234567" not in prompt
    assert "a@b.com" not in prompt
    assert "05551234567" not in out[0][2]


def test_translated_files_keep_cue_count_and_timings_en_and_ur(tmp_path):
    transcript = _transcript(
        _seg(1, 0, 3, "لا تضغط حفظ قبل مراجعة الرقم 70 ريالًا"),
        _seg(2, 3, 6, "ثم افتح PowerSchool وتحقق من النتيجة"),
        _seg(3, 6, 9, "هل النصف كسر؟", speaker="طالب"),
        _seg(4, 9, 12, "نعم، وهو جزء من كل", speaker="المعلّم"),
    )
    for target in ("en", "ur"):
        written = translate_subtitles(
            transcript, tmp_path / "درس.docx", Provider(),
            TranslationConfig(target=target))
        assert sorted(p.name for p in written) == [
            f"درس.{target}.srt", f"درس.{target}.vtt"]
        srt = (tmp_path / f"درس.{target}.srt").read_text(encoding="utf-8")
        # D-307: المقطعان الأولان جملة واحدة مقطوعة عبر حدّهما فبطاقة
        # واحدة 0-6، والمترجم يحفظ عدد بطاقات المصدر وتوقيتاتها.
        assert srt.count(" --> ") == 3
        assert "00:00:00,000 --> 00:00:06,000" in srt
        assert "00:00:09,000 --> 00:00:12,000" in srt


def test_pipeline_dedupes_languages_gates_formats_and_reports_fallback(
        tmp_path, monkeypatch):
    import ai.providers as providers
    import licensing.app_gate as app_gate
    from config.settings import AppConfig
    from core.pipeline_outputs import OutputsMixin

    provider = Provider("garbage")
    monkeypatch.setattr(
        providers, "provider_from_settings", lambda _settings: provider)
    monkeypatch.setattr(app_gate, "feature_allowed", lambda _f: True)
    monkeypatch.setattr(
        app_gate, "export_allowed", lambda fmt: fmt == "srt")

    class Host(OutputsMixin):
        def __init__(self):
            self.config = AppConfig()
            self.config.document.translate_to = ["en", "EN", "xx"]
            self.config.document.subtitle_formats = ["srt", "vtt"]
            self.last_notes = []

    host = Host()
    transcript = _transcript(_seg(1, 0, 2, "مرحبًا"))
    host._write_translations(transcript, tmp_path / "درس.docx", None)

    assert (tmp_path / "درس.en.srt").is_file()
    assert not (tmp_path / "درس.en.vtt").exists()
    notes = "\n".join(host.last_notes)
    assert "غير مدعومة" in notes
    assert "vtt" in notes
    assert "بقيت 1 بطاقة من 1 بالعربية" in notes


def test_provider_failure_does_not_explode_into_recursive_calls():
    from ai.providers import RewriteUnavailableError

    class Down(Provider):
        def complete(self, _system, _user, **_kwargs):
            self.calls += 1
            raise RewriteUnavailableError("انقطع الاتصال")

    provider = Down()
    cues = [(float(i), float(i + 1), f"بطاقة {i}") for i in range(60)]
    report = TranslationReport()
    out = translate_cues(cues, provider, TranslationConfig(), report=report)
    assert len(out) == 60
    assert provider.calls == 1
    assert report.fallback == 60


def test_unexplained_or_arabic_reply_for_english_is_rejected():
    assert _parse("1|First\ncontinued meaning", [1], "en") is None
    assert _parse("1|هذه ترجمة عربية كاملة", [1], "en") is None
    assert _parse("1|یہ اردو ترجمہ ہے", [1], "ur") == {
        1: "یہ اردو ترجمہ ہے"}


def test_labeled_username_is_scrubbed_before_provider():
    provider = Provider()
    translate_cues(
        [(0, 2, "اسم المستخدم: m.fathy2024 وكلمة المرور: Lesson@2026")],
        provider, TranslationConfig())
    prompt = "\n".join(provider.prompts)
    assert "m.fathy2024" not in prompt
    assert "Lesson@2026" not in prompt


def test_unknown_future_tier_does_not_open_everything():
    from licensing.entitlements import can_export, feature_allowed, resolve

    ent = resolve("brand-new-tier")
    assert can_export(ent, "pdf")
    assert not can_export(ent, "srt")
    assert not feature_allowed(ent, "translation")
    signed = resolve("brand-new-tier", {"entitlements": {
        "exports": ["pdf", "srt"], "translation": True}})
    assert can_export(signed, "srt")
    assert feature_allowed(signed, "translation")


def test_translation_cache_avoids_second_provider_charge(tmp_path):
    transcript = _transcript(_seg(1, 0, 2, "مرحبًا بالعالم"))
    provider = Provider()
    cache = tmp_path / "translation-en.json"
    for _ in range(2):
        translate_subtitles(
            transcript, tmp_path / "درس.docx", provider,
            TranslationConfig(target="en"), cache_path=cache)
    assert provider.calls == 1
    assert cache.is_file()


def test_word_timed_phone_does_not_reenter_subtitles(tmp_path):
    from config.schemas import WordTimestamp

    segment = _seg(
        1, 0, 20,
        "اتصل على 0100 123 4567 الآن ثم أكمل بقية الشرح الطويل هنا")
    words = segment.text_clean.split()
    segment.words = [
        WordTimestamp(word=word, start=index * 1.5,
                      end=index * 1.5 + 1.0)
        for index, word in enumerate(words)]
    written = write_subtitles(
        _transcript(segment), tmp_path / "درس.docx", ["srt"],
        anonymize=True)
    content = written[0].read_text(encoding="utf-8")
    assert "0100" not in content and "4567" not in content


def test_control_and_bidi_characters_are_stripped():
    cues = build_cues(_transcript(_seg(1, 0, 2, "هام\x00\x1b\u202e جدًا")))
    assert cues and "\x00" not in cues[0][2] and "\u202e" not in cues[0][2]


def test_rapid_turns_merge_to_readable_duration():
    cues = build_cues(_transcript(
        _seg(1, 0, 0.2, "نعم"), _seg(2, 0.2, 0.4, "تمام"),
        _seg(3, 0.4, 0.6, "أكمل"), _seg(4, 2, 4, "الخطوة التالية")))
    assert cues[0][1] - cues[0][0] >= 0.7
    assert "نعم" in cues[0][2] and "أكمل" in cues[0][2]


def test_arabic_stem_ending_in_language_code_does_not_collide(tmp_path):
    written = write_subtitles(
        _transcript(_seg(1, 0, 2, "مرحبًا")),
        tmp_path / "lesson.en.docx", ["srt"])
    assert written[0].name == "lesson.en.ar.srt"
