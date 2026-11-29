import unittest

from arabic_source_adapters import (
    parse_arabic_chapter,
    parse_arabic_detail,
    parse_arabic_listing,
)


class ArabicSourceAdapterTests(unittest.TestCase):
    def test_teamx_listing_finds_series_only(self):
        html = """
        <a href="/series/martial-peak">مستمرة مانها صيني Martial Peak</a>
        <a href="/series/martial-peak/3862">الفصل 3862</a>
        <a href="https://example.com/series/nope">Ignored</a>
        """
        rows = parse_arabic_listing(
            html, "https://olympustaff.com/series", "teamx_html"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "martial-peak")
        self.assertEqual(rows[0]["title"], "Martial Peak")

    def test_teamx_detail_parses_chapter_metadata(self):
        html = """
        <meta property="og:title" content="Martial Peak - مانجا مترجمة | Team-X">
        <meta property="og:description" content="وصف العمل">
        <a href="/series/martial-peak/3862">الفصل رقم 3862 الرصاصة الأخيرة</a>
        <a href="/series/martial-peak/3861">الفصل رقم 3861</a>
        """
        detail = parse_arabic_detail(
            html, "https://olympustaff.com/series/martial-peak", "teamx_html"
        )
        self.assertEqual(detail["title"], "Martial Peak")
        self.assertEqual([c["number"] for c in detail["chapters"]], [3861, 3862])
        self.assertEqual(detail["chapters"][-1]["url"],
                         "https://olympustaff.com/series/martial-peak/3862")

    def test_azora_listing_and_detail_parse_series_and_chapters(self):
        listing = parse_arabic_listing(
            '<a href="/series/en-travesti-i-became-a-fake-prince1">En Travesti</a>',
            "https://azorafly.com/",
            "azora",
        )
        self.assertEqual(listing[0]["external_id"], "en-travesti-i-became-a-fake-prince1")

        detail = parse_arabic_detail(
            """
            <meta property="og:title" content="En Travesti – I Became a Fake Prince مانهوا">
            <meta property="og:description" content="ملخص عربي">
            <meta property="og:image" content="https://storage.azorafly.com/cover.webp">
            <a href="/series/en-travesti-i-became-a-fake-prince1/chapter-42">الفصل 42 جديد</a>
            <a href="/series/en-travesti-i-became-a-fake-prince1/chapter-36">الفصل 36</a>
            """,
            "https://azorafly.com/series/en-travesti-i-became-a-fake-prince1",
            "azora",
        )
        self.assertEqual(detail["title"], "En Travesti – I Became a Fake Prince")
        self.assertEqual(len(detail["chapters"]), 2)
        self.assertTrue(detail["cover_url"].startswith("https://storage.azorafly.com/"))

    def test_azora_public_og_cover_on_site_host_is_accepted(self):
        detail = parse_arabic_detail(
            """
            <meta property="og:title" content="Golden Chevalier">
            <meta property="og:image" content="https://azorafly.com/api/og-image/series/golden-chevalier/cover.webp">
            """,
            "https://azorafly.com/series/golden-chevalier",
            "azora",
        )
        self.assertEqual(
            detail["cover_url"],
            "https://azorafly.com/api/og-image/series/golden-chevalier/cover.webp",
        )

    def test_azora_free_chapter_is_public_only_when_page_images_exist(self):
        result = parse_arabic_chapter(
            """
            <p>الفصل 36</p>
            <img alt="Page 1" src="https://storage.azorafly.com/upload/series/work/test-id/page-0001_01.jpg">
            <img alt="Page 2" src="https://storage.azorafly.com/upload/series/work/test-id/page-0002_02.jpg">
            """,
            "https://azorafly.com/series/work/chapter-36",
            "azora",
        )
        self.assertEqual(result["access_status"], "public")
        self.assertEqual(result["content_language"], "ar")
        self.assertEqual(result["page_count"], 2)

    def test_teamx_chapter_extracts_only_episode_images(self):
        result = parse_arabic_chapter(
            """
            <img alt="site logo" src="https://cdn.olympustaff.com/logo.webp">
            <img alt="image of episode" src="https://cdn.olympustaff.com/uploads/manga_abc/3862/001.webp">
            <img alt="image of episode" src="https://cdn.olympustaff.com/uploads/manga_abc/3862/002.webp">
            """,
            "https://olympustaff.com/series/martial-peak/3862",
            "teamx_html",
        )
        self.assertEqual(result["access_status"], "public")
        self.assertEqual(result["page_count"], 2)
        self.assertTrue(all("/uploads/manga_abc/3862/" in url for url in result["page_urls"]))

    def test_teamx_real_uploaded_chapter_images_do_not_require_alt_or_class(self):
        result = parse_arabic_chapter(
            """
            <h1>الرصاصة الأخيرة...</h1>
            <img src="https://cdn.olympustaff.com/uploads/manga_4e732/3862/7a6a8699385c53f5804a1ea27abc9f90.01.webp">
            <img src="https://cdn.olympustaff.com/uploads/manga_4e732/3862/d836dad4d90e40e09813f091c541720e.02.webp">
            <img src="https://cdn.olympustaff.com/images/TeamX.png">
            """,
            "https://olympustaff.com/series/martial-peak/3862",
            "teamx_html",
        )
        self.assertEqual(result["access_status"], "public")
        self.assertEqual(result["page_count"], 2)
        self.assertIn("/uploads/manga_4e732/3862/", result["page_urls"][0])
        self.assertNotIn("TeamX.png", " ".join(result["page_urls"]))

    def test_azora_real_uploaded_reader_pages_do_not_require_alt_or_class(self):
        result = parse_arabic_chapter(
            """
            <p>فصل مجاني</p>
            <img src="https://storage.azorafly.com/upload/series/en-travesti-i-became-a-fake-prince1/16fff318-9711-4ae3-be2b-9c5fbd9d7012/page-0001_01_1792259561903-527536.jpg">
            <img src="https://storage.azorafly.com/upload/series/en-travesti-i-became-a-fake-prince1/16fff318-9711-4ae3-be2b-9c5fbd9d7012/page-0002_02_1792259561903-441997.jpg">
            <img src="https://storage.azorafly.com/upload/series/other-work/16fff318/page-0003_03.jpg">
            """,
            "https://azorafly.com/series/en-travesti-i-became-a-fake-prince1/chapter-36",
            "azora",
        )
        self.assertEqual(result["access_status"], "public")
        self.assertEqual(result["page_count"], 2)
        self.assertTrue(all("/page-" in url for url in result["page_urls"]))

    def test_azora_sitemap_accepts_escaped_special_character_slugs(self):
        items = parse_arabic_listing(
            """
            <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
              <url><loc>https://azorafly.com/series/i%27m-trying-to-become-part-of-the-dark-duke%27s-family</loc></url>
              <url><loc>https://azorafly.com/series/from-child-actor-to-world-star%21</loc></url>
              <url><loc>https://azorafly.com/series/swordmasters-youngest-son</loc></url>
              <url><loc>https://azorafly.com/series/swordmasters-youngest-son</loc></url>
            </urlset>
            """,
            "https://azorafly.com/series-sitemap.xml",
            "azora",
        )
        self.assertEqual(len(items), 3)
        self.assertIn("i%27m-trying", items[0]["external_id"])
        self.assertIn("world-star", items[1]["external_id"])

    def test_azora_locked_chapter_is_never_treated_as_public(self):
        result = parse_arabic_chapter(
            """
            <p>الفصل 42</p>
            <p>فصل مقفل</p>
            <p>كوميك مدفوع</p>
            <p>يرجى تسجيل الدخول لفتح الفصول.</p>
            """,
            "https://azorafly.com/series/work/chapter-42",
            "azora",
        )
        self.assertEqual(result["access_status"], "locked")
        self.assertEqual(result["page_urls"], [])

    def test_azora_series_sitemap_extracts_unique_work_slugs(self):
        items = parse_arabic_listing(
            """
            <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
              <url><loc>https://azorafly.com/series/first-work</loc></url>
              <url><loc>https://azorafly.com/series/second-work</loc></url>
              <url><loc>https://azorafly.com/series/first-work</loc></url>
              <url><loc>https://azorafly.com/series/third-work/chapter-2</loc></url>
              <url><loc>https://evil.example/series/not-ours</loc></url>
            </urlset>
            """,
            "https://azorafly.com/series-sitemap.xml",
            "azora",
        )
        self.assertEqual([item["external_id"] for item in items], ["first-work", "second-work"])
        self.assertEqual(items[0]["url"], "https://azorafly.com/series/first-work")

    def test_azora_paid_chapter_hint_is_preserved_from_catalogue(self):
        detail = parse_arabic_detail(
            """
            <meta property="og:title" content="Sample Work">
            <a href="/series/sample-work/chapter-79">الفصل 79 مدفوع</a>
            """,
            "https://azorafly.com/series/sample-work",
            "azora",
        )
        self.assertEqual(detail["chapters"][0]["access_hint"], "locked")

    def test_azora_explicitly_unpaid_chapter_is_not_marked_locked(self):
        detail = parse_arabic_detail(
            """
            <meta property="og:title" content="Sample Work">
            <a href="/series/sample-work/chapter-36">الفصل 36 غير مدفوع</a>
            """,
            "https://azorafly.com/series/sample-work",
            "azora",
        )
        self.assertIsNone(detail["chapters"][0]["access_hint"])

    def test_azora_explicitly_unpaid_chapter_page_remains_public(self):
        result = parse_arabic_chapter(
            """
            <p>الفصل 36 غير مدفوع</p>
            <img alt="page 1" src="https://storage.azorafly.com/upload/series/sample-work/test-id/page-0001_01.jpg">
            """,
            "https://azorafly.com/series/sample-work/chapter-36",
            "azora",
        )
        self.assertEqual(result["access_status"], "public")
        self.assertEqual(result["page_count"], 1)

    def test_azora_paid_chapter_preview_images_are_still_locked(self):
        result = parse_arabic_chapter(
            """
            <p>الفصل 79 مدفوع</p>
            <img alt="Sample Work Page 1" src="https://storage.azorafly.com/upload/series/sample-work/test-id/page-0001_01.jpg">
            <img alt="Sample Work Page 2" src="https://storage.azorafly.com/chapter-79/002.webp">
            """,
            "https://azorafly.com/series/sample-work/chapter-79",
            "azora",
        )
        self.assertEqual(result["access_status"], "locked")
        self.assertEqual(result["page_urls"], [])

    def test_external_image_hosts_are_rejected(self):
        result = parse_arabic_chapter(
            '<img src="https://untrusted.example/page.webp">',
            "https://olympustaff.com/series/martial-peak/3862",
            "teamx_html",
        )
        self.assertEqual(result["page_urls"], [])
        self.assertEqual(result["access_status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
