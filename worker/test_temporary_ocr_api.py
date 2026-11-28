"""HTTP-boundary tests; no OCR model, API secret, or network service is needed."""
from __future__ import annotations

import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from temporary_ocr_api import (
    APIConfigurationError,
    ExplicitLetteringBoxRequired,
    make_handler,
)
from temporary_ocr_pipeline import PageProcessingError


TOKEN = "test-only-secret-token-with-at-least-32-characters"


class TemporaryOCRAPITests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        def processor(payload):
            self.calls.append(payload)
            if payload == b"processing-error":
                raise PageProcessingError("private internal detail")
            return b"translated-webp"
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(processor, api_token=TOKEN, max_input_bytes=128),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, method, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=2)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def test_health_endpoint_is_minimal(self):
        status, headers, body = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body, b'{"status":"ok"}')
        self.assertIn("no-store", headers["Cache-Control"])

    def test_wrong_path_is_not_a_proxy_or_fetch_endpoint(self):
        status, _, _ = self.request("POST", "/v1/fetch?url=https://example.com")
        self.assertEqual(status, 404)
        self.assertEqual(self.calls, [])

    def test_requires_bearer_secret(self):
        status, _, _ = self.request(
            "POST", "/v1/process-page", b"image",
            {"Content-Type": "image/webp"},
        )
        self.assertEqual(status, 401)
        self.assertEqual(self.calls, [])

    def test_accepts_bytes_only_and_returns_no_store_image(self):
        status, headers, body = self.request(
            "POST", "/v1/process-page", b"page-bytes",
            {"Authorization": "Bearer " + TOKEN, "Content-Type": "image/webp"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"translated-webp")
        self.assertEqual(headers["Content-Type"], "image/webp")
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertEqual(self.calls, [b"page-bytes"])

    def test_rejects_oversized_body_before_processing(self):
        status, _, _ = self.request(
            "POST", "/v1/process-page", b"x" * 129,
            {"Authorization": "Bearer " + TOKEN, "Content-Type": "image/png"},
        )
        self.assertEqual(status, 413)
        self.assertEqual(self.calls, [])

    def test_rejects_non_image_content_type(self):
        status, _, _ = self.request(
            "POST", "/v1/process-page", b"not-an-image",
            {"Authorization": "Bearer " + TOKEN, "Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)
        self.assertEqual(self.calls, [])

    def test_rejects_chunked_transfer(self):
        status, _, _ = self.request(
            "POST", "/v1/process-page", b"image",
            {
                "Authorization": "Bearer " + TOKEN,
                "Content-Type": "image/png",
                "Transfer-Encoding": "chunked",
            },
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.calls, [])


    def test_processing_failure_returns_generic_error_without_details(self):
        status, _, body = self.request(
            "POST", "/v1/process-page", b"processing-error",
            {"Authorization": "Bearer " + TOKEN, "Content-Type": "image/webp"},
        )
        self.assertEqual(status, 422)
        self.assertEqual(body, b'{"error":"page_processing_failed"}')
        self.assertNotIn(b"private internal detail", body)

    def test_lettering_refuses_regions_without_verified_bubble_box(self):
        class DummyLettering:
            def __init__(self):
                self.called = False
            def render(self, image_path, regions, output_path):
                self.called = True

        delegate = DummyLettering()
        strict = ExplicitLetteringBoxRequired(delegate)
        with self.assertRaises(PageProcessingError):
            strict.render(None, [{"polygon": [[1, 1], [5, 1], [5, 5]]}], None)
        self.assertFalse(delegate.called)

    def test_lettering_passes_only_explicit_boxes_to_renderer(self):
        class DummyLettering:
            def __init__(self):
                self.called = False
            def render(self, image_path, regions, output_path):
                self.called = True

        delegate = DummyLettering()
        strict = ExplicitLetteringBoxRequired(delegate)
        strict.render(None, [{"lettering_box": [1, 1, 10, 10]}], None)
        self.assertTrue(delegate.called)

    def test_token_must_be_long(self):
        with self.assertRaises(APIConfigurationError):
            make_handler(lambda data: data, api_token="short")


if __name__ == "__main__":
    unittest.main()
