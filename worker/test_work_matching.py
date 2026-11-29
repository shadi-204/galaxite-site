import unittest

from work_matching import compare_work, match_work_candidates, normalize_title


class WorkMatchingTests(unittest.TestCase):
    def test_arabic_diacritics_and_alef_variants_normalize(self):
        self.assertEqual(normalize_title("إِلَهُ السَّيْف"), normalize_title("اله السيف"))

    def test_exact_title_alone_requires_review(self):
        result = compare_work({"title": "Solo Leveling"}, {"title": "solo-leveling"})
        self.assertEqual(result["decision"], "review")
        self.assertIn("normalized_title_exact", result["evidence"])

    def test_exact_title_with_independent_description_can_link(self):
        description = "A hunter enters a dangerous dungeon and gains a unique power."
        result = compare_work(
            {"title": "Solo Leveling", "description": description},
            {"title": "solo-leveling", "description": description},
        )
        self.assertEqual(result["decision"], "auto_link")
        self.assertIn("independent_metadata_corroboration", result["evidence"])

    def test_owner_confirmed_alias_can_link(self):
        result = compare_work(
            {"title": "سيد السيف العائد"},
            {"title": "The Regressed Swordmaster"},
            confirmed_aliases=["سيد السيف العائد"],
        )
        self.assertEqual(result["decision"], "auto_link")
        self.assertIn("owner_confirmed_alias_exact", result["evidence"])

    def test_different_meaningful_names_are_not_auto_merged(self):
        result = compare_work(
            {"title": "The Divine Ruler", "genres": ["Action", "Fantasy"]},
            {"title": "The Heavenly Sword", "genres": ["Action", "Fantasy"]},
        )
        self.assertNotEqual(result["decision"], "auto_link")

    def test_genre_and_cover_without_title_signal_do_not_merge(self):
        result = compare_work(
            {"title": "A completely different name", "genres": ["Action"], "cover_hash": "ffffffff"},
            {"title": "Another unrelated title", "genres": ["Action"], "cover_hash": "ffffffff"},
        )
        self.assertNotEqual(result["decision"], "auto_link")

    def test_fuzzy_candidate_requires_review(self):
        result = compare_work(
            {"title": "The Regressed Swordmaster", "genres": ["Action", "Fantasy"]},
            {"title": "The Regressed Sword Master", "genres": ["Action", "Fantasy"]},
        )
        self.assertEqual(result["decision"], "review")

    def test_shared_genres_alone_do_not_create_a_review_candidate(self):
        result = compare_work(
            {
                "title": "The Runaway Countess Has Returned",
                "genres": ["Action", "Fantasy", "Drama", "Romance"],
                "description": "A countess escapes a cruel husband and seeks revenge.",
            },
            {
                "title": "Am I The Only One Who Didn't Know The Villainess Was A Man?",
                "genres": ["Action", "Fantasy", "Drama", "Romance"],
                "description": "A princess discovers a hidden secret about her family.",
            },
        )
        self.assertEqual(result["decision"], "separate")

    def test_multiple_exact_candidates_are_held_for_owner_review(self):
        result = match_work_candidates(
            {"title": "Solo Leveling"},
            [
                {"id": "work-b", "title": "Solo-Leveling"},
                {"id": "work-a", "title": "Solo Leveling"},
            ],
        )
        self.assertEqual(result["decision"], "review")
        self.assertEqual(set(result["match_result"]["candidate_work_ids"]), {"work-a", "work-b"})


if __name__ == "__main__":
    unittest.main()
