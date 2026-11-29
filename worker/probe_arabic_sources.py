"""Read-only live smoke probe for Team-X and Azora HTML adapters.

This script never reads Supabase secrets or writes to the database. It only
fetches public catalogue/detail HTML and inspects already-visible page images.
"""
from __future__ import annotations

from arabic_source_adapters import (
    SOURCE_CONFIG,
    parse_arabic_chapter,
    parse_arabic_detail,
    parse_arabic_listing,
)
from ingestion_worker import _request


SOURCES = {
    "teamx_html": "https://olympustaff.com",
    "azora": "https://azorafly.com",
}


def probe(adapter: str, base_url: str) -> None:
    config = SOURCE_CONFIG[adapter]
    listing_url = base_url.rstrip("/") + config["listing_path"] + "?page=1"
    html, _ = _request(listing_url, {"Accept": "text/html"}, max_bytes=5 * 1024 * 1024)
    works = parse_arabic_listing(html.decode("utf-8", "replace"), listing_url, adapter)
    print(f"{adapter}: page 1 -> {len(works)} series")
    if not works:
        raise RuntimeError(f"{adapter} returned no parseable series on page 1")

    public_chapter_found = False
    for entry in works[:3]:
        detail_html, _ = _request(
            entry["url"], {"Accept": "text/html"}, max_bytes=6 * 1024 * 1024
        )
        detail = parse_arabic_detail(
            detail_html.decode("utf-8", "replace"), entry["url"], adapter
        )
        chapters = detail.get("chapters") or []
        print(f"  {entry['title']}: {len(chapters)} chapter links")
        for chapter in reversed(chapters[-3:]):
            if chapter.get("access_hint") == "locked":
                print(f"    {chapter['title']}: locked hint")
                continue
            chapter_html, _ = _request(
                chapter["url"], {"Accept": "text/html"}, max_bytes=8 * 1024 * 1024
            )
            result = parse_arabic_chapter(
                chapter_html.decode("utf-8", "replace"), chapter["url"], adapter
            )
            print(f"    {chapter['title']}: {result['access_status']} ({result['page_count']} visible pages)")
            if result["access_status"] == "public":
                public_chapter_found = True
                break
        if public_chapter_found:
            break
    if not public_chapter_found:
        print(f"  WARNING: {adapter} had no public chapter image found in first 3 series.")

    page_two_url = base_url.rstrip("/") + config["listing_path"] + "?page=2"
    try:
        page_two_html, _ = _request(page_two_url, {"Accept": "text/html"}, max_bytes=5 * 1024 * 1024)
        page_two = parse_arabic_listing(
            page_two_html.decode("utf-8", "replace"), page_two_url, adapter
        )
        first_ids = {item["external_id"] for item in works}
        next_ids = {item["external_id"] for item in page_two}
        print(
            f"  page 2 -> {len(page_two)} series; "
            f"distinct from page 1: {bool(next_ids - first_ids)}"
        )
        if adapter == "teamx_html" and not (next_ids - first_ids):
            raise RuntimeError("Team-X page 2 did not return a distinct catalogue page.")
        if adapter == "azora" and not (next_ids - first_ids):
            print("  WARNING: Azora page 2 pagination needs a browser/API-specific adapter.")
    except Exception as exc:
        if adapter == "teamx_html":
            raise
        print(f"  WARNING: Azora page 2 could not be verified: {exc}")


if __name__ == "__main__":
    for source_adapter, url in SOURCES.items():
        try:
            probe(source_adapter, url)
        except Exception as exc:
            print(f"WARNING: {source_adapter} probe failed: {exc}")
            if source_adapter == "teamx_html":
                raise
