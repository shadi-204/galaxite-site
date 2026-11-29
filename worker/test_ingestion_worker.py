import json
import unittest
from unittest.mock import patch

import ingestion_worker
from ingestion_worker import WorkerError, _validate_manifest, _https_url, _fetch_chapter


class FeedValidationTests(unittest.TestCase):
    def test_accepts_minimal_feed(self):
        self.assertEqual(_validate_manifest({"schema": "galaxite-feed-v1", "works": []})["works"], [])

    def test_rejects_unknown_schema(self):
        with self.assertRaises(WorkerError):
            _validate_manifest({"schema": "other", "works": []})

    def test_rejects_missing_title(self):
        with self.assertRaises(WorkerError):
            _validate_manifest({"schema": "galaxite-feed-v1", "works": [{"chapters": []}]})

    def test_blocks_http(self):
        with self.assertRaises(WorkerError):
            _https_url("http://example.com/feed.json")

    def test_blocks_nonstandard_https_port(self):
        with self.assertRaises(WorkerError):
            _https_url("https://example.com:8443/feed.json")


class FakeSupabase:
    def __init__(self):
        self.updates = []
        self.inserts = []
        self.upserts = []
        self.uploads = []

    def rows(self, table, query):
        if table == "site_chapter_source_links":
            return [{"id": "source-link"}]
        if table == "site_chapter_processing_jobs":
            return []
        return []

    def update(self, table, query, row):
        self.updates.append((table, query, row))

    def insert(self, table, row):
        self.inserts.append((table, row))
        return {"id": "processing-job"}

    def upsert(self, table, conflict, row):
        self.upserts.append((table, conflict, row))
        return row

    def upload(self, bucket, path, content, mime, *, upsert=True):
        self.uploads.append((bucket, path, mime, upsert))


class ArabicSourceFetchTests(unittest.TestCase):
    def source(self, adapter):
        return {
            "id": "source-id",
            "adapter_key": adapter,
            "enabled": True,
            "authorization_status": "authorized",
            "base_url": "https://olympustaff.com" if adapter == "teamx_html" else "https://azorafly.com",
        }

    def job(self, adapter, chapter_url):
        return {
            "id": "job-id",
            "external_chapter_id": "chapter-uuid",
            "payload": {
                "adapter_key": adapter,
                "chapter_url": chapter_url,
                "external_chapter_id": "work:chapter-42",
            },
        }

    def test_locked_azora_chapter_is_skipped_without_downloading_images(self):
        db = FakeSupabase()
        html = b"<p>فصل مقفل</p><p>كوميك مدفوع</p><p>يرجى تسجيل الدخول لفتح الفصول</p>"
        with patch.object(ingestion_worker, "_request", return_value=(html, "text/html")):
            _fetch_chapter(
                db, self.source("azora"),
                self.job("azora", "https://azorafly.com/series/work/chapter-42"),
            )
        self.assertEqual(db.uploads, [])
        self.assertTrue(any(
            row.get("access_status") == "locked"
            for _, _, row in db.updates
        ))
        self.assertTrue(any(
            table == "site_ingestion_jobs" and row.get("status") == "completed"
            for table, _, row in db.updates
        ))

    def test_public_teamx_chapter_downloads_only_allowlisted_page_images(self):
        db = FakeSupabase()
        chapter_html = b'<img alt="image of episode" src="https://cdn.olympustaff.com/episode/001.webp">'
        image_bytes = b"RIFFfake-webp-data"
        with patch.object(
            ingestion_worker, "_request",
            side_effect=[(chapter_html, "text/html"), (image_bytes, "image/webp")],
        ), patch.object(ingestion_worker, "_https_url", side_effect=lambda url: url):
            _fetch_chapter(
                db, self.source("teamx_html"),
                self.job("teamx_html", "https://olympustaff.com/series/work/42"),
            )
        self.assertEqual(len(db.uploads), 1)
        self.assertEqual(db.uploads[0][2], "image/webp")
        self.assertTrue(any(
            row.get("access_status") == "public"
            for _, _, row in db.updates
        ))
        self.assertTrue(any(
            table == "site_chapter_pages" and row.get("storage_path")
            for table, _, row in db.upserts
        ))



if __name__ == "__main__":
    unittest.main()
