"""Conservative cross-source comic matching.

Confirmed aliases or high-confidence multilingual metadata combinations can
be linked automatically. Ambiguous candidates are held for owner review.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any


_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE = re.compile(r"\s+")

# Bilingual plot concepts provide a cautious fallback for Arabic/English
# descriptions. Covers are deliberately not identity evidence because sources
# may replace them or use AI-generated artwork.
_CONCEPT_GROUPS = {
    "hunter": ("hunter", "hunters", "صياد", "الصياد", "الصيادين"),
    "dungeon": ("dungeon", "dungeons", "زنزانة", "الزنزانات", "بوابة", "بوابات"),
    "tower": ("tower", "البرج", "برج", "الأبراج"),
    "regression": ("regression", "regressor", "regressed", "عاد بالزمن", "رجع بالزمن", "العائد", "العودة بالزمن"),
    "reincarnation": ("reincarnation", "reincarnated", "reborn", "تناسخ", "تجسد من جديد", "ولد من جديد"),
    "revenge": ("revenge", "vengeance", "انتقام", "ينتقم", "الثأر"),
    "system": ("system", "واجهة النظام", "النظام", "نظام", "نظاما"),
    "game": ("game", "لعبة", "اللعبة", "ألعاب"),
    "level": ("level", "levels", "مستوى", "مستواه", "مستويات", "ترقية"),
    "monster": ("monster", "monsters", "وحش", "وحوش", "الوحوش"),
    "demon": ("demon", "demons", "شيطان", "شياطين", "الشياطين"),
    "dragon": ("dragon", "dragons", "تنين", "تنانين", "التنانين"),
    "sword": ("sword", "swordsman", "swords", "سيف", "السيف", "سياف"),
    "magic": ("magic", "magical", "سحر", "ساحر", "سحري", "السحر"),
    "academy": ("academy", "school", "أكاديمية", "الأكاديمية", "مدرسة"),
    "martial_arts": ("martial arts", "murim", "فنون قتالية", "موريم"),
    "cultivation": ("cultivation", "cultivator", "زراعة", "المزارع"),
    "kingdom": ("kingdom", "empire", "مملكة", "المملكة", "إمبراطورية"),
    "emperor": ("emperor", "empress", "إمبراطور", "الإمبراطور", "إمبراطورة"),
    "prince": ("prince", "princess", "أمير", "الأمير", "أميرة", "الأميرة"),
    "noble": ("noble", "nobility", "aristocrat", "نبيل", "نبلاء", "أرستقراطي"),
    "family": ("family", "عائلة", "أسرة", "العائلة"),
    "father": ("father", "أب", "الأب", "والد"),
    "brother": ("brother", "أخ", "الأخ", "شقيق"),
    "guild": ("guild", "نقابة", "النقابة", "اتحاد"),
    "awakening": ("awakening", "awakened", "استيقاظ", "استيقظ", "صحوة"),
    "ability": ("ability", "skill", "power", "قدرة", "مهارة", "قوة"),
    "prophecy": ("prophecy", "prophet", "نبوءة", "نبؤة", "نبوءات"),
    "survival": ("survival", "survive", "نجاة", "البقاء", "ينجو"),
    "death": ("death", "dead", "died", "موت", "مات", "وفاة"),
    "transmigration": ("transmigration", "انتقال الروح", "انتقلت روحه", "انتقل إلى عالم"),
    "villain": ("villain", "villainess", "شرير", "شريرة", "الشرير", "الشريرة"),
    "hero": ("hero", "protagonist", "بطل", "البطل", "بطلة", "البطلة"),
}
_GENRE_GROUPS = {
    "action": ("action", "أكشن", "حركة"),
    "adventure": ("adventure", "مغامرة", "مغامرات"),
    "fantasy": ("fantasy", "فانتازيا", "خيال"),
    "romance": ("romance", "رومانسي", "رومانسية"),
    "drama": ("drama", "دراما"),
    "comedy": ("comedy", "كوميدي", "كوميديا"),
    "horror": ("horror", "رعب"),
    "mystery": ("mystery", "غموض"),
    "martial_arts": ("martial arts", "فنون قتالية", "موريم"),
    "historical": ("historical", "تاريخي", "تاريخية"),
    "supernatural": ("supernatural", "خارق للطبيعة", "قوى خارقة"),
    "school": ("school", "مدرسي", "مدرسة"),
    "sci_fi": ("sci-fi", "science fiction", "خيال علمي"),
}


def _concept_tokens(value: str) -> set[str]:
    normalized = normalize_title(value)
    tokens = set(normalized.split())
    found = set()
    for concept, variants in _CONCEPT_GROUPS.items():
        for variant in variants:
            term = normalize_title(variant)
            if term and ((term in normalized) if " " in term else (term in tokens)):
                found.add(concept)
                break
    return found


def _cross_language_description_similarity(left: str, right: str) -> tuple[float | None, int]:
    if not left or not right:
        return None, 0
    a, b = _concept_tokens(left), _concept_tokens(right)
    if not a or not b:
        return None, 0
    return len(a & b) / len(a | b), len(a & b)


def _canonical_genres(values: list[str]) -> set[str]:
    result = set()
    for value in values:
        normalized = normalize_title(value)
        if not normalized:
            continue
        canonical = next(
            (key for key, variants in _GENRE_GROUPS.items()
             if normalized in {normalize_title(item) for item in variants}),
            normalized,
        )
        result.add(canonical)
    return result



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
    a = _canonical_genres(left)
    b = _canonical_genres(right)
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



def _canonical_type(value: str) -> str:
    normalized = normalize_title(value)
    if normalized in {"manhwa", "مانهوا", "كوري", "كورية", "korean comic"}:
        return "manhwa"
    if normalized in {"manga", "مانجا", "ياباني", "يابانية", "japanese comic"}:
        return "manga"
    if normalized in {"manhua", "مانهوا صيني", "مانها صيني", "صيني", "chinese comic"}:
        return "manhua"
    return normalized

def compare_work(
    source: dict[str, Any],
    candidate: dict[str, Any],
    confirmed_aliases: list[str] | None = None,
) -> dict[str, Any]:
    """Compare multilingual metadata without trusting cover art as identity."""
    source_title = str(source.get("title") or "")
    candidate_title = str(candidate.get("title") or "")
    source_norm = normalize_title(source_title)
    candidate_norm = normalize_title(candidate_title)
    aliases = [normalize_title(item) for item in (confirmed_aliases or [])]
    aliases = [item for item in aliases if item]

    if source_norm and source_norm in aliases:
        return {"score": 0.995, "decision": "auto_link", "evidence": ["owner_confirmed_alias_exact"]}

    exact_title = bool(source_norm and source_norm == candidate_norm)
    source_type = _canonical_type(str(source.get("type") or ""))
    candidate_type = _canonical_type(str(candidate.get("type") or ""))
    type_mismatch = bool(source_type and candidate_type and source_type != candidate_type)

    title_scores = []
    for variant in [candidate_title, *(confirmed_aliases or [])]:
        variant_norm = normalize_title(variant)
        if source_norm and variant_norm:
            title_scores.append(max(
                SequenceMatcher(None, source_norm, variant_norm).ratio(),
                _token_similarity(source_title, variant),
            ))
    title_score = 1.0 if exact_title else max(title_scores, default=0.0)
    genres_score = _genre_similarity(source.get("genres") or [], candidate.get("genres") or [])

    source_desc = str(source.get("description") or "")
    candidate_desc = str(candidate.get("description") or "")
    same_language_score = None
    cross_language_score = None
    shared_concepts = 0
    if source_desc and candidate_desc:
        if _same_script_family(source_desc, candidate_desc):
            same_language_score = SequenceMatcher(
                None, normalize_title(source_desc)[:4000], normalize_title(candidate_desc)[:4000]
            ).ratio()
        cross_language_score, shared_concepts = _cross_language_description_similarity(
            source_desc[:5000], candidate_desc[:5000]
        )

    components = [("title", title_score, 0.48), ("genres", genres_score, 0.12)]
    if same_language_score is not None:
        components.append(("description_same_language", same_language_score, 0.25))
    if cross_language_score is not None:
        components.append(("description_cross_language", cross_language_score, 0.25))
    weight_total = sum(weight for _, _, weight in components)
    score = sum(value * weight for _, value, weight in components) / weight_total
    evidence = [name for name, value, _ in components if value >= 0.55]
    if exact_title:
        evidence.append("normalized_title_exact")
    if shared_concepts:
        evidence.append(f"shared_plot_concepts:{shared_concepts}")
    if type_mismatch:
        evidence.append("type_mismatch")

    strong_same_language = same_language_score is not None and same_language_score >= 0.82
    strong_cross_language = (
        cross_language_score is not None and cross_language_score >= 0.68 and shared_concepts >= 4
    )
    title_near_match = title_score >= 0.90
    title_supported = title_score >= 0.78 and (
        strong_same_language or (strong_cross_language and genres_score >= 0.45)
    )
    metadata_led = (
        strong_cross_language and genres_score >= 0.65
        and shared_concepts >= 5 and title_score >= 0.30
    )

    if not type_mismatch and (
        exact_title and (strong_same_language or strong_cross_language)
        or title_near_match and title_supported
        or metadata_led
    ):
        decision = "auto_link"
        evidence.append("high_confidence_multisignal_match")
    else:
        independent = (
            (same_language_score is not None and same_language_score >= 0.45)
            or (cross_language_score is not None and cross_language_score >= 0.25 and shared_concepts >= 2)
            or (genres_score >= 0.60 and title_score >= 0.55)
        )
        strong_metadata_review = (
            cross_language_score is not None and cross_language_score >= 0.50
            and shared_concepts >= 3 and genres_score >= 0.45
        )
        decision = "review" if not type_mismatch and (
            exact_title or (title_score >= 0.30 and independent) or strong_metadata_review
        ) else "separate"

    if type_mismatch:
        decision = "separate"

    return {
        "score": round(score, 4),
        "decision": decision,
        "evidence": evidence,
        "signals": {
            "title": round(title_score, 4),
            "genres": round(genres_score, 4),
            "description_same_language": None if same_language_score is None else round(same_language_score, 4),
            "description_cross_language": None if cross_language_score is None else round(cross_language_score, 4),
            "shared_plot_concepts": shared_concepts,
            "cover_used_for_decision": False,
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
        auto_score, candidate_id, result = auto_matches[0]
        close_reviews = [item for item in review_matches if item[0] >= auto_score - 0.12]
        if close_reviews:
            alternatives = [candidate_id, *(item[1] for item in close_reviews)]
            review_result = {
                **result,
                "decision": "review",
                "candidate_work_ids": alternatives,
                "evidence": list(result.get("evidence") or []) + ["competing_close_candidate_requires_owner_review"],
            }
            return {"decision": "review", "candidate_work_id": candidate_id, "match_result": review_result}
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
