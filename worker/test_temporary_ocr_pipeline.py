import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import io

from temporary_ocr_pipeline import (
    PageProcessingError, detect_source_language, process_page_ephemerally,
)


def image_bytes(color="white"):
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buffer, format="WEBP")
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

    def test_invalid_image_is_rejected(self):
        with self.assertRaises(PageProcessingError):
            process_page_ephemerally(b"not an image", **self.providers())


if __name__ == "__main__":
    unittest.main()
