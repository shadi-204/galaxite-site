"""Public Arabic catalogue adapters for Team-X and Azora.

No login, cookies, paid-chapter unlock, or access-control bypass is implemented.
"""
from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse
import re


SOURCE_CONFIG = {
    "teamx_html": {
        "key": "teamx",
        "host": "olympustaff.com",
        "image_hosts": {"cdn.olympustaff.com"},
        "cover_hosts": {"cdn.olympustaff.com"},
        "series_path": re.compile(r"^/series/([a-z0-9-]+)$", re.I),
        "chapter_path": re.compile(r"^/series/([a-z0-9-]+)/(\d+(?:\.\d+)?)$", re.I),
        "listing_path": "/series",
    },
    "azora": {
        "key": "azora",
        "host": "azorafly.com",
        "image_hosts": {"storage.azorafly.com"},
        "cover_hosts": {"storage.azorafly.com", "azorafly.com"},
        "series_path": re.compile(r"^/series/([A-Za-z0-9._~!$&'()*+,;=%:@-]+)/?$", re.I),
        "chapter_path": re.compile(r"^/series/([A-Za-z0-9._~!$&'()*+,;=%:@-]+)/chapter-(\d+(?:\.\d+)?)/?$", re.I),
        "listing_path": "/series-sitemap.xml",
        "pagination": "sitemap_chunks",
        "batch_size": 10,
        "max_pages": 200,
    },
}


class _Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.anchors = []
        self.images = []
        self.text = []
        self.headings = []
        self._anchor = None
        self._heading = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        tag = tag.lower()
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key and attrs.get("content"):
                self.meta[key] = attrs["content"].strip()
        elif tag == "a":
            self._anchor = {
                "href": attrs.get("href", ""),
                "text": [],
                "title": attrs.get("title", ""),
            }
        elif tag in {"h1", "h2"}:
            self._heading = {"tag": tag, "text": []}
        elif tag == "img":
            src = next((attrs.get(k) for k in (
                "src", "data-src", "data-original", "data-lazy-src"
            ) if attrs.get(k)), "")
            if src:
                self.images.append({
                    "src": src.strip(),
                    "alt": attrs.get("alt", "").strip(),
                    "class": attrs.get("class", "").strip(),
                })
            srcset = attrs.get("srcset") or attrs.get("data-srcset") or ""
            for item in srcset.split(","):
                candidate = item.strip().split(" ")[0]
                if candidate:
                    self.images.append({
                        "src": candidate,
                        "alt": attrs.get("alt", "").strip(),
                        "class": attrs.get("class", "").strip(),
                    })

    def handle_data(self, data):
        value = re.sub(r"\s+", " ", data).strip()
        if not value:
            return
        self.text.append(value)
        if self._anchor is not None:
            self._anchor["text"].append(value)
        if self._heading is not None:
            self._heading["text"].append(value)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "a" and self._anchor is not None:
            self._anchor["text"] = " ".join(self._anchor["text"]).strip()
            self.anchors.append(self._anchor)
            self._anchor = None
        elif tag in {"h1", "h2"} and self._heading is not None:
            self._heading["text"] = " ".join(self._heading["text"]).strip()
            self.headings.append(self._heading)
            self._heading = None


def _document(html: str) -> _Document:
    parser = _Document()
    parser.feed(html or "")
    return parser


def _safe_source_slug(value: str) -> bool:
    decoded = unquote(str(value or ""))
    return bool(
        decoded
        and decoded not in {".", ".."}
        and not any(char in decoded for char in ("/", "\\", "?", "#"))
        and not any(ord(char) < 32 or ord(char) == 127 for char in decoded)
    )


def _clean_title(value: str) -> str:
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    value = re.sub(r"\s*[|–—-]\s*(?:Team-X|Teamx|Azora Manga|AZORA MANGA).*$", "", value, flags=re.I)
    value = re.sub(r"\s+(?:مانجا مترجمة|مانهوا|مانجا)\s*$", "", value, flags=re.I)
    value = re.sub(r"^(?:مستمرة|مكتمل|مكتملة|متروك|متوقفة|قادم قريبًا)\s+", "", value, flags=re.I)
    value = re.sub(r"^(?:مانها صيني|مانها كوري|مانها ياباني|مانهوا كورية|مانهوا كوري|مانجا صينية|مانجا)\s+", "", value, flags=re.I)
    return value.strip(" -|–—")


def _absolute_page_url(page_url: str, href: str, expected_host: str) -> str | None:
    absolute = urljoin(page_url, str(href or ""))
    parsed = urlparse(absolute)
    if parsed.scheme != "https" or parsed.hostname not in {expected_host, "www." + expected_host}:
        return None
    return absolute


