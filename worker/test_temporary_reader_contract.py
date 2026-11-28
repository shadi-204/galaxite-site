from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class TemporaryReaderContractTests(unittest.TestCase):
    def read(self, relative_path: str) -> str:
        return (ROOT / relative_path).read_text(encoding="utf-8")

    def test_reader_loads_arabic_module_before_app(self):
        html = self.read("index.html")
        self.assertIn('temporary-reader.js?v=1', html)
        self.assertLess(html.index("temporary-reader.js"), html.index("app.js"))

    def test_normal_reader_does_not_render_source_page_urls(self):
        app = self.read("app.js")
        self.assertIn("GALAXITE_INIT_TRANSLATED_READER", app)
        self.assertNotIn('pages.map((p) => `<img src="${esc(p)}"', app)
        self.assertNotIn("getChapterPages(w.id || slug(w)", app)

    def test_catalog_uses_metadata_only_and_ephemeral_translation_response(self):
        catalog = self.read("catalog.js")
        self.assertIn("metadataOnly: true", catalog)
        self.assertIn('"/functions/v1/translate-chapter-page"', catalog)
        self.assertIn('cache: "no-store"', catalog)
        self.assertIn('credentials: "omit"', catalog)

    def test_gateway_restricts_public_content_and_never_caches_images(self):
        gateway = self.read("supabase/functions/translate-chapter-page/index.ts")
        self.assertIn('"Cache-Control": "private, no-store, no-cache, max-age=0"', gateway)
        self.assertIn('chapter.is_premium === true', gateway)
        self.assertIn('sourceUrl.hostname !== "cdn.asurascans.com"', gateway)
        self.assertIn('/storage/v1/object/authenticated/galaxite-chapters/', gateway)
        self.assertNotIn('storage/v1/object/public/', gateway)

    def test_reader_has_no_original_fallback_and_cleans_blob_urls(self):
        reader = self.read("temporary-reader.js")
        self.assertIn("URL.createObjectURL(blob)", reader)
        self.assertIn("URL.revokeObjectURL(url)", reader)
        self.assertIn("blobUrls.clear()", reader)
        self.assertIn("controller.abort()", reader)
        self.assertIn("لم نعرض الصفحة الأصلية", reader)
        self.assertIn("140000", reader)

    def test_gateway_uses_persistent_r2_cache_with_integrity_checks(self):
        gateway = self.read("supabase/functions/translate-chapter-page/index.ts")
        adapter = self.read("supabase/functions/_shared/r2-translated-pages.ts")
        self.assertIn("assertR2Configured()", gateway)
        self.assertIn("claim_site_translated_page", gateway)
        self.assertIn("getTranslatedPageMetadata", gateway)
        self.assertIn("getTranslatedPageReadUrl", gateway)
        self.assertNotIn("readTranslatedPageFromR2", gateway)
        self.assertIn("writeTranslatedPageToR2", gateway)
        self.assertIn("invalidate_site_translated_page", gateway)
        self.assertIn("objectMetadata.sha256 !== metadata.sha256", gateway)
        self.assertIn("activeLease.token", gateway)
        self.assertIn("redirect: \"manual\"", adapter)
        self.assertIn("MAX_TRANSLATED_PAGE_BYTES", adapter)
        self.assertIn("signQuery: true", adapter)
        self.assertNotIn("public-read", adapter.lower())

    def test_cache_migration_covers_invalidation_and_service_role_only(self):
        migration = self.read("supabase/migrations/20261129010000_persistent_translated_page_cache.sql")
        workflow = self.read(".github/workflows/temporary-ocr-tests.yml")
        self.assertIn("invalidate_site_translated_page", migration)
        self.assertIn("to service_role", migration)
        self.assertIn("invalidate_site_translated_page", workflow)
        self.assertIn("invalidated cache could not be regenerated", workflow)

    def test_reader_downloads_from_short_lived_r2_url_without_gateway_proxy(self):
        catalog = self.read("catalog.js")
        gateway = self.read("supabase/functions/translate-chapter-page/index.ts")
        deployment = self.read("worker/DEPLOYMENT_OCR.md")
        self.assertIn("a-f0-9", catalog)
        self.assertIn('signedUrl.searchParams.get("X-Amz-Expires") !== "300"', catalog)
        self.assertIn('signedUrl.searchParams.has("X-Amz-Signature")', catalog)
        self.assertIn('method: "GET"', catalog)
        self.assertIn("getTranslatedPageReadUrl(objectKey, 300)", gateway)
        self.assertIn('"AllowedMethods": ["GET", "HEAD"]', deployment)
        self.assertIn("feature-temporary-ocr-reader.galaxite-preview.pages.dev", deployment)
        self.assertIn("short-lived (5-minute) presigned GET URL", deployment)

    def test_page_discovery_rejects_missing_or_nonsequential_pages(self):
        catalog = self.read("catalog.js")
        self.assertIn('throw new Error("chapter_page_order_invalid")', catalog)
        self.assertIn("number !== index + 1", catalog)
        self.assertIn("numbers.length > 200", catalog)


if __name__ == "__main__":
    unittest.main()
