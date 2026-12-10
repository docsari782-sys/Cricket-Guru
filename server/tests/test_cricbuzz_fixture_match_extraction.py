"""Regression tests for Cricbuzz series links and match-specific fixture extraction."""
import unittest
from unittest.mock import patch

import httpx

from app.ai_gateway import _csa_official_fixture_fallback


class CricbuzzFixtureExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_series_navigation_and_cards_resolve_to_individual_match_info(self):
        series_page = """
        <html><body>
          <nav><a href="/live-cricket-scores/148006/1st-t20i-bangladesh-tour-of-south-africa-2026">
            Bangladesh vs South Africa LIVE 1st T20I</a></nav>
          <section id="matches">
            <a href="/live-cricket-scores/148017/2nd-t20i-bangladesh-tour-of-south-africa-2026">
              2nd T20I, Benoni RSA BAN Match starts at Dec 12, 16:00 GMT</a>
            <a href="/live-cricket-scores/148019/3rd-t20i-bangladesh-tour-of-south-africa-2026">
              3rd T20I, Centurion RSA BAN Match starts at Dec 13, 16:00 GMT</a>
          </section>
        </body></html>
        """
        details = {
            "/cricket-match-facts/148006/1st-t20i-bangladesh-tour-of-south-africa-2026": """
                <html><body><h1>South Africa vs Bangladesh, 1st T20I</h1>
                <div>Series: Bangladesh tour of South Africa, 2026</div>
                <div>INFO Match RSA vs BAN • 1st T20I</div>
                <div>Date Today</div><div>Time 6:00 PM LOCAL, 4:00 PM GMT</div>
                <div>Venue Diamond Oval, Kimberley</div></body></html>
            """,
            "/cricket-match-facts/148017/2nd-t20i-bangladesh-tour-of-south-africa-2026": """
                <html><body><h1>South Africa vs Bangladesh, 2nd T20I</h1>
                <div>Series: Bangladesh tour of South Africa, 2026</div>
                <div>INFO Match RSA vs BAN • 2nd T20I</div>
                <div>Date Saturday, December 12</div>
                <div>Time 6:00 PM LOCAL, 4:00 PM GMT</div>
                <div>Venue Willowmoore Park, Benoni</div></body></html>
            """,
            "/cricket-match-facts/148019/3rd-t20i-bangladesh-tour-of-south-africa-2026": """
                <html><body><h1>South Africa vs Bangladesh, 3rd T20I</h1>
                <div>Series: Bangladesh tour of South Africa, 2026</div>
                <div>INFO Match RSA vs BAN • 3rd T20I</div>
                <div>Date Sunday, December 13</div>
                <div>Time 6:00 PM LOCAL, 4:00 PM GMT</div>
                <div>Venue SuperSport Park, Centurion</div></body></html>
            """,
        }

        def handler(request):
            if request.url.host not in {"www.cricbuzz.com", "cricbuzz.com"}:
                return httpx.Response(403, text="blocked")
            if request.url.path == "/cricket-series/11606/sa-v-ban-2026":
                return httpx.Response(200, text=series_page, headers={"content-type": "text/html"})
            detail = details.get(request.url.path)
            if detail:
                return httpx.Response(200, text=detail, headers={"content-type": "text/html"})
            return httpx.Response(404, text="not found")

        original_client = httpx.AsyncClient

        def make_client(**kwargs):
            return original_client(transport=httpx.MockTransport(handler), **kwargs)

        with patch("app.ai_gateway.httpx.AsyncClient", side_effect=make_client):
            result = await _csa_official_fixture_fallback(
                "Cricket South Africa Bangladesh Men's 1st, 2nd and 3rd T20I fixtures"
            )

        self.assertIsNotNone(result)
        research, sources = result
        self.assertIn("Diamond Oval, Kimberley", research)
        self.assertIn("Willowmoore Park, Benoni", research)
        self.assertIn("SuperSport Park, Centurion", research)
        self.assertIn("4:00 PM GMT", research)
        self.assertTrue(any("cricket-match-facts/148006" in item["url"] for item in sources))
        self.assertTrue(any("cricket-match-facts/148017" in item["url"] for item in sources))
        self.assertTrue(any("cricket-match-facts/148019" in item["url"] for item in sources))

    async def test_global_live_link_is_not_misread_as_fixture_without_match_info(self):
        series_page = """
        <html><body>
          <nav><a href="/live-cricket-scores/148006/1st-t20i-bangladesh-tour-of-south-africa-2026">
            Bangladesh vs South Africa LIVE 1st T20I</a></nav>
          <a href="/live-cricket-scores/148017/2nd-t20i-bangladesh-tour-of-south-africa-2026">
            2nd T20I, Benoni RSA BAN Match starts at Dec 12, 16:00 GMT</a>
        </body></html>
        """

        def handler(request):
            if request.url.host not in {"www.cricbuzz.com", "cricbuzz.com"}:
                return httpx.Response(403, text="blocked")
            if request.url.path == "/cricket-series/11606/sa-v-ban-2026":
                return httpx.Response(200, text=series_page, headers={"content-type": "text/html"})
            if request.url.path.endswith("/148017/2nd-t20i-bangladesh-tour-of-south-africa-2026"):
                return httpx.Response(200, text="""
                    <html><body>South Africa vs Bangladesh 2nd T20I
                    Bangladesh tour of South Africa, 2026 INFO Match
                    Venue Willowmoore Park, Benoni Match starts at Dec 12, 16:00 GMT</body></html>
                """, headers={"content-type": "text/html"})
            return httpx.Response(404, text="not found")

        original_client = httpx.AsyncClient

        def make_client(**kwargs):
            return original_client(transport=httpx.MockTransport(handler), **kwargs)

        with patch("app.ai_gateway.httpx.AsyncClient", side_effect=make_client):
            result = await _csa_official_fixture_fallback(
                "Cricket South Africa Bangladesh Men's 1st, 2nd and 3rd T20I fixtures"
            )

        self.assertIsNotNone(result)
        research, _ = result
        self.assertIn("[1st T20I] Match Info page could not be retrieved", research)
        self.assertIn("[3rd T20I] No matching Cricbuzz match link", research)
        self.assertIn("Willowmoore Park, Benoni", research)


if __name__ == "__main__":
    unittest.main()
