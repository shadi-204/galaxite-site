"""Ephemeral, fail-closed page processing primitives for the Galaxite reader.

This module deliberately accepts image bytes, not URLs or chapter IDs. A trusted
server adapter must authorize a published chapter and resolve its page URL before
calling it. No provider is silently substituted when a stage is unavailable.
"""
from __future__ import annotations

import io
import math
import re
import tempfile
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

MAX_INPUT_BYTES = 18 * 1024 * 1024
MAX_OUTPUT_BYTES = 24 * 1024 * 1024
MIN_CONFIDENCE = 0.75
MAX_REGIONS_PER_PAGE = 200


def detect_source_language(text: str) -> str | None:
    """Identify Korean or English script locally, without external services."""
    import re

    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return None


class PageProcessingError(RuntimeError):
    """A page could not be safely translated; callers must show an Arabic error."""


class OCRProvider(Protocol):
    def extract(self, image_path: Path) -> list[dict[str, Any]]: ...


class TranslationProvider(Protocol):
    def translate(self, text: str, *, source_language: str | None, target_language: str) -> str: ...


class InpaintingProvider(Protocol):
    def remove_text(self, image_path: Path, regions: list[dict[str, Any]], output_path: Path) -> None: ...


class LetteringProvider(Protocol):
    def render(self, image_path: Path, regions: list[dict[str, Any]], output_path: Path) -> None: ...


def _validate_image(data: bytes, *, max_bytes: int) -> tuple[int, int]:
    if not isinstance(data, bytes) or not data:
        raise PageProcessingError("Empty image payload.")
    if len(data) > max_bytes:
        raise PageProcessingError("Image exceeds the configured byte limit.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                raise PageProcessingError("Unsupported image format.")
            width, height = image.size
    except PageProcessingError:
        raise
    except Exception as exc:
        raise PageProcessingError("Invalid image payload.") from exc
    if width < 1 or height < 1 or width * height > 40_000_000:
        raise PageProcessingError("Image dimensions exceed safe limits.")
    return width, height


def _source_image_suffix(data: bytes) -> str:
    """Return a suffix matching the validated source image's actual encoding."""
    with Image.open(io.BytesIO(data)) as image:
        suffixes = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}
        try:
            return suffixes[image.format]
        except KeyError as exc:
            raise PageProcessingError("Unsupported image format.") from exc


