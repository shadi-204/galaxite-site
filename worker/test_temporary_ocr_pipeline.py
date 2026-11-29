import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import io
import sys
from types import ModuleType

from temporary_ocr_pipeline import (
    ArgosTranslationProvider, PaddleOCRProvider, PageProcessingError,
    detect_source_language, process_page_ephemerally,
)


def image_bytes(color="white", fmt="WEBP"):
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buffer, format=fmt)
    return buffer.getvalue()


class FakeOCR:
    def extract(self, image_path):
        return [{
            "text": "Hello",
            "confidence": 0.98,
            "polygon": [[1, 1], [20, 1], [20, 10], [1, 10]],
        }]


class FakeTranslator:
    def translate(self, text, *, source_language, target_language):
        assert target_language == "ar"
        return "مرحبا"


class FakeInpainting:
    def remove_text(self, image_path, regions, output_path):
        output_path.write_bytes(image_bytes("gray"))


class FakeLettering:
    def render(self, image_path, regions, output_path):
        assert regions[0]["translated_text"] == "مرحبا"
        output_path.write_bytes(image_bytes("black"))


class TemporaryPipelineTests(unittest.TestCase):
    def providers(self):
        return dict(ocr=FakeOCR(), translator=FakeTranslator(),
                    inpainting=FakeInpainting(), lettering=FakeLettering())

    def test_success_returns_image_and_removes_temp_directory(self):
        with tempfile.TemporaryDirectory() as root:
            result = process_page_ephemerally(
                image_bytes(), temp_root=Path(root), **self.providers()
            )
            self.assertTrue(result.startswith(b"RIFF"))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_temporary_source_filename_matches_png_encoding(self):
        class RecordingOCR:
            suffix = None
            def extract(self, image_path):
                self.suffix = image_path.suffix
                return [{
                    "text": "Hello", "confidence": 0.98,
                    "polygon": [[1, 1], [20, 1], [20, 10], [1, 10]],
                }]

        with tempfile.TemporaryDirectory() as root:
            ocr = RecordingOCR()
            providers = self.providers()
            providers["ocr"] = ocr
            result = process_page_ephemerally(
                image_bytes(fmt="PNG"), temp_root=Path(root), **providers
            )
            self.assertTrue(result.startswith(b"RIFF"))
            self.assertEqual(ocr.suffix, ".png")
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_low_confidence_fails_closed_and_cleans_temp_files(self):
        class LowOCR:
            def extract(self, image_path):
                return [{"text": "??", "confidence": 0.2,
                         "polygon": [[1, 1], [20, 1], [20, 10]]}]
        with tempfile.TemporaryDirectory() as root:
            providers = self.providers()
            providers["ocr"] = LowOCR()
            with self.assertRaises(PageProcessingError):
                process_page_ephemerally(
                    image_bytes(), temp_root=Path(root), **providers
                )
            self.assertEqual(list(Path(root).iterdir()), [])


    def test_non_arabic_translation_fails_closed(self):
        class EnglishTranslator:
            def translate(self, text, *, source_language, target_language):
                return "Hello again"

        providers = self.providers()
        providers["translator"] = EnglishTranslator()
        with self.assertRaises(PageProcessingError):
            process_page_ephemerally(image_bytes(), **providers)

    def test_missing_inpainting_output_fails_closed_and_cleans(self):
        class MissingInpainting:
            def remove_text(self, image_path, regions, output_path):
                pass
        with tempfile.TemporaryDirectory() as root:
            providers = self.providers()
            providers["inpainting"] = MissingInpainting()
            with self.assertRaises(PageProcessingError):
                process_page_ephemerally(
                    image_bytes(), temp_root=Path(root), **providers
                )
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_no_detected_regions_fails_closed_and_cleans_temp_files(self):
        class EmptyOCR:
            def extract(self, image_path):
                return []
        with tempfile.TemporaryDirectory() as root:
            providers = self.providers()
            providers["ocr"] = EmptyOCR()
            with self.assertRaises(PageProcessingError):
                process_page_ephemerally(
                    image_bytes(), temp_root=Path(root), **providers
                )
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_source_script_detection_for_korean_and_english(self):
        self.assertEqual(detect_source_language("안녕하세요"), "ko")
        self.assertEqual(detect_source_language("Hello there"), "en")
        self.assertIsNone(detect_source_language("!!!"))

    def test_argos_uses_korean_to_english_to_arabic_when_direct_pair_missing(self):
        argos = ModuleType("argostranslate")
        argos.__path__ = []
        translate_module = ModuleType("argostranslate.translate")
        class FakePair:
            def __init__(self, suffix):
                self.suffix = suffix
            def translate(self, text):
                return text + self.suffix
        pairs = {("ko", "en"): FakePair("-EN"), ("en", "ar"): FakePair("-AR")}
        def get_pair(source, target):
            if (source, target) not in pairs:
                raise LookupError("pair not installed")
            return pairs[(source, target)]
        translate_module.get_translation_from_codes = get_pair
        argos.translate = translate_module
        with patch.dict(sys.modules, {
            "argostranslate": argos,
            "argostranslate.translate": translate_module,
        }):
            result = ArgosTranslationProvider().translate(
                "안녕", source_language="ko", target_language="ar"
            )
        self.assertEqual(result, "안녕-EN-AR")

    def test_argos_uses_direct_english_to_arabic_pair(self):
        argos = ModuleType("argostranslate")
        argos.__path__ = []
        translate_module = ModuleType("argostranslate.translate")
        class FakePair:
            def translate(self, text):
                return "عربي"
        def get_pair(source, target):
            if (source, target) == ("en", "ar"):
                return FakePair()
            raise LookupError("pair not installed")
        translate_module.get_translation_from_codes = get_pair
        argos.translate = translate_module
        with patch.dict(sys.modules, {
            "argostranslate": argos,
            "argostranslate.translate": translate_module,
        }):
            result = ArgosTranslationProvider().translate(
                "Hello", source_language="en", target_language="ar"
            )
        self.assertEqual(result, "عربي")

    def test_out_of_bounds_ocr_polygon_fails_closed(self):
        class BadGeometryOCR:
            def extract(self, image_path):
                return [{"text": "Hello", "confidence": 0.99,
                         "polygon": [[-1, 1], [20, 1], [20, 10]]}]
        providers = self.providers()
        providers["ocr"] = BadGeometryOCR()
        with self.assertRaises(PageProcessingError):
            process_page_ephemerally(image_bytes(), **providers)

    def test_non_finite_ocr_confidence_fails_closed(self):
        class BadConfidenceOCR:
            def extract(self, image_path):
                return [{"text": "Hello", "confidence": float("nan"),
                         "polygon": [[1, 1], [20, 1], [20, 10]]}]
        providers = self.providers()
        providers["ocr"] = BadConfidenceOCR()
        with self.assertRaises(PageProcessingError):
            process_page_ephemerally(image_bytes(), **providers)

    def test_invalid_image_is_rejected(self):
        with self.assertRaises(PageProcessingError):
            process_page_ephemerally(b"not an image", **self.providers())

    def test_paddle_adapter_normalizes_realistic_paddle_3_result_shape(self):
        class FakePrediction:
            json = {
                "res": {
                    "rec_texts": ["Hello"],
                    "rec_scores": [0.96],
                    "rec_polys": [[[1, 1], [20, 1], [20, 10], [1, 10]]],
                }
            }

        class FakeEngine:
            def predict(self, *, input):
                self.input = input
                return [FakePrediction()]

        with tempfile.TemporaryDirectory() as root:
            image_path = Path(root) / "page.webp"
            image_path.write_bytes(image_bytes())
            engine = FakeEngine()
            regions = PaddleOCRProvider(engine).extract(image_path)

        self.assertEqual(engine.input, str(image_path))
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0]["text"], "Hello")
        self.assertEqual(regions[0]["confidence"], 0.96)
        self.assertEqual(regions[0]["polygon"], [
            [1, 1], [20, 1], [20, 10], [1, 10]
        ])

    def test_paddle_adapter_returns_empty_list_when_engine_has_no_predictions(self):
        class EmptyEngine:
            def predict(self, *, input):
                return []

        with tempfile.TemporaryDirectory() as root:
            image_path = Path(root) / "page.webp"
            image_path.write_bytes(image_bytes())
            self.assertEqual(PaddleOCRProvider(EmptyEngine()).extract(image_path), [])


if __name__ == "__main__":
    unittest.main()
