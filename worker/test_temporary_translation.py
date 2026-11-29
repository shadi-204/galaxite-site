import unittest

from temporary_translation import (
    LocalizationError,
    detect_source_language,
    translate_ocr_regions,
)


class FakeTranslator:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def translate(self, text, source, target):
        self.calls.append((text, source, target))
        if self.fail:
            raise RuntimeError("missing model")
        return "مرحبا"


class TemporaryTranslationTests(unittest.TestCase):
    def test_detects_korean_and_english(self):
        self.assertEqual(detect_source_language("안녕하세요"), "ko")
        self.assertEqual(detect_source_language("Hello there"), "en")

    def test_translates_and_preserves_ocr_metadata(self):
        translator = FakeTranslator()
        source = [{"text": "Hello", "confidence": 0.98, "polygon": [[1, 2], [3, 2], [3, 4]]}]
        result = translate_ocr_regions(source, translator)
        self.assertEqual(result[0]["translated_text"], "مرحبا")
        self.assertEqual(result[0]["source_language"], "en")
        self.assertEqual(result[0]["polygon"], source[0]["polygon"])
        self.assertNotIn("translated_text", source[0])

    def test_low_confidence_fails_closed(self):
        with self.assertRaises(LocalizationError):
            translate_ocr_regions([{"text": "Hello", "confidence": 0.2}], FakeTranslator())

    def test_translation_failure_fails_closed(self):
        with self.assertRaises(LocalizationError):
            translate_ocr_regions([{"text": "Hello", "confidence": 0.99}], FakeTranslator(fail=True))

    def test_empty_page_fails_closed(self):
        with self.assertRaises(LocalizationError):
            translate_ocr_regions([], FakeTranslator())


if __name__ == "__main__":
    unittest.main()