def process_page_ephemerally(
    image_bytes: bytes,
    *,
    ocr: OCRProvider,
    translator: TranslationProvider,
    inpainting: InpaintingProvider,
    lettering: LetteringProvider,
    source_language: str | None = None,
    target_language: str = "ar",
    min_confidence: float = MIN_CONFIDENCE,
    temp_root: Path | None = None,
) -> bytes:
    """Process one page and return bytes; all intermediate files are deleted.

    The caller is responsible for authorization, safe URL resolution, rate limits,
    response headers (Cache-Control: no-store), and not persisting returned bytes.
    """
    if target_language != "ar":
        raise PageProcessingError("Only Arabic output is enabled for this reader.")
    if not 0.0 <= min_confidence <= 1.0:
        raise ValueError("min_confidence must be between 0 and 1.")
    image_width, image_height = _validate_image(image_bytes, max_bytes=MAX_INPUT_BYTES)

    with tempfile.TemporaryDirectory(prefix="galaxite-page-", dir=temp_root) as work:
        root = Path(work)
        # Keep the temporary filename consistent with the actual bytes. Some
        # native image readers infer the codec from the extension.
        source_path = root / f"source{_source_image_suffix(image_bytes)}"
        clean_path = root / "clean.webp"
        output_path = root / "translated.webp"
        source_path.write_bytes(image_bytes)

        try:
            regions = ocr.extract(source_path)
        except Exception as exc:
            raise PageProcessingError("OCR stage failed.") from exc
        # Fail closed: without a positive text-region result we cannot prove that
        # the source page contains no untranslated lettering.
        if not regions:
            raise PageProcessingError("No readable text regions; manual review required.")
        if len(regions) > MAX_REGIONS_PER_PAGE:
            raise PageProcessingError("Too many text regions on one page.")

        translated: list[dict[str, Any]] = []
        for region in regions:
            try:
                if not isinstance(region, dict):
                    raise PageProcessingError("OCR returned an invalid region.")
                confidence = float(region.get("confidence", 0))
                text = str(region.get("text", "")).strip()
                polygon = region.get("polygon")
                valid_polygon = isinstance(polygon, list) and len(polygon) >= 3
                if valid_polygon:
                    try:
                        points = [(float(point[0]), float(point[1])) for point in polygon]
                        valid_polygon = all(
                            math.isfinite(x) and math.isfinite(y)
                            and 0 <= x <= image_width and 0 <= y <= image_height
                            for x, y in points
                        )
                    except (TypeError, ValueError, IndexError):
                        valid_polygon = False
                if (not text or not math.isfinite(confidence)
                        or confidence < min_confidence or confidence > 1
                        or not valid_polygon):
                    raise PageProcessingError("OCR confidence or coordinates require review.")
                detected_language = source_language or detect_source_language(text)
                if not detected_language:
                    raise PageProcessingError("Could not identify the source language safely.")
                arabic = translator.translate(
                    text,
                    source_language=detected_language,
                    target_language="ar",
                ).strip()
                if not arabic or not re.search(r"[\\u0600-\\u06ff]", arabic):
                    raise PageProcessingError("Translation provider did not return readable Arabic text.")
                translated.append({**region, "source_text": text, "translated_text": arabic})
            except PageProcessingError:
                raise
            except Exception as exc:
                raise PageProcessingError("Translation stage failed.") from exc

        try:
            inpainting.remove_text(source_path, translated, clean_path)
            if clean_path.stat().st_size > MAX_INPUT_BYTES:
                raise PageProcessingError("Cleaned image exceeds the configured byte limit.")
            _validate_image(clean_path.read_bytes(), max_bytes=MAX_INPUT_BYTES)
            lettering.render(clean_path, translated, output_path)
            if output_path.stat().st_size > MAX_OUTPUT_BYTES:
                raise PageProcessingError("Translated image exceeds the configured byte limit.")
            result = output_path.read_bytes()
            _validate_image(result, max_bytes=MAX_OUTPUT_BYTES)
        except PageProcessingError:
            raise
        except Exception as exc:
            raise PageProcessingError("Image cleanup or Arabic lettering failed.") from exc

        return result


class PaddleOCRProvider:
    """Adapter for an already-created PaddleOCR 3.x engine."""

    def __init__(self, engine: Any):
        self.engine = engine

    def extract(self, image_path: Path) -> list[dict[str, Any]]:
        try:
            from .paddle_ocr_batch import normalize_prediction
        except ImportError:
            from paddle_ocr_batch import normalize_prediction

        predictions = list(self.engine.predict(input=str(image_path)))
        if not predictions:
            return []
        with Image.open(image_path) as image:
            width, height = image.size
        result = normalize_prediction(image_path, predictions[0], width, height)
        return result["regions"]


class ArgosTranslationProvider:
    """Optional local Argos adapter; install/configure language packages on the worker."""

    def translate(self, text: str, *, source_language: str | None, target_language: str) -> str:
        try:
            import argostranslate.translate
        except ImportError as exc:
            raise PageProcessingError("Argos Translate is not installed.") from exc
        if not source_language:
            raise PageProcessingError("Source language must be identified before translation.")
        get_translation = argostranslate.translate.get_translation_from_codes
        def lookup(from_code: str, to_code: str):
            try:
                return get_translation(from_code, to_code)
            except Exception:
                return None
        direct = lookup(source_language, target_language)
        if direct is not None:
            translated = direct.translate(text)
            if translated:
                return translated

        # A direct KO->AR model may not be installed. Use KO->EN->AR only
        # when both offline language pairs are present.
        if source_language == "ko" and target_language == "ar":
            ko_en = lookup("ko", "en")
            en_ar = lookup("en", "ar")
            if ko_en is not None and en_ar is not None:
                intermediate = ko_en.translate(text)
                translated = en_ar.translate(intermediate) if intermediate else ""
                if translated:
                    return translated
        raise PageProcessingError(
            f"No installed Argos translation route from {source_language} to {target_language}."
        )
