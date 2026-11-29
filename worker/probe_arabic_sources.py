"""Read-only live smoke probe for Team-X and Azora HTML adapters.

This script never reads Supabase secrets or writes to the database. It only
fetches public catalogue/detail HTML and inspects already-visible page images.
"""
from __future__ import annotations

from urllib.parse import urlparse
from urllib.request import Request, urlopen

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
    listing_url = base_url.rstrip("/") + config["listing_path"]
    if config.get("pagination") != "sitemap_chunks":
        listing_url += "?page=1"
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
        sample_chapters = chapters[:3] + list(reversed(chapters[-3:]))
        seen_chapters = set()
        for chapter in sample_chapters:
            if chapter["external_id"] in seen_chapters:
                continue
            seen_chapters.add(chapter["external_id"])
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
                if result.get("page_urls"):
                    try:
                        request = Request(
                            result["page_urls"][0],
                            headers={
                                "Accept": "image/avif,image/webp,image/png,image/jpeg",
                                "Referer": chapter["url"],
                                "User-Agent": "Mozilla/5.0 (compatible; GalaxiteProbe/1.0)",
                            },
                        )
                        with urlopen(request, timeout=20) as response:
                            image_bytes = response.read(3 * 1024 * 1024 + 1)
                            image_type = response.headers.get_content_type()
                            final_host = urlparse(response.geturl()).hostname or ""
                        if not image_type.startswith("image/") or not image_bytes:
                            raise RuntimeError("sample image response was not an image")
                        print(
                            "      first image fetch: "
                            + image_type
                            + " ("
                            + str(len(image_bytes))
                            + " bytes, final host "
                            + final_host
                            + ")"
                        )
                    except Exception as exc:
                        print("      WARNING: sample image fetch failed: " + str(exc))
                break
        if public_chapter_found:
            break
    if adapter == "azora":
        known_samples = [item for item in works if "travesti" in item["title"].casefold()]
        for sample in known_samples[:1]:
            detail_html, _ = _request(
                sample["url"], {"Accept": "text/html"}, max_bytes=6 * 1024 * 1024
            )
            detail = parse_arabic_detail(
                detail_html.decode("utf-8", "replace"), sample["url"], adapter
            )
            chapter_36 = next(
                (item for item in detail.get("chapters", []) if item["number"] == 36),
                None,
            )
            if chapter_36:
                chapter_html, _ = _request(
                    chapter_36["url"], {"Accept": "text/html"}, max_bytes=8 * 1024 * 1024
                )
                result = parse_arabic_chapter(
                    chapter_html.decode("utf-8", "replace"), chapter_36["url"], adapter
                )
                print(
                    "  Azora known sample chapter 36: "
                    + result["access_status"]
                    + " ("
                    + str(result["page_count"])
                    + " public pages)"
                )
                if result["access_status"] == "public":
                    public_chapter_found = True

    if not public_chapter_found:
        print(f"  WARNING: {adapter} had no public chapter image found in sampled works.")

    if config.get("pagination") == "sitemap_chunks":
        print(
            f"  Azora catalogue uses {len(works)} sitemap entries in "
            f"{(len(works) + int(config.get('batch_size', 20)) - 1) // int(config.get('batch_size', 20))} bounded batches."
        )
    else:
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
