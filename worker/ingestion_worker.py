#!/usr/bin/env python3
"""Galaxite ingestion worker for explicitly authorized source adapters.

Supported adapters are Galaxite JSON feeds, Asura, Team-X, and Azora. Source
requests are HTTPS-only, public-host-only, and redirects are blocked. Public
chapter pages are never unlocked or fetched through paid access. Discovered
works and chapters remain unpublished for Owner review.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import time
import uuid
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode

from asura_adapter import parse_listing, parse_detail, parse_chapter
from arabic_source_adapters import SOURCE_CONFIG, parse_arabic_listing, parse_arabic_detail, parse_arabic_chapter
from work_matching import match_work_candidates, normalize_title
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, HTTPRedirectHandler, build_opener

LOG = logging.getLogger("galaxite.worker")
API_TIMEOUT = int(os.getenv("HTTP_TIMEOUT_SECONDS", "25"))
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_PAGE_BYTES = 18 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/avif"}


class WorkerError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise WorkerError("Source redirects are blocked; configure the canonical HTTPS URL.")


_HTTP = build_opener(_NoRedirect())


def _https_url(url: str) -> str:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https" or not parsed.hostname or
        parsed.username or parsed.password or parsed.port not in (None, 443)
    ):
        raise WorkerError("Only public HTTPS URLs on port 443 are allowed.")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise WorkerError("Could not resolve source host.") from exc
    for item in addresses:
        ip = item[4][0]
        # Reject private, loopback, link-local, multicast and reserved destinations.
        import ipaddress
        addr = ipaddress.ip_address(ip)
        if not addr.is_global:
            raise WorkerError("Source resolves to a non-public network address.")
    return url


def _request(url: str, headers: dict[str, str] | None = None, max_bytes: int = MAX_MANIFEST_BYTES) -> tuple[bytes, str]:
    url = _https_url(url)
    req = Request(url, headers={"User-Agent": "GalaxiteIngestionWorker/1.0", **(headers or {})})
    try:
        with _HTTP.open(req, timeout=API_TIMEOUT) as response:
            final_url = response.geturl()
            if urlparse(final_url).hostname != urlparse(url).hostname or urlparse(final_url).scheme != "https":
                raise WorkerError("Cross-host or insecure redirects are blocked.")
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise WorkerError("Remote file exceeds the configured size limit.")
            return data, response.headers.get("Content-Type", "").split(";")[0].lower()
    except (HTTPError, URLError, TimeoutError) as exc:
        raise WorkerError(f"Remote request failed: {exc}") from exc


class Supabase:
    def __init__(self, url: str, key: str):
        self.url = url.rstrip("/")
        self.key = key

    def request(self, method: str, path: str, body: Any = None, prefer: str | None = None,
                content_type: str = "application/json", raw: bytes | None = None,
                extra_headers: dict[str, str] | None = None) -> Any:
        headers = {"apikey": self.key, "Authorization": f"Bearer {self.key}"}
        if content_type:
            headers["Content-Type"] = content_type
        if prefer:
            headers["Prefer"] = prefer
        headers.update(extra_headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = Request(f"{self.url}{path}", data=data, headers=headers, method=method)
        try:
            with _HTTP.open(req, timeout=API_TIMEOUT) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except HTTPError as exc:
            detail = exc.read(2000).decode("utf-8", "replace")
            raise WorkerError(f"Supabase {method} {path} failed ({exc.code}): {detail}") from exc
        except (URLError, TimeoutError) as exc:
            raise WorkerError(f"Supabase request failed: {exc}") from exc

    def rpc(self, name: str, args: dict[str, Any]) -> Any:
        return self.request("POST", f"/rest/v1/rpc/{name}", args)

    def rows(self, table: str, query: str) -> list[dict[str, Any]]:
        return self.request("GET", f"/rest/v1/{table}?{query}") or []

    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        result = self.request("POST", f"/rest/v1/{table}", row, "return=representation")
        return (result or [{}])[0]

    def update(self, table: str, query: str, row: dict[str, Any]) -> None:
        self.request("PATCH", f"/rest/v1/{table}?{query}", row, "return=minimal")

    def upload(self, bucket: str, path: str, content: bytes, mime: str, *, upsert: bool = True) -> None:
        safe_path = "/".join(__import__("urllib.parse", fromlist=["quote"]).quote(p, safe="") for p in path.split("/"))
        self.request(
            "POST", f"/storage/v1/object/{bucket}/{safe_path}",
            prefer="return=minimal", content_type=mime, raw=content,
            extra_headers={"x-upsert": "true"} if upsert else None,
        )

    def upsert(self, table: str, conflict: str, row: dict[str, Any]) -> dict[str, Any]:
        result = self.request(
            "POST", f"/rest/v1/{table}?on_conflict={conflict}", row,
            prefer="resolution=merge-duplicates,return=representation",
        )
        return (result or [{}])[0]


def _fetch_all_rows(
    supabase: Supabase,
    table: str,
    select: str,
    *,
    page_size: int = 1000,
    max_pages: int = 100,
) -> list[dict[str, Any]]:
    """Fetch a complete bounded PostgREST collection without silent 1000-row truncation."""
    if page_size < 1 or page_size > 1000 or max_pages < 1:
        raise ValueError("Invalid pagination bounds.")
    collected: list[dict[str, Any]] = []
    for page in range(max_pages):
        offset = page * page_size
        batch = supabase.rows(
            table,
            f"select={select}&order=id.asc&limit={page_size}&offset={offset}",
        )
        if not batch:
            return collected
        collected.extend(batch)
        if len(batch) < page_size:
            return collected
    raise WorkerError(f"Pagination safety limit reached while reading {table}.")


def _load_work_identity_index(supabase: Supabase) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Load canonical works and only Owner-approved/curated aliases."""
    works = _fetch_all_rows(
        supabase, "site_works", "id,title,type,genres,description"
    )
    alias_rows = _fetch_all_rows(
        supabase, "site_work_aliases", "id,work_id,alias,alias_kind"
    )
    trusted_kinds = {"primary", "source", "alternate", "romanized", "english", "arabic"}
    aliases_by_work: dict[str, list[str]] = {}
    for row in alias_rows:
        if row.get("alias_kind") not in trusted_kinds:
            continue
        alias = str(row.get("alias") or "").strip()
        if alias:
            aliases_by_work.setdefault(str(row.get("work_id") or ""), []).append(alias)
    return works, aliases_by_work


