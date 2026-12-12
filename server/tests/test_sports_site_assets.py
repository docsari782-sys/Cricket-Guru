import unittest
from unittest.mock import patch

from app import sports_site_assets as assets


class SportsSiteAssetTests(unittest.TestCase):
    def test_only_allowlisted_publishers_are_accepted(self):
        self.assertEqual(assets._allowed_site("https://www.espncricinfo.com/team/x"), "espncricinfo.com")
        self.assertEqual(assets._allowed_site("https://sports.goal.com/team/x"), "goal.com")
        self.assertEqual(assets._allowed_site("https://espncricinfo.com.attacker.test/x"), "")
        self.assertEqual(assets._allowed_site("https://example.com/x"), "")

    def test_team_identity_requires_name_tokens(self):
        self.assertTrue(assets._identity_matches(
            "Bangladesh", "Bangladesh cricket team profile", "Official team logo"))
        self.assertFalse(assets._identity_matches(
            "Bangladesh", "South Africa cricket team profile", "Official team logo"))
        self.assertFalse(assets._identity_matches(
            "Manchester City", "Manchester United profile", "Official logo"))

    def test_extracts_https_open_graph_image(self):
        html = '<html><head><meta property="og:image" content="https://cdn.espn.test/bangladesh.png"></head></html>'
        with patch.object(assets, "validate_public_url"):
            image = assets._extract_image(html, "https://www.espncricinfo.com/team/bangladesh")
        self.assertEqual(image, "https://cdn.espn.test/bangladesh.png")

    def test_rejects_insecure_or_credentialed_image_urls(self):
        html = '<meta property="og:image" content="http://cdn.example/logo.png">'
        self.assertEqual(assets._extract_image(html, "https://www.espn.com/team"), "")
        html = '<meta property="og:image" content="https://user:pass@cdn.example/logo.png">'
        self.assertEqual(assets._extract_image(html, "https://www.espn.com/team"), "")


if __name__ == "__main__":
    unittest.main()
