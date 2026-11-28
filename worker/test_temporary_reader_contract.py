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

    def test_page_discovery_rejects_missing_or_nonsequential_pages(self):
        catalog = self.read("catalog.js")
        self.assertIn('throw new Error("chapter_page_order_invalid")', catalog)
        self.assertIn("number !== index + 1", catalog)
        self.assertIn("numbers.length > 200", catalog)


if __name__ == "__main__":
    unittest.main()
