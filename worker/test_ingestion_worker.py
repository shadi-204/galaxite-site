import json
import unittest
from unittest.mock import patch

import ingestion_worker
from ingestion_worker import WorkerError, _validate_manifest, _https_url, _fetch_chapter, _discover, schedule_discovery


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

    def test_fetch_all_rows_uses_offset_until_the_final_partial_page(self):
        class PagedDB:
            def __init__(self):
                self.queries = []

            def rows(self, table, query):
                self.queries.append(query)
                if "offset=0" in query:
                    return [{"id": "1"}, {"id": "2"}]
                if "offset=2" in query:
                    return [{"id": "3"}]
                return []

        db = PagedDB()
        rows = ingestion_worker._fetch_all_rows(
            db, "site_works", "id,title", page_size=2, max_pages=3
        )
        self.assertEqual([row["id"] for row in rows], ["1", "2", "3"])
        self.assertEqual(len(db.queries), 2)
        self.assertIn("offset=0", db.queries[0])
        self.assertIn("offset=2", db.queries[1])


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



class AsuraWorkIdentityTests(unittest.TestCase):
    def test_asura_exact_title_without_independent_evidence_is_held_for_owner_review(self):
        class IdentityDB:
            def __init__(self):
                self.upserts = []
                self.inserts = []
                self.updates = []

            def rows(self, table, query):
                if table == "site_works":
                    return [{
                        "id": "canonical-work",
                        "title": "Solo Leveling",
                        "type": "مانهوا",
                        "genres": [],
                        "description": "",
                    }]
                if table in {"site_work_aliases", "site_work_source_links", "site_ingestion_jobs"}:
                    return []
                return []

            def upsert(self, table, conflict, row):
                self.upserts.append((table, conflict, row))
                return row

            def insert(self, table, row):
                self.inserts.append((table, row))
                return {"id": "created-id"}

            def update(self, table, query, row):
                self.updates.append((table, query, row))

        db = IdentityDB()
        source = {"id": "asura-source", "enabled": True, "authorization_status": "authorized"}
        job = {"id": "discover-job", "payload": {"page": 1}}
        listing = [{
            "url": "https://asurascans.com/comics/solo-leveling",
            "slug": "solo-leveling-7de80a82",
            "title": "Solo Leveling",
        }]
        detail = {
            "title": "Solo Leveling",
            "type": "مانهوا",
            "genres": [],
            "description": "",
            "cover_url": None,
            "chapters": [],
        }
        with patch.object(ingestion_worker, "_request", return_value=(b"<html></html>", "text/html")), \
             patch.object(ingestion_worker, "parse_listing", return_value=listing), \
             patch.object(ingestion_worker, "parse_detail", return_value=detail), \
             patch.dict("os.environ", {"ASURA_BROWSE_PAGES": "1"}):
            ingestion_worker._discover_asura(db, source, job)

        source_links = [row for table, _, row in db.upserts if table == "site_work_source_links"]
        self.assertEqual(len(source_links), 1)
        self.assertEqual(source_links[0]["link_status"], "pending_review")
        self.assertEqual(source_links[0]["proposed_work_id"], "canonical-work")
        self.assertFalse(any(table == "site_works" for table, _ in db.inserts))



    def test_pending_suggestion_is_not_treated_as_a_trusted_match(self):
        from work_matching import match_work_candidates

        result = match_work_candidates(
            {
                "title": "The Runaway Countess Has Returned",
                "type": "مانهوا",
                "genres": ["أكشن", "خيال", "دراما", "رومانسي"],
                "description": "سأتحرر من قفصي وأسقط مملكة زوجي.",
            },
            [{
                "id": "candidate-work",
                "title": "Am I The Only One Who Didn't Know The Villainess Was A Man?",
                "type": "مانهوا",
                "genres": ["أكشن", "خيال", "دراما", "رومانسي"],
                "description": "أميرة تكتشف سرًا مخفيًا عن عائلتها.",
            }],
        )
        self.assertEqual(result["decision"], "separate")
        self.assertIsNone(result["candidate_work_id"])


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
        html = "<p>فصل مقفل</p><p>كوميك مدفوع</p><p>يرجى تسجيل الدخول لفتح الفصول</p>".encode("utf-8")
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


    def test_json_feed_refresh_does_not_unpublish_existing_work(self):
        db = FakeSupabase()
        db.rows = lambda table, query: [{"id": "existing-work"}] if table == "site_works" else []
        source = {
            "id": "source-json",
            "adapter_key": "galaxite_json_feed",
            "enabled": True,
            "authorization_status": "authorized",
            "base_url": "https://feed.example",
        }
        job = {"id": "discover-job"}
        manifest = {"schema": "galaxite-feed-v1", "works": [{
            "title": "Existing title", "chapters": []
        }]}
        with patch.object(ingestion_worker, "_source_manifest", return_value=(manifest, "feed.example")):
            _discover(db, source, job)
        work_updates = [row for table, _, row in db.updates if table == "site_works"]
        self.assertEqual(len(work_updates), 1)
        self.assertNotIn("is_published", work_updates[0])

    def test_schedule_deduplicates_legacy_adapter_rows(self):
        class ScheduleDB(FakeSupabase):
            def rows(self, table, query):
                if table == "site_content_sources":
                    return [
                        {"id": "asura-old", "source_key": "asura-legacy", "adapter_key": "asura_scans", "poll_interval_minutes": 60},
                        {"id": "asura-main", "source_key": "asura_scans", "adapter_key": "asura_scans", "poll_interval_minutes": 60},
                        {"id": "teamx", "source_key": "teamx", "adapter_key": "teamx_html", "poll_interval_minutes": 60},
                        {"id": "azora", "source_key": "azora", "adapter_key": "azora", "poll_interval_minutes": 60},
                        {"id": "feed-a", "source_key": "feed-a", "adapter_key": "galaxite_json_feed", "poll_interval_minutes": 60},
                    ]
                return []
        db = ScheduleDB()
        schedule_discovery(db)
        queued_source_ids = [row["source_id"] for _, row in db.inserts]
        self.assertEqual(queued_source_ids.count("asura-main"), 1)
        self.assertNotIn("asura-old", queued_source_ids)
        self.assertEqual(set(queued_source_ids), {"asura-main", "teamx", "azora", "feed-a"})

    def test_public_teamx_chapter_registers_remote_arabic_urls_without_downloads(self):
        db = FakeSupabase()
        chapter_html = b"""
        <img src="https://cdn.olympustaff.com/uploads/manga_4e732/3862/7a6a8699385c53f5804a1ea27abc9f90.01.webp">
        <img src="https://cdn.olympustaff.com/uploads/manga_4e732/3862/d836dad4d90e40e09813f091c541720e.02.webp">
        """
        with patch.object(
            ingestion_worker, "_request", return_value=(chapter_html, "text/html")
        ), patch.object(ingestion_worker, "_https_url", side_effect=lambda url: url):
            _fetch_chapter(
                db, self.source("teamx_html"),
                self.job("teamx_html", "https://olympustaff.com/series/martial-peak/3862"),
            )
        self.assertEqual(db.uploads, [])
        pages = [row for table, _, row in db.upserts if table == "site_chapter_pages"]
        self.assertEqual(len(pages), 2)
        self.assertTrue(all(row["image_url"].startswith("https://cdn.olympustaff.com/") for row in pages))
        self.assertTrue(all(row["storage_path"] is None for row in pages))
        self.assertTrue(any(
            row.get("access_status") == "public"
            for _, _, row in db.updates
        ))
        self.assertTrue(any(
            table == "site_chapter_processing_jobs" and row.get("status") == "ready"
            for table, row in db.inserts
        ))
        self.assertTrue(any(
            table == "site_ingestion_jobs" and row.get("status") == "completed"
            for table, _, row in db.updates
        ))

    def test_public_azora_chapter_registers_reader_pages_without_downloads(self):
        db = FakeSupabase()
        chapter_html = """
        <p>فصل مجاني</p>
        <img src="https://storage.azorafly.com/upload/series/en-travesti-i-became-a-fake-prince1/16fff318/page-0001_01.jpg">
        <img src="https://storage.azorafly.com/upload/series/en-travesti-i-became-a-fake-prince1/16fff318/page-0002_02.jpg">
        """.encode("utf-8")
        with patch.object(
            ingestion_worker, "_request", return_value=(chapter_html, "text/html")
        ), patch.object(ingestion_worker, "_https_url", side_effect=lambda url: url):
            _fetch_chapter(
                db, self.source("azora"),
                self.job("azora", "https://azorafly.com/series/en-travesti-i-became-a-fake-prince1/chapter-36"),
            )
        self.assertEqual(db.uploads, [])
        pages = [row for table, _, row in db.upserts if table == "site_chapter_pages"]
        self.assertEqual(len(pages), 2)
        self.assertTrue(all(row["image_url"].startswith("https://storage.azorafly.com/upload/series/") for row in pages))
        self.assertTrue(all(row["storage_path"] is None for row in pages))



if __name__ == "__main__":
    unittest.main()