def parse_arabic_listing(html: str, page_url: str, adapter_key: str) -> list[dict]:
    config = SOURCE_CONFIG.get(adapter_key)
    if not config:
        raise ValueError(f"Unsupported Arabic source adapter: {adapter_key}")
    if adapter_key == "azora" and re.search(r"<urlset\b", html, re.I):
        # XML parsing handles sitemap namespaces and escaped titles/slugs
        # (apostrophes, punctuation and percent-encoded characters).
        import xml.etree.ElementTree as ET

        try:
            root = ET.fromstring(html)
        except ET.ParseError as exc:
            raise ValueError("Azora sitemap XML is malformed.") from exc
        sitemap_items = []
        seen_slugs = set()
        for element in root.iter():
            if element.tag.rsplit("}", 1)[-1].casefold() != "loc":
                continue
            absolute = str(element.text or "").strip()
            parsed = urlparse(absolute)
            slug_match = config["series_path"].fullmatch(parsed.path)
            if (
                parsed.scheme != "https"
                or parsed.hostname != "azorafly.com"
                or parsed.username or parsed.password or parsed.port
                or parsed.query or parsed.fragment
                or not slug_match
            ):
                continue
            slug = slug_match.group(1)
            if not _safe_source_slug(slug):
                continue
            identity = slug.casefold()
            if identity in seen_slugs:
                continue
            seen_slugs.add(identity)
            sitemap_items.append({
                "external_id": slug,
                "title": unquote(slug).replace("-", " ").strip(),
                "url": absolute,
            })
        return sitemap_items
    parser = _document(html)
    found, seen = [], set()
    for anchor in parser.anchors:
        absolute = _absolute_page_url(page_url, anchor["href"], config["host"])
        if not absolute:
            continue
        path = urlparse(absolute).path.rstrip("/")
        match = config["series_path"].match(path)
        if not match:
            continue
        external_id = match.group(1)
        if adapter_key == "azora" and not _safe_source_slug(external_id):
            continue
        if external_id in seen:
            continue
        title = _clean_title(anchor["text"] or anchor.get("title") or "")
        if not title:
            continue
        seen.add(external_id)
        found.append({
            "external_id": external_id,
            "url": absolute,
            "title": title[:300],
        })
    return found


def parse_arabic_detail(html: str, page_url: str, adapter_key: str) -> dict:
    config = SOURCE_CONFIG.get(adapter_key)
    if not config:
        raise ValueError(f"Unsupported Arabic source adapter: {adapter_key}")
    parser = _document(html)
    parsed_url = urlparse(page_url)
    series_match = config["series_path"].match(parsed_url.path.rstrip("/"))
    if parsed_url.scheme != "https" or parsed_url.hostname not in {
        config["host"], "www." + config["host"]
    } or not series_match:
        raise ValueError("Series detail URL is outside the configured source host/path.")
    if adapter_key == "azora" and not _safe_source_slug(series_match.group(1)):
        raise ValueError("Azora series slug is not safe.")

    title = _clean_title(parser.meta.get("og:title") or parser.meta.get("twitter:title") or "")
    if not title:
        title = next((item["text"] for item in parser.headings if item["tag"] == "h1"), "")
        title = _clean_title(title)
    if not title:
        title = series_match.group(1).replace("-", " ").title()

    description = (
        parser.meta.get("og:description")
        or parser.meta.get("description")
        or ""
    )[:5000]

    cover = parser.meta.get("og:image") or parser.meta.get("twitter:image") or ""
    if not cover:
        for image in parser.images:
            absolute = urljoin(page_url, image["src"])
            host = urlparse(absolute).hostname
            if urlparse(absolute).scheme == "https" and host in config.get("cover_hosts", config["image_hosts"]):
                cover = absolute
                break
    elif cover:
        cover = urljoin(page_url, cover)
        cover_host = urlparse(cover).hostname
        if urlparse(cover).scheme != "https" or cover_host not in config.get("cover_hosts", config["image_hosts"]):
            cover = ""

    page_text = " ".join(parser.text)
    status_match = re.search(
        r"\b(?:Status|الحالة)\s*[:：]?\s*(ongoing|completed|hiatus|dropped|مستمرة|مستمر|مكتمل|مكتملة|متوقف|متوقفة|متروك)",
        page_text,
        re.I,
    )
    status_map = {
        "ongoing": "مستمر", "مستمرة": "مستمر", "مستمر": "مستمر",
        "completed": "مكتمل", "مكتمل": "مكتمل", "مكتملة": "مكتمل",
        "hiatus": "متوقف", "متوقف": "متوقف", "متوقفة": "متوقف",
        "dropped": "دروب", "متروك": "دروب",
    }
    status = status_map.get(status_match.group(1).lower(), "مستمر") if status_match else "مستمر"

    type_match = re.search(r"(مانها صيني|مانهوا|مانجا|مانها كوري|مانها ياباني)", page_text, re.I)
    work_type = "مانجا" if type_match and "ياباني" in type_match.group(1) else "مانهوا"

    genres = []
    for anchor in parser.anchors:
        label = anchor["text"].strip()
        if label and len(label) <= 40 and label not in genres:
            if re.search(r"(أكشن|اثارة|إثارة|خيال|رومانسي|دراما|كوميدي|فانتازيا|مغامرات|شوجو|رعب|غموض|فنون قتالية|قوة خارقة)", label, re.I):
                genres.append(label)

    chapters = {}
    for anchor in parser.anchors:
        absolute = _absolute_page_url(page_url, anchor["href"], config["host"])
        if not absolute:
            continue
        match = config["chapter_path"].match(urlparse(absolute).path.rstrip("/"))
        if not match or match.group(1).casefold() != series_match.group(1).casefold():
            continue
        number = float(match.group(2))
        external_chapter_id = urlparse(absolute).path.rstrip("/").split("/")[-1]
        label = _clean_title(anchor["text"] or anchor.get("title") or "")
        chapters[number] = {
            "number": number,
            "external_id": external_chapter_id,
            "title": (label or f"الفصل {match.group(2)}")[:300],
            "url": absolute,
            "access_hint": "locked" if (
                re.search(r"(?:مدفوع|مقفل|paid|locked)", label, re.I)
                and not re.search(r"(?:غير\s+مدفوع|مجاني|\bfree\b)", label, re.I)
            ) else None,
        }

    return {
        "external_id": series_match.group(1),
        "title": title[:300],
        "description": description,
        "cover_url": cover or None,
        "type": work_type,
        "status": status,
        "genres": genres[:30],
        "chapters": sorted(chapters.values(), key=lambda item: item["number"]),
    }


