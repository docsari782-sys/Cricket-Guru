"""Regression tests for date-anchored, primary-source fixture research prompts."""
import unittest
from app.ai_gateway import _fixture_research_request


class FixtureResearchPromptTests(unittest.TestCase):
    def test_csa_research_uses_current_primary_pages_and_flags_conflicts(self):
        prompt = _fixture_research_request(
            "Cricket South Africa Bangladesh Men's 1st, 2nd and 3rd T20I fixtures"
        )
        self.assertIn("CURRENT RETRIEVAL TIME (UTC):", prompt)
        self.assertIn("https://www.cricket.co.za/up-next/", prompt)
        self.assertIn("https://links.cricket.co.za/csa-announces-unmissable-2026-27-home-season-for-the-proteas-men/", prompt)
        self.assertIn("2024/25 season page", prompt)
        self.assertIn("A missing result on one page is not proof", prompt)
        self.assertIn("show both source-specific values", prompt)
        self.assertIn("Do not convert or guess a local time", prompt)
        self.assertIn("OWNER'S ORIGINAL REQUEST:", prompt)

    def test_other_boards_also_get_current_season_and_no_false_absence_rules(self):
        prompt = _fixture_research_request("Bangladesh vs India upcoming cricket fixtures")
        self.assertIn("relevant national board's current fixtures page", prompt)
        self.assertIn("old season page or missing search result", prompt)
        self.assertNotIn("cricket.co.za/up-next", prompt)
        self.assertIn("do not create or alter match records", prompt)


if __name__ == "__main__":
    unittest.main()
