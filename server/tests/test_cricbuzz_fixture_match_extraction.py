"""Regression tests for Cricbuzz series links and actual Match Info tab extraction."""
import unittest
from unittest.mock import patch

import httpx

from app.ai_gateway import _csa_official_fixture_fallback


class CricbuzzFixtureExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_series_links_follow_real_info_tab_urls(self):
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
        score_pages = {
            "/live-cricket-scores/148006/1st-t20i-bangladesh-tour-of-south-africa-2026":
                '<a href="/cricket-match-facts/148006/rsa-vs-ban-1st-t20i-bangladesh-tour-of-south-africa-2026">Info</a>',
            "/live-cricket-scores/148017/2nd-t20i-bangladesh-tour-of-south-africa-2026":
                '<a href="/cricket-match-facts/148017/rsa-vs-ban-2nd-t20i-bangladesh-tour-of-south-africa-2026">Info</a>',
            "/live-cricket-scores/148019/3rd-t20i-bangladesh-tour-of-south-africa-2026":
                '<a href="/cricket-match-facts/148019/rsa-vs-ban-3rd-t20i-bangladesh-tour-of-south-africa-2026">Info</a>',
        }
        details = {
            "/cricket-match-facts/148006/rsa-vs-ban-1st-t20i-bangladesh-tour-of-south-africa-2026":
                "<html><body>RSA vs BAN 1st T20I Bangladesh tour of South Africa, 2026 INFO Match Date Today Time 6:00 PM LOCAL, 4:00 PM GMT Venue Diamond Oval, Kimberley</body></html>",
            "/cricket-match-facts/148017/rsa-vs-ban-2nd-t20i-bangladesh-tour-of-south-africa-2026":
                "<html><body>RSA vs BAN 2nd T20I Bangladesh tour of South Africa, 2026 INFO Match Date Saturday, December 12 Time 6:00 PM LOCAL, 4:00 PM GMT Venue Willowmoore Park, Benoni</body></html>",
            "/cricket-match-facts/148019/rsa-vs-ban-3rd-t20i-bangladesh-tour-of-south-africa-2026":
                "<html><body>RSA vs BAN 3rd T20I Bangladesh tour of South Africa, 2026 INFO Match Date Sunday, December 13 Time 6:00 PM LOCAL, 4:00 PM GMT Venue SuperSport Park, Centurion</body></html>",
        }

        def handler(request):
            if request.url.host not in {"www.cricbuzz.com", "cricbuzz.com"}:
                return httpx.Response(403, text="blocked")
            if request.url.path == "/cricket-series/11606/sa-v-ban-2026":
                return httpx.Response(200, text=series_page, headers={"content-type": "text/html"})
            if request.url.path in score_pages:
                return httpx.Response(200, text=score_pages[request.url.path], headers={"content-type": "text/html"})
            if request.url.path in details:
                return httpx.Response(200, text=details[request.url.path], headers={"content-type": "text/html"})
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
        self.assertTrue(any("cricket-match-facts/148006/rsa-vs-ban-" in item["url"] for item in sources))
        self.assertTrue(any("cricket-match-facts/148017/rsa-vs-ban-" in item["url"] for item in sources))
        self.assertTrue(any("cricket-match-facts/148019/rsa-vs-ban-" in item["url"] for item in sources))

    async def test_missing_info_tab_does_not_infer_fixture_absence(self):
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
            if request.url.path == "/live-cricket-scores/148006/1st-t20i-bangladesh-tour-of-south-africa-2026":
                return httpx.Response(200, text='<a href="/cricket-match-facts/148006/rsa-vs-ban-1st-t20i-bangladesh-tour-of-south-africa-2026">Info</a>', headers={"content-type": "text/html"})
            if request.url.path == "/live-cricket-scores/148017/2nd-t20i-bangladesh-tour-of-south-africa-2026":
                return httpx.Response(200, text='<a href="/cricket-match-facts/148017/rsa-vs-ban-2nd-t20i-bangladesh-tour-of-south-africa-2026">Info</a>', headers={"content-type": "text/html"})
            if request.url.path == "/cricket-match-facts/148017/rsa-vs-ban-2nd-t20i-bangladesh-tour-of-south-africa-2026":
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
