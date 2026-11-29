import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from temporary_page_localizer import (
    TemporaryArabicPageLocalizer,
    TemporaryPageProcessingError,
)


class Prediction:
    json = {
        "res": {
            "rec_texts": ["Hello"],
            "rec_scores": [0.99],
            "rec_polys": [[[10, 10], [80, 10], [80, 35], [10, 35]]],
        }
    }


class FakeOCR:
    def __init__(self, prediction=True):
        self.prediction = prediction

    def predict(self, input):
        return [Prediction()] if self.prediction else []


class FakeTranslator:
    def translate(self, text, source, target):
        return "مرحبا"


class FakeInpainter:
    def remove_text(self, source_path, regions, output_path):
        with Image.open(source_path) as image:
            image.save(output_path, format="WEBP")


class FakeLetterer:
    def render(self, image_path, regions, output_path):
        self.regions = regions
        with Image.open(image_path) as image:
            image.save(output_path, format="WEBP")


def source_page():
    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), "white").save(buffer, format="PNG")
    return buffer.getvalue()


class TemporaryPageLocalizerTests(unittest.TestCase):
    def test_pipeline_returns_image_bytes_and_arabic_regions(self):
        letterer = FakeLetterer()
        localizer = TemporaryArabicPageLocalizer(
            ocr_engine=FakeOCR(),
            translator=FakeTranslator(),
            inpainting_provider=FakeInpainter(),
            bubble_lettering_provider=letterer,
        )
        result = localizer.process(source_page())
        self.assertTrue(result.startswith(b"RIFF"))
        self.assertEqual(letterer.regions[0]["translated_text"], "مرحبا")

    def test_missing_ocr_result_fails_closed(self):
        localizer = TemporaryArabicPageLocalizer(
            ocr_engine=FakeOCR(prediction=False),
            translator=FakeTranslator(),
            inpainting_provider=FakeInpainter(),
            bubble_lettering_provider=FakeLetterer(),
        )
        with self.assertRaises(TemporaryPageProcessingError):
            localizer.process(source_page())

    def test_render_failure_never_returns_original_page(self):
        class BrokenLetterer:
            def render(self, *args):
                raise RuntimeError("no bubble match")

        page = source_page()
        localizer = TemporaryArabicPageLocalizer(
            ocr_engine=FakeOCR(),
            translator=FakeTranslator(),
            inpainting_provider=FakeInpainter(),
            bubble_lettering_provider=BrokenLetterer(),
        )
        with self.assertRaises(TemporaryPageProcessingError):
            localizer.process(page)


if __name__ == "__main__":
    unittest.main()
