"""Regression tests for precise Cricbuzz fixture-card extraction."""
import unittest
from unittest.mock import patch

import httpx

from app.ai_gateway import _csa_official_fixture_fallback


class CricbuzzFixtureExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_publisher_excerpts_prioritize_all_three_t20i_match_cards(self):
        page = """
        <html><body>
        <nav>Bangladesh tour news Bangladesh squad Bangladesh latest</nav>
        <section id="matches">
          <div>1st T20I, Kimberley, Diamond Oval South Africa Bangladesh
          Match starts at Dec 10, 16:00 GMT</div>
          <div>2nd T20I, Benoni, Willowmoore Park South Africa Bangladesh
          Match starts at Dec 12, 16:00 GMT</div>
          <div>3rd T20I, Centurion, SuperSport Park South Africa Bangladesh
          Match starts at Dec 13, 16:00 GMT</div>
        </section>
        <section id="squads">Bangladesh squad list</section>
        </body></html>
        """

        def handler(request):
            if "cricbuzz.com" in request.url.host:
                return httpx.Response(200, text=page, headers={"content-type": "text/html"})
            return httpx.Response(403, text="blocked", headers={"content-type": "text/html"})

        original_client = httpx.AsyncClient

        def make_client(**kwargs):
            return original_client(transport=httpx.MockTransport(handler), **kwargs)

        with patch("app.ai_gateway.httpx.AsyncClient", side_effect=make_client):
            result = await _csa_official_fixture_fallback(
                "Cricket South Africa Bangladesh Men's 1st, 2nd and 3rd T20I fixtures"
            )

        self.assertIsNotNone(result)
        research, sources = result
        self.assertIn("[1st T20I]", research)
        self.assertIn("[2nd T20I]", research)
        self.assertIn("[3rd T20I]", research)
        self.assertIn("Kimberley, Diamond Oval", research)
        self.assertIn("Willowmoore Park", research)
        self.assertIn("SuperSport Park", research)
        self.assertTrue(any(
            item["url"].endswith("/bangladesh-tour-of-south-africa-2026/matches")
            for item in sources
        ))


if __name__ == "__main__":
    unittest.main()
