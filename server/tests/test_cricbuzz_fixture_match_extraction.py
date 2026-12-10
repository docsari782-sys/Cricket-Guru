"""Regression tests for precise Cricbuzz fixture-card extraction."""
import unittest
from unittest.mock import patch

import httpx

from app.ai_gateway import _csa_official_fixture_fallback


class CricbuzzFixtureExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_publisher_extracts_only_complete_match_card_anchors(self):
        page = """
        <html><body>
        <nav><a href="/live">Bangladesh vs South Africa LIVE 1st T20I</a></nav>
        <section id="matches">
          <a href="/cricket-scores/1">1st T20I, Kimberley, Diamond Oval RSA BAN Match starts at Dec 10, 16:00 GMT</a>
          <a href="/cricket-scores/2">2nd T20I, Benoni, Willowmoore Park RSA BAN Match starts at Dec 12, 16:00 GMT</a>
          <a href="/cricket-scores/3">3rd T20I, Centurion, SuperSport Park RSA BAN Match starts at Dec 13, 16:00 GMT</a>
        </section>
        <a href="/news">Bangladesh squad and latest news</a>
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
        self.assertIn("[1st T20I] 1st T20I, Kimberley, Diamond Oval RSA BAN Match starts at Dec 10, 16:00 GMT", research)
        self.assertIn("[2nd T20I] 2nd T20I, Benoni, Willowmoore Park RSA BAN Match starts at Dec 12, 16:00 GMT", research)
        self.assertIn("[3rd T20I] 3rd T20I, Centurion, SuperSport Park RSA BAN Match starts at Dec 13, 16:00 GMT", research)
        self.assertNotIn("[1st T20I] Bangladesh vs South Africa LIVE", research)
        self.assertTrue(any(item["url"].endswith("/sa-v-ban-2026") for item in sources))

    async def test_missing_match_card_is_reported_without_claiming_fixture_absent(self):
        page = """
        <html><body>
        <nav><a href="/live">Bangladesh vs South Africa LIVE 1st T20I</a></nav>
        <a href="/cricket-scores/2">2nd T20I, Benoni, Willowmoore Park RSA BAN Match starts at Dec 12, 16:00 GMT</a>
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
        research, _ = result
        self.assertIn("[1st T20I] No complete match card", research)
        self.assertIn("does not prove the fixture is absent", research)



if __name__ == "__main__":
    unittest.main()
