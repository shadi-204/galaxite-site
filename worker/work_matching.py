"""Conservative cross-source comic matching.

Only owner-approved/curated aliases or an exact title corroborated by strong
independent metadata can be linked automatically. Other plausible matches
are held for review; title similarity alone never merges works.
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
        latin = sum("a" <= char.lower() <= "z" for char in value)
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
    """Return a conservative match decision: auto_link, review, or separate."""
    source_title = str(source.get("title") or "")
    candidate_title = str(candidate.get("title") or "")
    source_norm = normalize_title(source_title)
    candidate_norm = normalize_title(candidate_title)
    aliases = {normalize_title(item) for item in (confirmed_aliases or [])}
    aliases.discard("")

    if source_norm and source_norm in aliases:
        return {
            "score": 0.99,
            "decision": "auto_link",
            "evidence": ["owner_confirmed_alias_exact"],
        }

    exact_title = bool(source_norm and source_norm == candidate_norm)
    source_type = normalize_title(str(source.get("type") or ""))
    candidate_type = normalize_title(str(candidate.get("type") or ""))
    type_mismatch = bool(source_type and candidate_type and source_type != candidate_type)

    title_ratio = SequenceMatcher(None, source_norm, candidate_norm).ratio() if source_norm and candidate_norm else 0.0
    token_ratio = _token_similarity(source_title, candidate_title)
    title_score = 1.0 if exact_title else max(title_ratio, token_ratio)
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
    if exact_title:
        evidence.append("normalized_title_exact")
    if type_mismatch:
        evidence.append("type_mismatch")

    # Exact names become review candidates unless independent metadata
    # corroborates identity. A matching name alone is not proof.
    if exact_title and not type_mismatch and (
        (cover_score is not None and cover_score >= 0.95)
        or (description_score is not None and description_score >= 0.82)
    ):
        decision = "auto_link"
        evidence.append("independent_metadata_corroboration")
    elif exact_title:
        decision = "review"
    else:
        independent = (
            (cover_score is not None and cover_score >= 0.82)
            or (description_score is not None and description_score >= 0.55)
            # Broad genres are not a reliable match signal by themselves.
            or (title_score >= 0.75 and genres_score >= 0.60)
        )
        decision = "review" if title_score >= 0.35 and independent else "separate"

    if type_mismatch and not exact_title:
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
            "type_mismatch": type_mismatch,
        },
    }


def match_work_candidates(
    source: dict[str, Any],
    candidates: list[dict[str, Any]],
    aliases_by_work: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Pick one safe candidate or return a review suggestion without merging."""
    aliases_by_work = aliases_by_work or {}
    auto_matches: list[tuple[float, str, dict[str, Any]]] = []
    review_matches: list[tuple[float, str, dict[str, Any]]] = []

    for candidate in candidates:
        candidate_id = str(candidate.get("id") or "")
        if not candidate_id:
            continue
        result = compare_work(
            source,
            candidate,
            confirmed_aliases=aliases_by_work.get(candidate_id, []),
        )
        item = (float(result.get("score") or 0), candidate_id, result)
        if result.get("decision") == "auto_link":
            auto_matches.append(item)
        elif result.get("decision") == "review":
            review_matches.append(item)

    auto_matches.sort(key=lambda item: (-item[0], item[1]))
    review_matches.sort(key=lambda item: (-item[0], item[1]))

    if len(auto_matches) == 1:
        _, candidate_id, result = auto_matches[0]
        return {"decision": "auto_link", "candidate_work_id": candidate_id, "match_result": result}

    if len(auto_matches) > 1:
        _, candidate_id, result = auto_matches[0]
        result = {
            **result,
            "decision": "review",
            "evidence": list(result.get("evidence") or []) + ["multiple_auto_link_candidates"],
            "candidate_work_ids": [item[1] for item in auto_matches],
        }
        return {"decision": "review", "candidate_work_id": candidate_id, "match_result": result}

    if review_matches:
        score, candidate_id, result = review_matches[0]
        close_candidates = [
            item[1] for item in review_matches
            if item[0] >= score - 0.05
        ]
        if len(close_candidates) > 1:
            result = {
                **result,
                "candidate_work_ids": close_candidates,
                "evidence": list(result.get("evidence") or []) + ["multiple_close_candidates"],
            }
        return {"decision": "review", "candidate_work_id": candidate_id, "match_result": result}

    return {"decision": "separate", "candidate_work_id": None, "match_result": None}
