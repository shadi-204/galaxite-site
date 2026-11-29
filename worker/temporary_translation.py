"""Fail-closed offline translation for temporary manga OCR results.

No network calls or model downloads occur here. Argos language packs must be
installed separately on the private worker. Original OCR text is never used as
a successful reader result when translation is unavailable.
"""
from __future__ import annotations

import re
from typing import Any, Callable


class TranslationConfigurationError(RuntimeError):
    """A required offline language pair is not installed."""


class LocalizationError(RuntimeError):
    """A page cannot be safely presented as fully localized Arabic."""


def detect_source_language(text: str) -> str:
    """Return 'ko' for Hangul-containing text; otherwise use English ('en')."""
    value = str(text or "")
    if re.search(r"[\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f]", value):
        return "ko"
    return "en"


class ArgosOfflineTranslator:
    """Translate with preinstalled Argos packs only (Korean→English→Arabic)."""

    def __init__(self):
        try:
            from argostranslate import translate
        except ImportError as exc:
            raise TranslationConfigurationError(
                "argostranslate is not installed in the private worker."
            ) from exc
        self._languages = {
            language.code: language
            for language in translate.get_installed_languages()
        }

    def _pair(self, source: str, target: str):
        language = self._languages.get(source)
        destination = self._languages.get(target)
        if language is None or destination is None:
            raise TranslationConfigurationError(
                f"Required offline language pair {source}→{target} is not installed."
            )
        try:
            pair = language.get_translation(destination)
        except (KeyError, AttributeError) as exc:
            raise TranslationConfigurationError(
                f"Required offline translation pair {source}→{target} is not installed."
            ) from exc
        if pair is None:
            raise TranslationConfigurationError(
                f"Required offline translation pair {source}→{target} is not installed."
            )
        return pair

    def translate(self, text: str, source: str, target: str = "ar") -> str:
        value = str(text or "").strip()
        if not value:
            raise LocalizationError("OCR returned empty text.")
        if target != "ar":
            raise ValueError("This provider only supports Arabic output.")
        if source == "ko":
            intermediate = self._pair("ko", "en").translate(value).strip()
            if not intermediate:
                raise LocalizationError("Korean→English translation returned empty text.")
            result = self._pair("en", "ar").translate(intermediate).strip()
        elif source == "en":
            result = self._pair("en", "ar").translate(value).strip()
        else:
            raise LocalizationError(f"Unsupported OCR source language: {source}")
        if not result or not re.search(r"[\u0600-\u06ff]", result):
            raise LocalizationError("Translation did not produce readable Arabic text.")
        return result


def translate_ocr_regions(
    regions: list[dict[str, Any]],
    translator: Any,
    *,
    min_confidence: float = 0.75,
    source_detector: Callable[[str], str] = detect_source_language,
) -> list[dict[str, Any]]:
    """Return copied OCR regions with Arabic text; reject the whole page on gaps.

    Low-confidence or untranslated regions stop the page. This prevents a
    partially translated image or original English/Korean dialogue from being
    represented as a successful Arabic result.
    """
    if not isinstance(regions, list) or not regions:
        raise LocalizationError("No OCR regions were available to translate.")
    if not 0.0 <= min_confidence <= 1.0:
        raise ValueError("min_confidence must be between 0 and 1.")

    translated = []
    for index, region in enumerate(regions, start=1):
        if not isinstance(region, dict):
            raise LocalizationError(f"OCR region {index} is invalid.")
        text = str(region.get("text", "")).strip()
        if not text:
            raise LocalizationError(f"OCR region {index} has no source text.")
        try:
            confidence = float(region.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < min_confidence or region.get("low_confidence"):
            raise LocalizationError(f"OCR region {index} is below the confidence threshold.")

        source = source_detector(text)
        try:
            arabic = translator.translate(text, source, "ar")
        except Exception as exc:
            raise LocalizationError(
                f"Arabic translation failed for OCR region {index}."
            ) from exc
        arabic = str(arabic or "").strip()
        if not arabic or not re.search(r"[\u0600-\u06ff]", arabic):
            raise LocalizationError(f"OCR region {index} did not produce Arabic text.")

        item = dict(region)
        item["translated_text"] = arabic
        item["source_language"] = source
        translated.append(item)
    return translated
