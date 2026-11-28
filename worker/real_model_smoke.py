#!/usr/bin/env python3
"""Run a real-weight, synthetic single-page Galaxite OCR pipeline smoke test.

The page is generated in a temporary directory. No manga source pages, OCR text,
model weights, or processed page images are uploaded or committed.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, features

from worker.paddle_ocr_batch import build_ocr_engine
from worker.temporary_ocr_pipeline import (
    ArgosTranslationProvider,
    PaddleOCRProvider,
    process_page_ephemerally,
)
from worker.temporary_ocr_providers import (
    BubblePopArabicLetteringProvider,
    LaMaONNXInpaintingProvider,
    PillowArabicLetteringProvider,
    create_bubble_session,
    create_lama_session,
)


class RecordingArabicLettering:
    """Capture safe metadata about the bubble boxes and delegate actual rendering."""

    def __init__(self, delegate: PillowArabicLetteringProvider) -> None:
        self.delegate = delegate
        self.rendered_bubbles = 0
        self.boxes: list[list[int]] = []

    def render(
        self,
        image_path: Path,
        regions: list[dict[str, Any]],
        output_path: Path,
    ) -> None:
        self.rendered_bubbles = len(regions)
        self.boxes = [list(region["lettering_box"]) for region in regions]
        self.delegate.render(image_path, regions, output_path)


def make_synthetic_speech_bubble(path: Path) -> tuple[int, int]:
    """Create a minimal comic panel with an outlined white speech balloon."""
    width, height = 1200, 800
    image = Image.new("RGB", (width, height), (232, 232, 232))
    draw = ImageDraw.Draw(image)

    # Outer manga panel and a large, high-contrast balloon.
    draw.rectangle((60, 45, 1140, 755), outline=(25, 25, 25), width=8)
    draw.polygon(
        [(710, 575), (785, 715), (855, 580)],
        fill=(255, 255, 255),
        outline=(15, 15, 15),
    )
    draw.ellipse(
        (180, 105, 1020, 665),
        fill=(255, 255, 255),
        outline=(15, 15, 15),
        width=12,
    )
    # Redraw the balloon body at the tail join so the dialogue remains on a
    # contiguous white area and the model sees a clear speech-balloon silhouette.
    draw.rectangle((730, 575, 840, 635), fill=(255, 255, 255))
    draw.line((730, 585, 785, 715, 840, 585), fill=(15, 15, 15), width=12)

    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 92
    )
    draw.text(
        (600, 365),
        "HELLO THERE",
        fill=(10, 10, 10),
        font=font,
        anchor="mm",
        stroke_width=1,
    )
    image.save(path, format="PNG")
    return width, height


def main() -> int:
    required = ("GALAXITE_LAMA_MODEL", "GALAXITE_BUBBLE_MODEL")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError("Missing model paths: " + ", ".join(missing))

    font_path = Path("/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf")
    if not font_path.is_file():
        raise RuntimeError("Noto Sans Arabic test font was not installed.")
    if not features.check("raqm"):
        raise RuntimeError("Pillow RAQM layout engine is unavailable.")

    # Load real model weights and initialize their runtime adapters.
    lama_session = create_lama_session(os.environ["GALAXITE_LAMA_MODEL"])
    bubble_session = create_bubble_session(os.environ["GALAXITE_BUBBLE_MODEL"])
    engine = build_ocr_engine()
    ocr = PaddleOCRProvider(engine)
    translator = ArgosTranslationProvider()
    inpainting = LaMaONNXInpaintingProvider(lama_session)
    recorder = RecordingArabicLettering(PillowArabicLetteringProvider(font_path))
    lettering = BubblePopArabicLetteringProvider(bubble_session, recorder)

    with tempfile.TemporaryDirectory(prefix="galaxite-real-page-smoke-") as tmp:
        page_path = Path(tmp) / "synthetic-manhwa-page.png"
        expected_size = make_synthetic_speech_bubble(page_path)
        source_bytes = page_path.read_bytes()

        # Run the exact production page pipeline with real OCR, translation,
        # inpainting, speech-bubble segmentation, and Arabic lettering providers.
        translated_bytes = process_page_ephemerally(
            source_bytes,
            ocr=ocr,
            translator=translator,
            inpainting=inpainting,
            lettering=lettering,
            target_language="ar",
        )

        if not translated_bytes.startswith(b"RIFF") or b"WEBP" not in translated_bytes[:16]:
            raise AssertionError("The pipeline did not return a WebP image.")
        with Image.open(io.BytesIO(translated_bytes)) as result:
            result_size = result.size
            result_format = result.format
            result.load()

        if result_format != "WEBP" or result_size != expected_size:
            raise AssertionError("The translated page dimensions/format changed.")
        if recorder.rendered_bubbles < 1:
            raise AssertionError("No speech bubble was matched and typeset.")

        report = {
            "synthetic_page": True,
            "source_page_format": "PNG",
            "output_format": result_format,
            "output_dimensions_preserved": result_size == expected_size,
            "arabic_translation_and_lettering": "passed",
            "real_lama_inpainting": "passed",
            "real_bubblepop_matching": "passed",
            "matched_bubbles": recorder.rendered_bubbles,
            "ocr_text_regions": len(recorder.boxes) and "detected",
            "temporary_image_cleanup": "handled by TemporaryDirectory",
            "note": (
                "This is a synthetic-page integration smoke test, not a visual "
                "quality benchmark on licensed Galaxite manga pages."
            ),
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