def parse_arabic_chapter(html: str, page_url: str, adapter_key: str) -> dict:
    config = SOURCE_CONFIG.get(adapter_key)
    if not config:
        raise ValueError(f"Unsupported Arabic source adapter: {adapter_key}")
    parsed = urlparse(page_url)
    if parsed.scheme != "https" or parsed.hostname not in {
        config["host"], "www." + config["host"]
    }:
        raise ValueError("Chapter URL is outside the configured source host.")

    chapter_match = config["chapter_path"].fullmatch(parsed.path.rstrip("/"))
    if not chapter_match:
        raise ValueError("Chapter URL path does not match the configured source adapter.")
    source_slug = chapter_match.group(1)
    if adapter_key == "azora" and not _safe_source_slug(source_slug):
        raise ValueError("Azora chapter slug is not safe.")

    if adapter_key == "teamx_html":
        chapter_number = re.escape(chapter_match.group(2))
        image_path_pattern = re.compile(
            rf"^/uploads/manga_[a-z0-9_-]+/{chapter_number}/[^/]+\.(?:avif|webp|png|jpe?g)$",
            re.I,
        )
    else:
        image_path_pattern = re.compile(
            rf"^/upload/series/{re.escape(source_slug)}/[^/]+/page-\d+[^/]*\.(?:avif|webp|png|jpe?g)$",
            re.I,
        )

    parser = _document(html)
    urls, seen = [], set()
    for image in parser.images:
        absolute = urljoin(page_url, image["src"])
        image_url = urlparse(absolute)
        if (
            image_url.scheme != "https"
            or image_url.hostname not in config["image_hosts"]
            or image_url.username or image_url.password
            or image_url.port not in (None, 443)
            or not image_path_pattern.fullmatch(image_url.path)
        ):
            continue
        if absolute not in seen:
            seen.add(absolute)
            urls.append(absolute)

    body_text = " ".join(parser.text).casefold()
    locked_markers = (
        "فصل مقفل", "كوميك مدفوع", "فصل مدفوع",
        "يرجى تسجيل الدخول لفتح الفصول", "locked chapter", "paid chapter",
    )
    # Team-X may include a generic hidden purchase dialog on free chapters.
    # Azora paid markers are stricter: preview images do not make a paid chapter public.
    azora_paid_marker = (
        adapter_key == "azora"
        and re.search(
            r"(?:فصل\s+مدفوع|مدفوع\s+بالكامل|\bمدفوع\b|فصل\s+مقفل|\bpaid\s+chapter\b)",
            body_text,
            re.I,
        )
        and not re.search(r"(?:غير\s+مدفوع|مجاني|\bfree\b)", body_text, re.I)
    )
    if azora_paid_marker:
        access = "locked"
    elif urls:
        access = "public"
    elif any(marker in body_text for marker in locked_markers):
        access = "locked"
    else:
        access = "unavailable"

    public_urls = urls[:200] if access == "public" else []
    return {
        "page_urls": public_urls,
        "access_status": access,
        "content_language": "ar",
        "page_count": len(public_urls),
    }
