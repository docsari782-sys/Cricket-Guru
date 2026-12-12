import unittest

from app.main import _telegram_match_tokens, _telegram_provider_source


class TelegramMatchWorkflowTests(unittest.TestCase):
    def test_bengali_and_english_match_titles_normalize_to_same_teams(self):
        self.assertEqual(
            _telegram_match_tokens("বাংলাদেশ বনাম ভারত"),
            {"bangladesh", "india"},
        )
        self.assertEqual(
            _telegram_match_tokens("Bangladesh vs India"),
            {"bangladesh", "india"},
        )

    def test_match_tokens_ignore_case_and_common_vs_separators(self):
        self.assertEqual(
            _telegram_match_tokens("INDIA V BANGLADESH"),
            {"india", "bangladesh"},
        )

    def test_provider_label_and_source_id_are_derived_from_url(self):
        url = "https://www.example-stream.test/live/abc"
        source = _telegram_provider_source(url, "match-1", 0, "live")
        self.assertEqual(source["label"], "example-stream.test")
        self.assertTrue(source["source_id"].startswith("tg_"))
        self.assertEqual(source["match_id"], "match-1")
        self.assertEqual(source["source_type"], "live")
        self.assertEqual(source["priority"], 100)
        self.assertEqual(
            source["source_id"],
            _telegram_provider_source(url, "match-2", 1, "preview")["source_id"],
        )


if __name__ == "__main__":
    unittest.main()
