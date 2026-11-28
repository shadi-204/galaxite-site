import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, features

from temporary_ocr_providers import (
    LaMaONNXInpaintingProvider,
    PillowArabicLetteringProvider,
    ProviderConfigurationError,
)


def sample_region():
    return {
        "polygon": [[18, 18], [46, 18], [46, 30], [18, 30]],
        "translated_text": "مرحبا بالعالم",
        "lettering_box": [0, 0, 64, 64],
    }


class FakeInput:
    def __init__(self, name):
        self.name = name


class FakeLaMaSession:
    def __init__(self):
        self.last_feed = None

    def get_inputs(self):
        return [FakeInput("image"), FakeInput("mask")]

    def run(self, output_names, feed):
        self.last_feed = feed
        return [np.full((1, 3, 512, 512), 128.0, dtype=np.float32)]


class TemporaryOCRProviderTests(unittest.TestCase):
    def test_lama_composites_only_masked_pixels(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.webp"
            output = root / "clean.webp"
            Image.new("RGB", (64, 64), "white").save(source, "WEBP")
            session = FakeLaMaSession()
            provider = LaMaONNXInpaintingProvider(
                session, margin=32, dilation=1
            )
            provider.remove_text(source, [sample_region()], output)

            with Image.open(output) as result:
                result = result.convert("RGB")
                self.assertEqual(result.getpixel((2, 2)), (255, 255, 255))
                self.assertTrue(120 <= result.getpixel((30, 24))[0] <= 136)
            self.assertEqual(
                tuple(session.last_feed["image"].shape), (1, 3, 512, 512)
            )
            self.assertEqual(
                tuple(session.last_feed["mask"].shape), (1, 1, 512, 512)
            )
            mask = session.last_feed["mask"][0, 0]
            masked_positions = np.argwhere(mask > 0.5)
            self.assertGreater(len(masked_positions), 0)
            y, x = masked_positions[len(masked_positions) // 2]
            self.assertEqual(float(mask[y, x]), 1.0)
            self.assertEqual(float(session.last_feed["image"][0, 0, y, x]), 0.0)

    def test_lama_rejects_out_of_bounds_polygon(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.webp"
            output = root / "clean.webp"
            Image.new("RGB", (64, 64), "white").save(source, "WEBP")
            bad = {"polygon": [[-1, 1], [20, 1], [20, 10]]}
            with self.assertRaises(ValueError):
                LaMaONNXInpaintingProvider(
                    FakeLaMaSession()
                ).remove_text(source, [bad], output)

    def test_lama_rejects_wrong_model_inputs(self):
        class WrongSession:
            def get_inputs(self):
                return [FakeInput("image")]
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.webp"
            output = root / "clean.webp"
            Image.new("RGB", (64, 64), "white").save(source, "WEBP")
            with self.assertRaises(ProviderConfigurationError):
                LaMaONNXInpaintingProvider(WrongSession()).remove_text(
                    source, [sample_region()], output
                )

    @unittest.skipUnless(
        features.check("raqm") and list(Path("/usr/share/fonts").rglob("*Arabic*.ttf")),
        "RAQM or an Arabic test font is unavailable",
    )
    def test_arabic_lettering_renders_with_raqm(self):
        font = next(Path("/usr/share/fonts").rglob("*Arabic*.ttf"))
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "clean.webp"
            output = root / "lettered.webp"
            Image.new("RGB", (64, 64), "white").save(source, "WEBP")
            provider = PillowArabicLetteringProvider(
                font, min_font_size=8, max_font_size=16
            )
            provider.render(source, [sample_region()], output)
            with Image.open(output) as rendered:
                self.assertEqual(rendered.size, (64, 64))
                self.assertNotEqual(
                    list(rendered.convert("RGB").getdata()),
                    list(Image.new("RGB", (64, 64), "white").getdata()),
                )



    def test_lama_rejects_wrong_output_spatial_shape(self):
        class WrongOutputSession(FakeLaMaSession):
            def run(self, output_names, feed):
                self.last_feed = feed
                return [np.zeros((1, 3, 256, 256), dtype=np.float32)]

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.webp"
            output = root / "clean.webp"
            Image.new("RGB", (64, 64), "white").save(source, "WEBP")
            with self.assertRaises(ProviderConfigurationError):
                LaMaONNXInpaintingProvider(WrongOutputSession()).remove_text(
                    source, [sample_region()], output
                )

    def test_lama_rejects_text_region_larger_than_crop_limit(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.webp"
            output = root / "clean.webp"
            Image.new("RGB", (1400, 100), "white").save(source, "WEBP")
            oversized = {
                "polygon": [[10, 10], [1300, 10], [1300, 40], [10, 40]]
            }
            with self.assertRaises(ValueError):
                LaMaONNXInpaintingProvider(FakeLaMaSession()).remove_text(
                    source, [oversized], output
                )

    def test_explicit_lettering_box_rejects_non_finite_coordinates(self):
        with self.assertRaises(ValueError):
            PillowArabicLetteringProvider._layout_box(
                {"lettering_box": [0, 0, float("nan"), 64]},
                (64, 64),
            )

    def test_explicit_lettering_box_rejects_out_of_bounds_coordinates(self):
        with self.assertRaises(ValueError):
            PillowArabicLetteringProvider._layout_box(
                {"lettering_box": [0, 0, 80, 64]},
                (64, 64),
            )

if __name__ == "__main__":
    unittest.main()
