"""Private, byte-only HTTP boundary for temporary Galaxite page processing.

This service never accepts page URLs, chapter IDs, redirects, or arbitrary fetch
targets. A trusted gateway must authorize a chapter, resolve an allowlisted page
URL, fetch its bytes, then call this endpoint with those bytes.
"""
from __future__ import annotations

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

try:
    from .temporary_ocr_pipeline import (
        MAX_INPUT_BYTES,
        MAX_OUTPUT_BYTES,
        PageProcessingError,
        process_page_ephemerally,
    )
except ImportError:  # support unittest discovery with worker/ on sys.path
    from temporary_ocr_pipeline import (
        MAX_INPUT_BYTES,
        MAX_OUTPUT_BYTES,
        PageProcessingError,
        process_page_ephemerally,
    )


class APIConfigurationError(RuntimeError):
    """The private OCR API is missing required server-side configuration."""


class ExplicitLetteringBoxRequired:
    """Prevent heuristic text placement until a bubble-inner-box detector exists."""

    def __init__(self, provider):
        self.provider = provider

    def render(self, image_path, regions, output_path):
        for region in regions:
            box = region.get("lettering_box")
            if not isinstance(box, (list, tuple)) or len(box) != 4:
                raise PageProcessingError(
                    "Speech-bubble layout is not verified for this text region."
                )
        self.provider.render(image_path, regions, output_path)


def build_production_processor() -> Callable[[bytes], bytes]:
    """Load only explicitly installed local models; never download weights."""
    required = (
        "GALAXITE_LAMA_MODEL",
        "GALAXITE_OCR_DET_MODEL_DIR",
        "GALAXITE_OCR_REC_MODEL_DIR",
        "GALAXITE_ARABIC_FONT",
    )
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise APIConfigurationError(
            "Missing local model/font configuration: " + ", ".join(missing)
        )

    model_path = os.environ["GALAXITE_LAMA_MODEL"]
    det_dir = os.environ["GALAXITE_OCR_DET_MODEL_DIR"]
    rec_dir = os.environ["GALAXITE_OCR_REC_MODEL_DIR"]
    font_path = os.environ["GALAXITE_ARABIC_FONT"]
    from pathlib import Path

    if not Path(model_path).is_file():
        raise APIConfigurationError("Configured LaMa model file does not exist.")
    if not Path(det_dir).is_dir() or not Path(rec_dir).is_dir():
        raise APIConfigurationError("Configured local PaddleOCR model directories are missing.")
    if not Path(font_path).is_file():
        raise APIConfigurationError("Configured Arabic font file does not exist.")

    try:
        from paddleocr import PaddleOCR
        try:
            from .temporary_ocr_pipeline import (
                ArgosTranslationProvider,
                PaddleOCRProvider,
            )
            from .temporary_ocr_providers import (
                LaMaONNXInpaintingProvider,
                PillowArabicLetteringProvider,
                create_lama_session,
            )
        except ImportError:
            from temporary_ocr_pipeline import (
                ArgosTranslationProvider,
                PaddleOCRProvider,
            )
            from temporary_ocr_providers import (
                LaMaONNXInpaintingProvider,
                PillowArabicLetteringProvider,
                create_lama_session,
            )
    except ImportError as exc:
        raise APIConfigurationError(
            "Optional OCR, translation, and inpainting dependencies are not installed."
        ) from exc

    # Explicit local model directories prevent PaddleOCR from fetching weights.
    engine = PaddleOCR(
        lang="korean",
        text_detection_model_dir=det_dir,
        text_recognition_model_dir=rec_dir,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )
    ocr = PaddleOCRProvider(engine)
    translator = ArgosTranslationProvider()
    inpainting = LaMaONNXInpaintingProvider(create_lama_session(model_path))
    lettering = ExplicitLetteringBoxRequired(
        PillowArabicLetteringProvider(font_path)
    )

    def process(image_bytes: bytes) -> bytes:
        return process_page_ephemerally(
            image_bytes,
            ocr=ocr,
            translator=translator,
            inpainting=inpainting,
            lettering=lettering,
            target_language="ar",
        )

    return process


def make_handler(
    processor: Callable[[bytes], bytes],
    *,
    api_token: str,
    max_input_bytes: int = MAX_INPUT_BYTES,
    max_concurrent: int = 1,
):
    """Create a testable handler with a constant-time bearer-token check."""
    if not isinstance(api_token, str) or len(api_token) < 32:
        raise APIConfigurationError("API token must contain at least 32 characters.")
    if max_input_bytes < 1 or max_input_bytes > MAX_INPUT_BYTES:
        raise APIConfigurationError("Invalid request byte limit.")
    if max_concurrent != 1:
        raise APIConfigurationError("This CPU worker is intentionally limited to one page at a time.")

    slots = threading.BoundedSemaphore(max_concurrent)

    class Handler(BaseHTTPRequestHandler):
        server_version = "GalaxiteTemporaryOCR"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, format, *args):
            # Do not log request headers, image content, or potentially sensitive URLs.
            return

        def _send(self, status: int, body: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, no-store, no-cache, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, code: str):
            self._send(
                status,
                json.dumps({"error": code}, separators=(",", ":")).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def do_GET(self):
            if self.path != "/healthz":
                self._json(404, "not_found")
                return
            self._send(200, b'{"status":"ok"}', "application/json")

        def do_POST(self):
            if self.path != "/v1/process-page":
                self._json(404, "not_found")
                return

            supplied = self.headers.get("Authorization", "")
            expected = "Bearer " + api_token
            if not hmac.compare_digest(supplied, expected):
                self._json(401, "unauthorized")
                return

            if self.headers.get("Transfer-Encoding"):
                self._json(400, "content_length_required")
                return
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length) if raw_length is not None else -1
            except ValueError:
                length = -1
            if length < 1:
                self._json(400, "invalid_content_length")
                return
            if length > max_input_bytes:
                self._json(413, "payload_too_large")
                return

            media_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if media_type not in {"image/png", "image/jpeg", "image/webp"}:
                self._json(415, "unsupported_media_type")
                return

            if not slots.acquire(blocking=False):
                self._json(429, "worker_busy")
                return
            try:
                try:
                    payload = self.rfile.read(length)
                except OSError:
                    self._json(408, "request_timeout")
                    return
                if len(payload) != length:
                    self._json(400, "incomplete_body")
                    return
                self.connection.settimeout(None)
                try:
                    result = processor(payload)
                except PageProcessingError:
                    self._json(422, "page_processing_failed")
                    return
                except Exception:
                    self._json(500, "processing_unavailable")
                    return

                if not isinstance(result, bytes) or not result or len(result) > MAX_OUTPUT_BYTES:
                    self._json(500, "invalid_processor_output")
                    return
                self._send(200, result, "image/webp")
            finally:
                slots.release()

    return Handler


def serve() -> None:
    token = os.environ.get("GALAXITE_OCR_API_TOKEN", "")
    if len(token) < 32:
        raise APIConfigurationError(
            "Set GALAXITE_OCR_API_TOKEN to a random secret of at least 32 characters."
        )
    processor = build_production_processor()
    handler = make_handler(
        processor,
        api_token=token,
        max_concurrent=int(os.environ.get("GALAXITE_OCR_MAX_CONCURRENT", "1")),
    )
    host = os.environ.get("GALAXITE_OCR_BIND", "0.0.0.0")
    port = int(os.environ.get("PORT", os.environ.get("GALAXITE_OCR_PORT", "7860")))
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    serve()
