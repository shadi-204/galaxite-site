import unittest

from work_matching import compare_work, normalize_title


class WorkMatchingTests(unittest.TestCase):
    def test_arabic_diacritics_and_alef_variants_normalize(self):
        self.assertEqual(normalize_title("إِلَهُ السَّيْف"), normalize_title("اله السيف"))

    def test_exact_title_can_link(self):
        result = compare_work({"title": "Solo Leveling"}, {"title": "solo-leveling"})
        self.assertEqual(result["decision"], "auto_link")

    def test_confirmed_alias_can_link(self):
        result = compare_work(
            {"title": "سيد السيف العائد"},
            {"title": "The Regressed Swordmaster"},
            confirmed_aliases=["سيد السيف العائد"],
        )
        self.assertEqual(result["decision"], "auto_link")
        self.assertIn("confirmed_alias_exact", result["evidence"])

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


if __name__ == "__main__":
    unittest.main()
