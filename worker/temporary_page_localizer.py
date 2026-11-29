"""In-memory/temporary-file Arabic localization pipeline for one manga page.

All intermediate files live in an automatically removed TemporaryDirectory.
The returned WEBP bytes are intended for a short-lived response/cache layer;
this module never uploads or persists processed pages.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image

from paddle_ocr_batch import normalize_prediction
from temporary_translation import LocalizationError, translate_ocr_regions


class TemporaryPageProcessingError(RuntimeError):
    """The page could not be safely rendered as Arabic."""


class TemporaryArabicPageLocalizer:
    """Compose OCR → offline Arabic translation → cleanup → Arabic lettering."""

    def __init__(
        self,
        *,
        ocr_engine: Any,
        translator: Any,
        inpainting_provider: Any,
        bubble_lettering_provider: Any,
        min_confidence: float = 0.75,
    ):
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0 and 1.")
        self.ocr_engine = ocr_engine
        self.translator = translator
        self.inpainting_provider = inpainting_provider
        self.bubble_lettering_provider = bubble_lettering_provider
        self.min_confidence = min_confidence

    def process(self, image_bytes: bytes) -> bytes:
        """Return localized WEBP bytes; never return the original page on failure."""
        if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
            raise TemporaryPageProcessingError("The source page is empty.")

        try:
            with Image.open(BytesIO(image_bytes)) as opened:
                opened.load()
                source = opened.convert("RGB")
        except Exception as exc:
            raise TemporaryPageProcessingError("The source page is not a valid image.") from exc

        with TemporaryDirectory(prefix="galaxite-localize-") as temp_dir:
            root = Path(temp_dir)
            source_path = root / "source.png"
            cleaned_path = root / "cleaned.webp"
            output_path = root / "arabic.webp"
            source.save(source_path, format="PNG", optimize=True)
            width, height = source.size

            try:
                predictions = list(self.ocr_engine.predict(input=str(source_path)))
                if not predictions:
                    raise LocalizationError("OCR returned no page prediction.")
                ocr_result = normalize_prediction(
                    source_path,
                    predictions[0],
                    width,
                    height,
                    self.min_confidence,
                )
                regions = ocr_result.get("regions") or []
                if not regions:
                    raise LocalizationError("No dialogue was detected with sufficient confidence.")
                arabic_regions = translate_ocr_regions(
                    regions,
                    self.translator,
                    min_confidence=self.min_confidence,
                )
                self.inpainting_provider.remove_text(
                    source_path, arabic_regions, cleaned_path
                )
                self.bubble_lettering_provider.render(
                    cleaned_path, arabic_regions, output_path
                )
                with Image.open(output_path) as rendered:
                    rendered.load()
                    if rendered.size != (width, height):
                        raise TemporaryPageProcessingError(
                            "The localized page dimensions changed unexpectedly."
                        )
                    buffer = BytesIO()
                    rendered.convert("RGB").save(
                        buffer, format="WEBP", quality=94, method=4
                    )
                    result = buffer.getvalue()
                if not result:
                    raise TemporaryPageProcessingError("Arabic rendering returned an empty image.")
                return result
            except TemporaryPageProcessingError:
                raise
            except Exception as exc:
                # Do not expose the source bytes as a fallback: the reader must
                # never mistake untranslated foreign dialogue for Arabic output.
                raise TemporaryPageProcessingError(
                    "Arabic localization failed; this page must not be displayed as translated."
                ) from exc
