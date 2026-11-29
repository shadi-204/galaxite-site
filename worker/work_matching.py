"""Conservative cross-source comic matching.

Exact normalized titles and previously confirmed aliases may be linked
automatically. Fuzzy title, genre, description, or cover evidence is only a
candidate for human review; it never merges works by itself.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any


_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE = re.compile(r"\s+")


def normalize_title(value: str) -> str:
    """Normalize spelling/formatting without translating or changing meaning."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = _ARABIC_MARKS.sub("", text).replace("\u0640", "")
    text = text.translate(str.maketrans({
        "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
        "ى": "ي", "ئ": "ي", "ؤ": "و",
    }))
    text = _NON_WORD.sub(" ", text)
    return _SPACE.sub(" ", text).strip()


def _tokens(value: str) -> set[str]:
    return {part for part in normalize_title(value).split() if len(part) > 1}


def _token_similarity(left: str, right: str) -> float:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _same_script_family(left: str, right: str) -> bool:
    def family(value: str) -> str:
        arabic = sum("\u0600" <= char <= "\u06ff" for char in value)
        latin = sum(("a" <= char.lower() <= "z") for char in value)
        if arabic and not latin:
            return "arabic"
        if latin and not arabic:
            return "latin"
        return "mixed"
    return family(left) == family(right) and family(left) != "mixed"


def _genre_similarity(left: list[str], right: list[str]) -> float:
    a = {normalize_title(item) for item in left if normalize_title(item)}
    b = {normalize_title(item) for item in right if normalize_title(item)}
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _cover_similarity(left_hash: str | None, right_hash: str | None) -> float | None:
    if not left_hash or not right_hash:
        return None
    a, b = left_hash.strip().lower(), right_hash.strip().lower()
    if len(a) != len(b) or not re.fullmatch(r"[0-9a-f]+", a):
        return None
    if not re.fullmatch(r"[0-9a-f]+", b):
        return None
    bits = len(a) * 4
    distance = sum((int(x, 16) ^ int(y, 16)).bit_count() for x, y in zip(a, b))
    return max(0.0, 1.0 - distance / bits)


def compare_work(
    source: dict[str, Any],
    candidate: dict[str, Any],
    confirmed_aliases: list[str] | None = None,
) -> dict[str, Any]:
    """Return a score and safe action: auto_link, review, or separate."""
    source_title = str(source.get("title") or "")
    candidate_title = str(candidate.get("title") or "")
    source_norm = normalize_title(source_title)
    candidate_norm = normalize_title(candidate_title)
    aliases = {normalize_title(item) for item in (confirmed_aliases or [])}
    aliases.discard("")

    if source_norm and source_norm == candidate_norm:
        return {"score": 1.0, "decision": "auto_link", "evidence": ["normalized_title_exact"]}
    if source_norm and source_norm in aliases:
        return {"score": 0.99, "decision": "auto_link", "evidence": ["confirmed_alias_exact"]}

    title_ratio = SequenceMatcher(None, source_norm, candidate_norm).ratio() if source_norm and candidate_norm else 0.0
    token_ratio = _token_similarity(source_title, candidate_title)
    title_score = max(title_ratio, token_ratio)
    genres_score = _genre_similarity(source.get("genres") or [], candidate.get("genres") or [])
    cover_score = _cover_similarity(source.get("cover_hash"), candidate.get("cover_hash"))
    description_score = None
    source_desc = str(source.get("description") or "")
    candidate_desc = str(candidate.get("description") or "")
    if source_desc and candidate_desc and _same_script_family(source_desc, candidate_desc):
        description_score = SequenceMatcher(
            None, normalize_title(source_desc)[:4000], normalize_title(candidate_desc)[:4000]
        ).ratio()

    components = [("title", title_score, 0.55), ("genres", genres_score, 0.10)]
    if cover_score is not None:
        components.append(("cover", cover_score, 0.25))
    if description_score is not None:
        components.append(("description_same_language", description_score, 0.10))
    weight_total = sum(weight for _, _, weight in components)
    score = sum(value * weight for _, value, weight in components) / weight_total
    evidence = [name for name, value, _ in components if value >= 0.55]

    # A fuzzy title plus at least one independent signal is review-worthy.
    # Cover-only or genre-only similarity is intentionally insufficient.
    independent = (
        (cover_score is not None and cover_score >= 0.82)
        or (description_score is not None and description_score >= 0.55)
        or genres_score >= 0.60
    )
    if title_score >= 0.35 and independent:
        decision = "review"
    else:
        decision = "separate"
    return {
        "score": round(score, 4),
        "decision": decision,
        "evidence": evidence,
        "signals": {
            "title": round(title_score, 4),
            "genres": round(genres_score, 4),
            "cover": None if cover_score is None else round(cover_score, 4),
            "description_same_language": None if description_score is None else round(description_score, 4),
        },
    }
