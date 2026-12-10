"""Tests for direct, read-only CSA official-source fallback."""
import unittest
from unittest.mock import patch

import httpx

from app.ai_gateway import _csa_official_fixture_fallback


class CSAOfficialDirectFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_csa_request_does_not_fetch_any_url(self):
        with patch("app.ai_gateway.httpx.AsyncClient") as client:
            result = await _csa_official_fixture_fallback("Bangladesh vs India fixtures")
        self.assertIsNone(result)
        client.assert_not_called()

    async def test_fetches_both_csa_pages_and_keeps_source_disagreement_visible(self):
        current_page = """
        <html><body>
        <h2>Bangladesh Men's 1st T20I</h2>
        <p>Kimberley Oval 10 Dec 18:00 South Africa Bangladesh</p>
        <h2>Bangladesh Men's 2nd T20I</h2>
        <p>Willowmoore Park 12 Dec 18:00 South Africa Bangladesh</p>
        <h2>Bangladesh Men's 3rd T20I</h2>
        <p>SuperSport Park 13 Dec 18:00 South Africa Bangladesh</p>
        </body></html>
        """
        announcement = """
        <html><body>
        <h2>T20I Series against Bangladesh</h2>
        <p>1st T20I Thursday 10 December at 18:00 Kimberley Oval Kimberley</p>
        <p>2nd T20I Saturday 12 December at 14:30 Willowmoore Park Benoni</p>
        <p>3rd T20I Sunday 13 December at 14:30 SuperSport Park Centurion</p>
        </body></html>
        """

        def handler(request):
            if "up-next" in str(request.url):
                return httpx.Response(200, text=current_page, headers={"content-type": "text/html"})
            if "links.cricket.co.za" in request.url.host:
                return httpx.Response(200, text=announcement, headers={"content-type": "text/html"})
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
        self.assertEqual(len(sources), 2)
        self.assertIn("CURRENT FIXTURES PAGE", research)
        self.assertIn("OFFICIAL SEASON ANNOUNCEMENT", research)
        self.assertIn("Willowmoore Park 12 Dec 18:00", research)
        self.assertIn("2nd T20I Saturday 12 December at 14:30", research)
        self.assertIn("report both verbatim", research)
        self.assertEqual(
            sources[0]["url"],
            "https://www.cricket.co.za/up-next/?fixture_type=111",
        )
        self.assertIn("links.cricket.co.za", sources[1]["url"])


    async def test_uses_icc_and_publisher_when_csa_blocks_server_fetches(self):
        icc_page = "<html><body>Bangladesh T20I series starts December 10 in Kimberley.</body></html>"
        publisher_page = "<html><body>Bangladesh tour of South Africa 2026 1st T20I December 10; 2nd T20I December 12; 3rd T20I December 13.</body></html>"

        def handler(request):
            if "cricket.co.za" in request.url.host:
                return httpx.Response(403, text="forbidden", headers={"content-type": "text/html"})
            if "icc-cricket.com" in request.url.host:
                return httpx.Response(200, text=icc_page, headers={"content-type": "text/html"})
            if "cricbuzz.com" in request.url.host:
                return httpx.Response(200, text=publisher_page, headers={"content-type": "text/html"})
            return httpx.Response(404)

        original_client = httpx.AsyncClient

        def make_client(**kwargs):
            return original_client(transport=httpx.MockTransport(handler), **kwargs)

        with patch("app.ai_gateway.httpx.AsyncClient", side_effect=make_client):
            result = await _csa_official_fixture_fallback(
                "Cricket South Africa Bangladesh T20I fixtures"
            )

        self.assertIsNotNone(result)
        research, sources = result
        self.assertEqual(len(sources), 2)
        self.assertIn("ICC OFFICIAL CROSS-CHECK", research)
        self.assertIn("SECONDARY PUBLISHER CROSS-CHECK", research)
        self.assertIn("Label secondary-source claims as secondary", research)
        self.assertTrue(any("icc-cricket.com" in item["url"] for item in sources))
        self.assertTrue(any("cricbuzz.com" in item["url"] for item in sources))


if __name__ == "__main__":
    unittest.main()