def _validate_manifest(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("schema") != "galaxite-feed-v1":
        raise WorkerError("Feed must declare schema=galaxite-feed-v1.")
    works = data.get("works")
    if not isinstance(works, list) or len(works) > 100:
        raise WorkerError("Feed works must be a list with at most 100 entries.")
    for work in works:
        if not isinstance(work, dict) or not str(work.get("title", "")).strip():
            raise WorkerError("Every work requires a title.")
        chapters = work.get("chapters", [])
        if not isinstance(chapters, list) or len(chapters) > 500:
            raise WorkerError("Each work may contain at most 500 chapters.")
        for chapter in chapters:
            if not isinstance(chapter, dict) or chapter.get("number") is None:
                raise WorkerError("Every chapter requires a number.")
            pages = chapter.get("pages", [])
            if not isinstance(pages, list) or len(pages) > 200:
                raise WorkerError("Each chapter may contain at most 200 page URLs.")
    return data


def _source_manifest(source: dict[str, Any]) -> tuple[dict[str, Any], str]:
    if source.get("authorization_status") != "authorized" or not source.get("enabled"):
        raise WorkerError("Source is not enabled and authorized.")
    base = _https_url(str(source.get("base_url") or ""))
    adapter = source.get("adapter_key")
    if adapter != "galaxite_json_feed":
        raise WorkerError("Unsupported adapter. Use galaxite_json_feed for an authorized feed.")
    manifest_url = base.rstrip("/") + "/galaxite-feed.json"
    raw, mime = _request(manifest_url, {"Accept": "application/json"})
    if mime not in {"application/json", "text/json", ""}:
        raise WorkerError("Feed endpoint did not return JSON.")
    try:
        manifest = _validate_manifest(json.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkerError("Feed is not valid UTF-8 JSON.") from exc
    return manifest, urlparse(base).hostname or ""


def _discover_asura(supabase: Supabase, source: dict[str, Any], job: dict[str, Any]) -> None:
    """Import Asura through the same conservative identity matcher as Arabic sources."""
    if source.get("authorization_status") != "authorized" or not source.get("enabled"):
        raise WorkerError("Asura source is not enabled and authorized.")
    page = max(1, int((job.get("payload") or {}).get("page") or 1))
    max_pages = max(1, min(30, int(os.getenv("ASURA_BROWSE_PAGES", "22"))))
    browse_url = f"https://asurascans.com/browse/comics?page={page}"
    raw, _ = _request(browse_url, {"Accept": "text/html"}, max_bytes=4 * 1024 * 1024)
    listings = parse_listing(raw.decode("utf-8", "replace"), browse_url)
    initial_chapters = max(0, min(10, int(os.getenv("ASURA_INITIAL_CHAPTERS", "0"))))
    link_works = max(0, min(20, int(os.getenv("ASURA_INITIAL_WORKS_WITH_CHAPTERS", "0"))))
    LOG.info("Asura page %s: found %s works; importing complete chapter metadata.", page, len(listings))

    works, aliases_by_work = _load_work_identity_index(supabase)
    imported = 0
    for work_index, entry in enumerate(listings):
        external_work_id = str(entry["slug"])
        prior_link = supabase.rows(
            "site_work_source_links",
            "select=id,work_id,proposed_work_id,link_status,match_confidence,match_evidence"
            "&source_id=eq." + str(source["id"])
            + "&external_work_id=eq."
            + __import__("urllib.parse", fromlist=["quote"]).quote(external_work_id, safe="")
            + "&limit=1",
        )
        # Pending suggestions are re-evaluated against current metadata below.
        # A stale false-positive proposal must not block a genuinely new work forever.
        force_new_work = bool(prior_link and prior_link[0].get("link_status") == "rejected")

        detail_raw, _ = _request(
            entry["url"], {"Accept": "text/html"}, max_bytes=4 * 1024 * 1024
        )
        observed_at = datetime.now(timezone.utc)
        detail = parse_detail(
            detail_raw.decode("utf-8", "replace"),
            entry["url"],
            observed_at=observed_at,
        )
        title = (detail.get("title") or "").strip()
        if not title:
            title = re.sub(r"-7de80a82$", "", external_work_id, flags=re.I).replace("-", " ").title()
        if not title or re.fullmatch(r"\d+(?:\.\d+)?", title):
            continue

        chapters = detail.get("chapters") or []
        work_id = None
        match_result = None
        proposed_work_id = None
        if prior_link and prior_link[0].get("link_status") == "confirmed":
            work_id = prior_link[0].get("work_id")

        if not work_id and not force_new_work:
            matched = match_work_candidates(
                {
                    "title": title,
                    "type": detail.get("type") or "مانهوا",
                    "genres": detail.get("genres") or [],
                    "description": detail.get("description") or "",
                },
                works,
                aliases_by_work,
            )
            match_result = matched.get("match_result")
            if matched.get("decision") == "auto_link":
                work_id = matched.get("candidate_work_id")
            elif matched.get("decision") == "review":
                proposed_work_id = matched.get("candidate_work_id")

        source_metadata = {
            "adapter": "asura_scans",
            "cover_url": detail.get("cover_url"),
            "genres": detail.get("genres", []),
            "description": detail.get("description", ""),
            "type": detail.get("type") or "مانهوا",
        }
        if proposed_work_id:
            supabase.upsert("site_work_source_links", "source_id,external_work_id", {
                "source_id": source["id"],
                "external_work_id": external_work_id,
                "work_id": None,
                "proposed_work_id": proposed_work_id,
                "source_url": entry["url"],
                "source_title": title[:300],
                "source_metadata": source_metadata,
                "link_status": "pending_review",
                "match_confidence": (match_result or {}).get("score"),
                "match_evidence": match_result or {},
                "last_seen_at": datetime.now(timezone.utc).isoformat(),
            })
            continue

        if not work_id:
            new_work = {
                "title": title[:300],
                "type": detail.get("type") or "مانهوا",
                "genres": detail.get("genres") or [],
                "description": detail.get("description") or "",
                "cover_url": detail.get("cover_url"),
                "chapter_count": len(chapters),
                "rating": 0,
                "status": detail.get("status") or "مستمر",
                "sort_order": 0,
                "is_published": False,
            }
            created = supabase.insert("site_works", new_work)
            work_id = created["id"]
            works.append({"id": work_id, **new_work})

        normalized_alias = normalize_title(title)
        if normalized_alias:
            supabase.upsert("site_work_aliases", "work_id,source_id,normalized_alias", {
                "work_id": work_id,
                "source_id": source["id"],
                "alias": title[:300],
                "normalized_alias": normalized_alias,
                "alias_kind": "english",
            })

        if prior_link and prior_link[0].get("link_status") == "confirmed" and prior_link[0].get("work_id"):
            link_match_evidence = prior_link[0].get("match_evidence") or {
                "source_identity": "existing_confirmed_source_link"
            }
            link_match_confidence = prior_link[0].get("match_confidence") or 1
        elif force_new_work:
            link_match_evidence = {"owner_decision": "different_works"}
            link_match_confidence = 1
        elif match_result:
            link_match_evidence = match_result
            link_match_confidence = match_result.get("score") or 1
        else:
            link_match_evidence = {"source_identity": "new_source_work"}
            link_match_confidence = 1

        supabase.upsert("site_work_source_links", "source_id,external_work_id", {
            "source_id": source["id"],
            "external_work_id": external_work_id,
            "work_id": work_id,
            "proposed_work_id": None,
            "source_url": entry["url"],
            "source_title": title[:300],
            "source_metadata": source_metadata,
            "link_status": "confirmed",
            "match_confidence": link_match_confidence,
            "match_evidence": link_match_evidence,
            "last_seen_at": datetime.now(timezone.utc).isoformat(),
        })

        chapter_rows = []
        for chapter in chapters:
            row = {
                "work_id": work_id,
                "chapter_number": chapter["number"],
                "title": (chapter.get("title") or "")[:300] or None,
                "source_url": chapter.get("url"),
            }
            display_title = (chapter.get("display_title") or "").strip()
            source_published_at = chapter.get("source_published_at")
            if display_title:
                row["display_title"] = display_title[:300]
            if source_published_at:
                row["source_published_at"] = source_published_at
            chapter_rows.append(row)
        for offset in range(0, len(chapter_rows), 100):
            supabase.request(
                "POST",
                "/rest/v1/site_chapters?on_conflict=work_id,chapter_number",
                chapter_rows[offset:offset + 100],
                prefer="resolution=merge-duplicates,return=minimal",
            )

        latest_chapters = chapters[-initial_chapters:] if initial_chapters else []
        selected_for_links = (
            {item["number"] for item in latest_chapters}
            if initial_chapters and work_index < link_works else set()
        )
        for chapter in chapters:
            chapter_query = (
                f"select=id&work_id=eq.{work_id}"
                f"&chapter_number=eq.{chapter['number']}&limit=1"
            )
            found = supabase.rows("site_chapters", chapter_query)
            if not found:
                continue
            chapter_id = found[0]["id"]
            supabase.upsert("site_chapter_source_links", "chapter_id,source_id", {
                "chapter_id": chapter_id,
                "source_id": source["id"],
                "external_chapter_id": f"{external_work_id}:{chapter['number']}",
                "source_url": chapter["url"],
                "content_language": "en",
                "access_status": "unknown",
                "source_chapter_number": chapter["number"],
                "source_metadata": {"adapter": "asura_scans"},
            })
            if chapter["number"] not in selected_for_links:
                continue
            prior = supabase.rows(
                "site_ingestion_jobs",
                f"select=id&external_chapter_id=eq.{chapter_id}"
                "&job_type=eq.fetch_asura_chapter&status=in.(queued,running,completed)&limit=1",
            )
            if not prior:
                supabase.insert("site_ingestion_jobs", {
                    "source_id": source["id"],
                    "job_type": "fetch_asura_chapter",
                    "external_work_id": str(work_id),
                    "external_chapter_id": str(chapter_id),
                    "payload": {
                        "chapter_url": chapter["url"],
                        "source_host": "asurascans.com",
                        "allowed_image_hosts": ["cdn.asurascans.com"],
                    },
                })
        if chapters:
            _refresh_work_chapter_count(supabase, str(work_id))
        imported += 1

    LOG.info("Asura page %s: processed %s/%s works.", page, imported, len(listings))
    if listings and page < max_pages:
        pending = supabase.rows(
            "site_ingestion_jobs",
            f"select=id&source_id=eq.{source['id']}&job_type=eq.discover_works"
            "&status=in.(queued,running)&limit=2",
        )
        if len(pending) <= 1:
            supabase.insert("site_ingestion_jobs", {
                "source_id": source["id"],
                "job_type": "discover_works",
                "payload": {"page": page + 1, "trigger": "asura_pagination"},
            })
    supabase.update("site_ingestion_jobs", "id=eq." + job["id"], {
        "status": "completed",
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "last_error": None,
        "locked_at": None,
        "locked_by": None,
    })


def _fetch_asura_chapter(supabase: Supabase, source: dict[str, Any], job: dict[str, Any]) -> None:
    """Refresh public image URLs only. Never download or upload chapter images."""
    if source.get("authorization_status") != "authorized" or not source.get("enabled"):
        raise WorkerError("Asura source is no longer enabled and authorized.")
    payload = job.get("payload") or {}
    chapter_url = str(payload.get("chapter_url") or "")
    if urlparse(_https_url(chapter_url)).hostname != "asurascans.com":
        raise WorkerError("Chapter page must be on the configured Asura host.")
    raw, _ = _request(chapter_url, {"Accept": "text/html"}, max_bytes=8 * 1024 * 1024)
    page_urls = parse_chapter(raw.decode("utf-8", "replace"), chapter_url)
    chapter_id = job.get("external_chapter_id")
    if not chapter_id:
        raise WorkerError("Chapter job is missing its chapter ID.")
    source_link = supabase.rows(
        "site_chapter_source_links",
        "select=id&chapter_id=eq." + str(chapter_id)
        + "&source_id=eq." + str(source["id"]) + "&limit=1",
    )
    if not page_urls:
        if source_link:
            supabase.update(
                "site_chapter_source_links", "id=eq." + str(source_link[0]["id"]),
                {"access_status": "unavailable", "last_verified_at": datetime.now(timezone.utc).isoformat()},
            )
        _mark_job_completed(supabase, job["id"])
        LOG.info("Asura chapter %s has no publicly visible page images; skipped.", chapter_id)
        return
    if source_link:
        supabase.update(
            "site_chapter_source_links", "id=eq." + str(source_link[0]["id"]),
            {
                "access_status": "public",
                "content_language": "en",
                "source_metadata": {"adapter": "asura_scans", "page_count": len(page_urls)},
                "last_verified_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    # Replace only URL metadata. No image bytes are requested.
    supabase.request("DELETE", f"/rest/v1/site_chapter_pages?chapter_id=eq.{chapter_id}")
    for index, image_url in enumerate(page_urls, 1):
        supabase.insert("site_chapter_pages", {
            "chapter_id": chapter_id, "page_number": index, "image_url": image_url
        })
    # Page availability does not itself approve publication. The Owner must
    # review the source mapping and publish the chapter from the dashboard.
    supabase.update("site_ingestion_jobs", "id=eq." + job["id"], {
        "status": "completed", "completed_at": datetime.now(timezone.utc).isoformat(),
        "last_error": None, "locked_at": None, "locked_by": None,
    })



def _source_page_url(source: dict[str, Any], page: int) -> str:
    adapter = source.get("adapter_key")
    config = SOURCE_CONFIG.get(adapter)
    if not config:
        raise WorkerError("Unsupported Arabic source adapter.")
    base = str(source.get("base_url") or "").rstrip("/")
    parsed = urlparse(_https_url(base))
    if parsed.hostname not in {config["host"], "www." + config["host"]}:
        raise WorkerError("Source base URL does not match its adapter host.")
    path = config["listing_path"]
    if config.get("pagination") == "sitemap_chunks":
        return f"{base}{path}"
    return f"{base}{path}?page={max(1, page)}"


def _refresh_work_chapter_count(supabase: Supabase, work_id: str) -> None:
    rows = supabase.rows(
        "site_chapters",
        f"select=id&work_id=eq.{work_id}&limit=1000",
    )
    supabase.update(
        "site_works",
        "id=eq." + str(work_id),
        {"chapter_count": len(rows)},
    )


def _mark_job_completed(supabase: Supabase, job_id: str) -> None:
    supabase.update("site_ingestion_jobs", "id=eq." + job_id, {
        "status": "completed",
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "last_error": None,
        "locked_at": None,
        "locked_by": None,
    })


def _discover_arabic_source(
    supabase: Supabase, source: dict[str, Any], job: dict[str, Any]
) -> None:
    """Discover Team-X/Azora works and Arabic chapter metadata, never publish."""
    if source.get("authorization_status") != "authorized" or not source.get("enabled"):
        raise WorkerError("Arabic source is not enabled and authorized.")
    adapter = str(source.get("adapter_key") or "")
    config = SOURCE_CONFIG.get(adapter)
    if not config:
        raise WorkerError("Unsupported Arabic source adapter.")

    page = max(1, min(500, int((job.get("payload") or {}).get("page") or 1)))
    refresh_existing = os.getenv("ARABIC_REFRESH_EXISTING", "0") == "1"
    listing_url = _source_page_url(source, page)
    raw, _ = _request(
        listing_url,
        {"Accept": "text/html,application/xml,text/xml"},
        max_bytes=8 * 1024 * 1024,
    )
    all_listings = parse_arabic_listing(raw.decode("utf-8", "replace"), listing_url, adapter)
    sitemap_total_pages = None
    if config.get("pagination") == "sitemap_chunks":
        batch_size = max(1, min(100, int(config.get("batch_size", 20))))
        sitemap_total_pages = max(1, (len(all_listings) + batch_size - 1) // batch_size)
        start_index = (page - 1) * batch_size
        listings = all_listings[start_index:start_index + batch_size]
    else:
        listings = all_listings
    LOG.info(
        "%s page %s: processing %s of %s series.",
        config["key"], page, len(listings), len(all_listings),
    )

    works, aliases_by_work = _load_work_identity_index(supabase)
    imported = 0
    initial_chapters = max(0, min(5, int(os.getenv("ARABIC_INITIAL_CHAPTERS", "0"))))

    for entry in listings:
        external_work_id = str(entry["external_id"])
        prior_link = supabase.rows(
            "site_work_source_links",
            "select=id,work_id,proposed_work_id,link_status,match_confidence,match_evidence&source_id=eq."
            + str(source["id"]) + "&external_work_id=eq."
            + __import__("urllib.parse", fromlist=["quote"]).quote(external_work_id, safe="")
            + "&limit=1",
        )
        # Pending suggestions are re-evaluated after refreshing source metadata.
        # This lets stronger matching rules clear stale false-positive proposals.
        if (
            prior_link and prior_link[0].get("link_status") == "confirmed"
            and page > 1 and not refresh_existing
        ):
            supabase.update(
                "site_work_source_links",
                "id=eq." + str(prior_link[0]["id"]),
                {"last_seen_at": datetime.now(timezone.utc).isoformat()},
            )
            continue
        force_new_work = bool(prior_link and prior_link[0].get("link_status") == "rejected")

        try:
            detail_raw, _ = _request(
                entry["url"], {"Accept": "text/html"}, max_bytes=6 * 1024 * 1024
            )
            detail = parse_arabic_detail(
                detail_raw.decode("utf-8", "replace"), entry["url"], adapter
            )
        except WorkerError as exc:
            message = str(exc)
            if any(code in message for code in ("403", "404", "410")):
                LOG.warning("Skipping unavailable %s work %s: %s", adapter, external_work_id, message)
                continue
            raise
        except (ValueError, UnicodeError) as exc:
            LOG.warning("Skipping malformed %s work %s: %s", adapter, external_work_id, exc)
            continue
        title = str(detail.get("title") or entry["title"]).strip()[:300]
        if not title:
            continue

        work_id = None
        proposed_work_id = None
        match_result = None
        if prior_link and prior_link[0].get("link_status") == "confirmed":
            work_id = prior_link[0].get("work_id")
        if not work_id and not force_new_work:
            matched = match_work_candidates(
                {
                    "title": title,
                    "type": detail.get("type") or "مانهوا",
                    "genres": detail.get("genres") or [],
                    "description": detail.get("description") or "",
                },
                works,
                aliases_by_work,
            )
            match_result = matched.get("match_result")
            if matched.get("decision") == "auto_link":
                work_id = matched.get("candidate_work_id")
            elif matched.get("decision") == "review":
                proposed_work_id = matched.get("candidate_work_id")

        if proposed_work_id:
            link = {
                "source_id": source["id"],
                "external_work_id": external_work_id,
                "work_id": None,
                "proposed_work_id": proposed_work_id,
                "source_url": entry["url"],
                "source_title": title,
                "source_metadata": {
                    "description": detail.get("description", ""),
                    "cover_url": detail.get("cover_url"),
                    "genres": detail.get("genres", []),
                    "status": detail.get("status"),
                    "adapter": adapter,
                },
                "link_status": "pending_review",
                "match_confidence": (match_result or {}).get("score"),
                "match_evidence": match_result or {},
            }
            supabase.upsert("site_work_source_links", "source_id,external_work_id", link)
            continue

        if not work_id:
            created = supabase.insert("site_works", {
                "title": title,
                "type": detail.get("type") or "مانهوا",
                "genres": detail.get("genres") or [],
                "description": detail.get("description") or "",
                "cover_url": detail.get("cover_url"),
                "chapter_count": len(detail.get("chapters") or []),
                "rating": 0,
                "status": detail.get("status") or "مستمر",
                "sort_order": 0,
                "is_published": False,
            })
            work_id = created["id"]
            works.append({"id": work_id, "title": title, "type": detail.get("type") or "مانهوا", "genres": detail.get("genres") or [], "description": detail.get("description") or ""})

        link = {
            "source_id": source["id"],
            "external_work_id": external_work_id,
            "work_id": work_id,
            "proposed_work_id": None,
            "source_url": entry["url"],
            "source_title": title,
            "source_metadata": {
                "description": detail.get("description", ""),
                "cover_url": detail.get("cover_url"),
                "genres": detail.get("genres", []),
                "status": detail.get("status"),
                "adapter": adapter,
            },
            "link_status": "confirmed",
            "match_confidence": (
                prior_link[0].get("match_confidence") or 1
                if prior_link and prior_link[0].get("link_status") == "confirmed" and prior_link[0].get("work_id")
                else ((match_result or {}).get("score") or 1)
            ),
            "match_evidence": (
                prior_link[0].get("match_evidence") or {"source_identity": "existing_confirmed_source_link"}
                if prior_link and prior_link[0].get("link_status") == "confirmed" and prior_link[0].get("work_id")
                else ({"owner_decision": "different_works"} if force_new_work else (match_result or {"source_identity": "new_source_work"}))
            ),
        }
        supabase.upsert("site_work_source_links", "source_id,external_work_id", link)

        normalized = normalize_title(title)
        if normalized:
            supabase.upsert("site_work_aliases", "work_id,source_id,normalized_alias", {
                "work_id": work_id,
                "source_id": source["id"],
                "alias": title,
                "normalized_alias": normalized,
                "alias_kind": "arabic",
            })

        chapter_items = detail.get("chapters") or []
        for chapter in chapter_items:
            number = chapter["number"]
            chapter_query = (
                f"select=id,is_published&work_id=eq.{work_id}"
                f"&chapter_number=eq.{number}&limit=1"
            )
            found = supabase.rows("site_chapters", chapter_query)
            if found:
                chapter_id = found[0]["id"]
                if found[0].get("is_published") is True:
                    # Existing published metadata is retained; this source is
                    # added as another language/source option only.
                    pass
            else:
                created_chapter = supabase.insert("site_chapters", {
                    "work_id": work_id,
                    "chapter_number": number,
                    "title": chapter.get("title") or f"الفصل {number:g}",
                    "display_title": chapter.get("title") or f"الفصل {number:g}",
                    "source_url": chapter["url"],
                    "is_published": False,
                })
                chapter_id = created_chapter["id"]

            external_chapter_id = f"{external_work_id}:{chapter['external_id']}"
            existing_chapter_link = supabase.rows(
                "site_chapter_source_links",
                "select=id,access_status,source_metadata&chapter_id=eq." + str(chapter_id)
                + "&source_id=eq." + str(source["id"]) + "&limit=1",
            )
            source_link_fields = {
                "chapter_id": chapter_id,
                "source_id": source["id"],
                "external_chapter_id": external_chapter_id,
                "source_url": chapter["url"],
                "content_language": "ar",
                "source_chapter_number": number,
                "source_metadata": {
                    "adapter": adapter,
                    "source_title": chapter.get("title", ""),
                    "access_hint": chapter.get("access_hint"),
                },
            }
            if not existing_chapter_link:
                source_link_fields["access_status"] = (
                    "locked" if chapter.get("access_hint") == "locked" else "unknown"
                )
                supabase.upsert(
                    "site_chapter_source_links", "chapter_id,source_id", source_link_fields
                )
            else:
                supabase.update(
                    "site_chapter_source_links",
                    "id=eq." + str(existing_chapter_link[0]["id"]),
                    {
                        "source_url": chapter["url"],
                        "source_metadata": source_link_fields["source_metadata"],
                        **(
                            {"access_status": "locked"}
                            if chapter.get("access_hint") == "locked"
                            else (
                                {"access_status": "unknown"}
                                if (existing_chapter_link[0].get("source_metadata") or {}).get("access_hint") == "locked"
                                else {}
                            )
                        ),
                        "last_verified_at": datetime.now(timezone.utc).isoformat(),
                    },
                )

        if chapter_items:
            _refresh_work_chapter_count(supabase, str(work_id))
        if initial_chapters and chapter_items:
            for chapter in chapter_items[-initial_chapters:]:
                if chapter.get("access_hint") == "locked":
                    continue
                chapter_id_rows = supabase.rows(
                    "site_chapters",
                    f"select=id&work_id=eq.{work_id}&chapter_number=eq.{chapter['number']}&limit=1",
                )
                if not chapter_id_rows:
                    continue
                chapter_id = chapter_id_rows[0]["id"]
                prior_job = supabase.rows(
                    "site_ingestion_jobs",
                    "select=id&external_chapter_id=eq." + str(chapter_id)
                    + "&job_type=eq.fetch_chapter&status=in.(queued,running,completed)&limit=1",
                )
                if not prior_job:
                    supabase.insert("site_ingestion_jobs", {
                        "source_id": source["id"],
                        "job_type": "fetch_chapter",
                        "external_work_id": str(work_id),
                        "external_chapter_id": str(chapter_id),
                        "payload": {
                            "chapter_url": chapter["url"],
                            "adapter_key": adapter,
                            "external_chapter_id": f"{external_work_id}:{chapter['external_id']}",
                        },
                    })
        imported += 1

    LOG.info("%s page %s: processed %s/%s works.", config["key"], page, imported, len(listings))
    max_pages = max(
        1,
        min(
            int(config.get("max_pages", 150)),
            int(os.getenv("ARABIC_CATALOG_MAX_PAGES", "150")),
            sitemap_total_pages if sitemap_total_pages is not None else int(config.get("max_pages", 150)),
        ),
    )
    if listings and page < max_pages:
        pending = supabase.rows(
            "site_ingestion_jobs",
            "select=id&source_id=eq." + str(source["id"])
            + "&job_type=eq.discover_works&status=in.(queued,running)&limit=2",
        )
        if len(pending) <= 1:
            supabase.insert("site_ingestion_jobs", {
                "source_id": source["id"],
                "job_type": "discover_works",
                "payload": {"page": page + 1, "trigger": "catalog_pagination"},
            })
    _mark_job_completed(supabase, job["id"])

def _discover(supabase: Supabase, source: dict[str, Any], job: dict[str, Any]) -> None:
    if source.get("adapter_key") == "asura_scans":
        return _discover_asura(supabase, source, job)
    if source.get("adapter_key") in SOURCE_CONFIG:
        return _discover_arabic_source(supabase, source, job)
    manifest, _ = _source_manifest(source)
    for item in manifest["works"]:
        title = str(item["title"]).strip()[:300]
        existing = supabase.rows("site_works", "select=id&title=eq." + __import__("urllib.parse", fromlist=["quote"]).quote(title, safe="") + "&limit=1")
        fields = {
            "title": title,
            "type": item.get("type", "مانهوا"),
            "genres": item.get("genres", []) if isinstance(item.get("genres", []), list) else [],
            "description": str(item.get("description", ""))[:5000],
            "cover_url": item.get("cover_url"),
        }
        if existing:
            work_id = existing[0]["id"]
            supabase.update("site_works", "id=eq." + work_id, fields)
        else:
            fields["is_published"] = False
            work_id = supabase.insert("site_works", fields)["id"]
        for chapter in item.get("chapters", []):
            number = chapter["number"]
            query = f"select=id&work_id=eq.{work_id}&chapter_number=eq.{number}&limit=1"
            found = supabase.rows("site_chapters", query)
            chapter_fields = {"work_id": work_id, "chapter_number": number, "title": str(chapter.get("title", ""))[:300] or None, "is_published": False}
            if found:
                chapter_id = found[0]["id"]
            else:
                chapter_id = supabase.insert("site_chapters", chapter_fields)["id"]
            if chapter.get("pages"):
                prior = supabase.rows(
                    "site_ingestion_jobs",
                    f"select=id&external_chapter_id=eq.{chapter_id}&job_type=eq.fetch_chapter&status=in.(queued,running,completed)&limit=1",
                )
                if not prior:
                    payload = {"page_urls": chapter["pages"], "source_host": urlparse(source["base_url"]).hostname}
                    supabase.insert("site_ingestion_jobs", {
                        "source_id": source["id"], "job_type": "fetch_chapter",
                        "external_work_id": str(work_id), "external_chapter_id": str(chapter_id),
                        "payload": payload,
                    })
        if item.get("chapters"):
            _refresh_work_chapter_count(supabase, str(work_id))
    supabase.update("site_ingestion_jobs", "id=eq." + job["id"], {"status": "completed", "completed_at": datetime.now(timezone.utc).isoformat(), "last_error": None, "locked_at": None, "locked_by": None})


def _fetch_chapter(supabase: Supabase, source: dict[str, Any], job: dict[str, Any]) -> None:
    if source.get("authorization_status") != "authorized" or not source.get("enabled"):
        raise WorkerError("Source is no longer enabled and authorized.")
    payload = job.get("payload") or {}
    urls = payload.get("page_urls")
    adapter = payload.get("adapter_key")
    if adapter in SOURCE_CONFIG:
        config = SOURCE_CONFIG[adapter]
        chapter_url = str(payload.get("chapter_url") or "")
        if urlparse(_https_url(chapter_url)).hostname not in {config["host"], "www." + config["host"]}:
            raise WorkerError("Arabic chapter URL is outside the configured source host.")
        raw, _ = _request(chapter_url, {"Accept": "text/html"}, max_bytes=8 * 1024 * 1024)
        chapter_result = parse_arabic_chapter(raw.decode("utf-8", "replace"), chapter_url, adapter)
        chapter_id = str(job.get("external_chapter_id") or "")
        if not chapter_id:
            raise WorkerError("Arabic chapter job is missing its chapter ID.")

        source_link = supabase.rows(
            "site_chapter_source_links",
            "select=id,link_status&chapter_id=eq." + chapter_id
            + "&source_id=eq." + str(source["id"]) + "&limit=1",
        )
        if source_link:
            supabase.update(
                "site_chapter_source_links",
                "id=eq." + str(source_link[0]["id"]),
                {
                    "access_status": chapter_result["access_status"],
                    "content_language": "ar",
                    "source_metadata": {
                        "adapter": adapter,
                        "page_count": chapter_result["page_count"],
                        "verified_at": datetime.now(timezone.utc).isoformat(),
                    },
                    "last_verified_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        if chapter_result["access_status"] != "public" or not chapter_result["page_urls"]:
            _mark_job_completed(supabase, job["id"])
            LOG.info(
                "Skipped %s chapter %s: access=%s",
                adapter, chapter_id, chapter_result["access_status"],
            )
            return

        # The browser gateway serves these existing Arabic pages from the
        # authorized source host. Store only URL metadata here; never mirror
        # hundreds of MB of images into our own Storage bucket.
        page_rows = [
            {
                "chapter_id": chapter_id,
                "page_number": index,
                "image_url": page_url,
                "storage_path": None,
            }
            for index, page_url in enumerate(chapter_result["page_urls"], 1)
        ]
        for row in page_rows:
            supabase.upsert("site_chapter_pages", "chapter_id,page_number", row)

        processing = supabase.rows(
            "site_chapter_processing_jobs",
            "select=id&chapter_id=eq." + chapter_id + "&limit=1",
        )
        processing_fields = {
            "source_id": source["id"],
            "status": "ready",
            "total_pages": len(page_rows),
            "completed_pages": len(page_rows),
            "settings": {
                "content_mode": "verified_remote_arabic",
                "human_review_required": True,
                "auto_publish": False,
            },
        }
        if processing:
            supabase.update(
                "site_chapter_processing_jobs",
                "id=eq." + str(processing[0]["id"]),
                processing_fields,
            )
        else:
            supabase.insert(
                "site_chapter_processing_jobs",
                {"chapter_id": chapter_id, **processing_fields},
            )
        # A public Arabic chapter becomes visible only after the owner has
        # confirmed the source work identity and the canonical work is published.
        if source_link and source_link[0].get("link_status") == "confirmed":
            chapter_rows = supabase.rows(
                "site_chapters",
                "select=id,work_id& id=eq.".replace(" ", "") + chapter_id + "&limit=1",
            )
            if chapter_rows and chapter_rows[0].get("work_id"):
                canonical_work = supabase.rows(
                    "site_works",
                    "select=id,is_published&id=eq." + str(chapter_rows[0]["work_id"]) + "&limit=1",
                )
                if canonical_work and canonical_work[0].get("is_published") is True:
                    supabase.update(
                        "site_chapters",
                        "id=eq." + chapter_id,
                        {"is_published": True},
                    )

        _mark_job_completed(supabase, job["id"])
        LOG.info(
            "Registered %s remote Arabic pages for chapter %s without downloading image bytes.",
            len(page_rows), chapter_id,
        )
        return
    else:
        host = urlparse(str(source.get("base_url") or "")).hostname
        allowed_hosts = set(payload.get("allowed_image_hosts") or [host])
        if payload.get("source_host") != host:
            raise WorkerError("Chapter URLs do not match the configured source host.")
    if not isinstance(urls, list) or not urls or len(urls) > 200:
        raise WorkerError("Chapter job has no valid page_urls list.")
    chapter_id = job.get("external_chapter_id")
    if not chapter_id:
        raise WorkerError("Chapter job is missing its chapter ID.")
    bucket = os.getenv("SUPABASE_CHAPTERS_BUCKET", "galaxite-chapters")
    page_rows = []
    for index, page_url in enumerate(urls, 1):
        if urlparse(_https_url(str(page_url))).hostname not in allowed_hosts:
            raise WorkerError("Page URL host is not in the source adapter allowlist.")
        content, mime = _request(str(page_url), max_bytes=MAX_PAGE_BYTES)
        if mime not in ALLOWED_IMAGE_TYPES:
            raise WorkerError(f"Page {index} is not a supported image.")
        suffix = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/avif": "avif"}[mime]
        path = f"{chapter_id}/{index:03d}.{suffix}"
        supabase.upload(bucket, path, content, mime, upsert=True)
        page_rows.append({
            "chapter_id": chapter_id,
            "page_number": index,
            "storage_path": path,
            "image_url": None,
        })
    for row in page_rows:
        supabase.upsert("site_chapter_pages", "chapter_id,page_number", row)
    processing = supabase.rows("site_chapter_processing_jobs", f"select=id&chapter_id=eq.{chapter_id}&limit=1")
    fields = {"source_id": source["id"], "status": "ready", "total_pages": len(page_rows),
              "completed_pages": len(page_rows), "settings": {"human_review_required": True, "auto_publish": False}}
    if processing:
        supabase.update("site_chapter_processing_jobs", "id=eq." + processing[0]["id"], fields)
    else:
        supabase.insert("site_chapter_processing_jobs", {"chapter_id": chapter_id, **fields})
    supabase.update("site_ingestion_jobs", "id=eq." + job["id"], {"status": "completed", "completed_at": datetime.now(timezone.utc).isoformat(), "last_error": None, "locked_at": None, "locked_by": None})


def schedule_discovery(supabase: Supabase) -> None:
    """Queue periodic discovery once per enabled, authorized source."""
    sources = supabase.rows(
        "site_content_sources",
        "select=id,source_key,adapter_key,enabled,authorization_status,poll_interval_minutes&enabled=eq.true&authorization_status=eq.authorized&adapter_key=in.(galaxite_json_feed,asura_scans,teamx_html,azora)",
    )
    # Legacy databases can contain multiple source rows for the same adapter.
    # Keep all distinct JSON feeds, but schedule only one canonical row for
    # each built-in catalogue adapter to prevent duplicate imports.
    canonical_keys = {
        "asura_scans": "asura_scans",
        "teamx_html": "teamx",
        "azora": "azora",
    }
    selected = []
    builtins = {}
    for source in sources:
        adapter = source.get("adapter_key")
        if adapter == "galaxite_json_feed":
            selected.append(source)
            continue
        if adapter not in canonical_keys:
            continue
        current = builtins.get(adapter)
        if current is None or source.get("source_key") == canonical_keys[adapter]:
            builtins[adapter] = source
    selected.extend(builtins.values())
    now = datetime.now(timezone.utc)
    LOG.info("Enabled authorized ingestion sources: %s", [
        {"key": source.get("adapter_key"), "source_key": source.get("source_key"), "id": source.get("id")}
        for source in selected
    ])
    for source in selected:
        interval = max(5, min(1440, int(source.get("poll_interval_minutes") or 60)))
        cutoff = (now - timedelta(minutes=interval)).isoformat()
        query = urlencode({
            "select": "id",
            "source_id": f"eq.{source['id']}",
            "job_type": "eq.discover_works",
            "created_at": f"gte.{cutoff}",
            # A cancelled/needs_attention job must not suppress future polling.
            "status": "in.(queued,running,completed)",
            "limit": "1",
        })
        recent = supabase.rows("site_ingestion_jobs", query)
        if not recent:
            supabase.insert("site_ingestion_jobs", {
                "source_id": source["id"],
                "job_type": "discover_works",
                "payload": {"trigger": "scheduled_poll"},
            })


def process_one(supabase: Supabase, worker_id: str) -> bool:
    claimed = supabase.rpc("claim_site_ingestion_job", {"p_worker_id": worker_id})
    if not claimed:
        return False
    job = claimed[0]
    try:
        sources = supabase.rows("site_content_sources", f"select=*&id=eq.{job['source_id']}&limit=1")
        if not sources:
            raise WorkerError("Source record no longer exists.")
        source = sources[0]
        if job["job_type"] == "discover_works":
            _discover(supabase, source, job)
        elif job["job_type"] == "fetch_chapter":
            _fetch_chapter(supabase, source, job)
        elif job["job_type"] == "fetch_asura_chapter" and source.get("adapter_key") == "asura_scans":
            _fetch_asura_chapter(supabase, source, job)
        else:
            raise WorkerError(f"Job type {job['job_type']} is not implemented by this worker.")
    except Exception as exc:
        attempts = int(job.get("attempts") or 1)
        status = "needs_attention" if attempts >= 3 else "queued"
        retry_at = datetime.now(timezone.utc) + timedelta(minutes=min(60, 2 ** attempts))
        supabase.update("site_ingestion_jobs", "id=eq." + job["id"], {
            "status": status, "last_error": str(exc)[:2000], "locked_at": None, "locked_by": None,
            "run_after": retry_at.isoformat(),
        })
        LOG.exception("Job %s failed", job.get("id"))
    return True


def run_once() -> int:
    """Run a bounded batch for scheduled CI runners; never idle or loop forever."""
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    if not url.startswith("https://"):
        raise SystemExit("SUPABASE_URL must use HTTPS.")
    worker_id = os.getenv("WORKER_ID", f"galaxite-gha-{uuid.uuid4().hex[:10]}")
    max_jobs = max(1, min(30, int(os.getenv("MAX_JOBS_PER_RUN", "1"))))
    supabase = Supabase(url, key)
    LOG.info("Galaxite scheduled worker starting: %s (max_jobs=%s)", worker_id, max_jobs)
    schedule_discovery(supabase)
    processed = 0
    for _ in range(max_jobs):
        if not process_one(supabase, worker_id):
            break
        processed += 1
    LOG.info("Galaxite scheduled worker finished; claimed_jobs=%s", processed)
    return processed


def main() -> None:
    if os.getenv("RUN_ONCE", "false").lower() in {"1", "true", "yes"}:
        run_once()
        return

    # Local/manual continuous mode remains available for development only.
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    if not url.startswith("https://"):
        raise SystemExit("SUPABASE_URL must use HTTPS.")
    worker_id = os.getenv("WORKER_ID", f"galaxite-{uuid.uuid4().hex[:10]}")
    idle = max(2, int(os.getenv("POLL_SECONDS", "15")))
    supabase = Supabase(url, key)
    LOG.info("Galaxite ingestion worker started: %s", worker_id)
    last_schedule = 0.0
    while True:
        try:
            if time.monotonic() - last_schedule >= 30:
                schedule_discovery(supabase)
                last_schedule = time.monotonic()
            if not process_one(supabase, worker_id):
                time.sleep(idle)
        except KeyboardInterrupt:
            LOG.info("Worker stopping.")
            break
        except Exception:
            LOG.exception("Worker loop error")
            time.sleep(idle)


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    main()
