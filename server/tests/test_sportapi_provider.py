import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from app import sportapi_provider


class SportApiProviderTests(unittest.TestCase):
    def setUp(self):
        sportapi_provider._CACHE.update({"date": None, "expires_at": 0.0, "payload": None})
        sportapi_provider._LOGO_CACHE.clear()

    def test_requires_server_side_key(self):
        async def run():
            with patch.dict("os.environ", {}, clear=True):
                await sportapi_provider.fetch_football_fixtures(fixture_date="2026-12-12")
        with self.assertRaises(HTTPException) as error:
            asyncio.run(run())
        self.assertEqual(error.exception.status_code, 503)

    def test_rejects_invalid_date(self):
        with self.assertRaises(HTTPException) as error:
            asyncio.run(sportapi_provider.fetch_football_fixtures(
                fixture_date="12-12-2026", api_key="test-key"))
        self.assertEqual(error.exception.status_code, 422)

    def test_fetches_and_sanitizes_sportapi_fixtures(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "success": True,
            "data": [{
                "id": 123, "kickoff_utc": "2026-12-12T14:00:00Z",
                "status": "LIVE", "minute": "67'",
                "league_id": 24, "league_name": "Premier League",
                "league_zone": "England", "home_id": 311, "home_team": "Arsenal",
                "home_logo": "espn-359.png", "home_score": 2,
                "away_id": 352, "away_team": "Leeds United",
                "away_logo": "espn-357.png", "away_score": 1,
                "secret": "must-not-pass",
            }],
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch("app.sportapi_provider.httpx.AsyncClient", return_value=client):
                return await sportapi_provider.fetch_football_fixtures(
                    fixture_date="2026-12-12", api_key="test-key")
        result = asyncio.run(run())
        self.assertEqual(result["provider"], "SportAPI.ai")
        self.assertEqual(result["match_count"], 1)
        self.assertEqual(result["matches"][0]["home_team"], "Arsenal")
        self.assertNotIn("secret", str(result))
        self.assertEqual(client.get.call_args.args[0],
                         "https://sportapi.ai/api/fixtures/date/2026-12-12")
        self.assertEqual(client.get.call_args.kwargs["headers"]["X-Api-Key"], "test-key")

    def test_caches_successful_response(self):
        response = Mock(status_code=200)
        response.json.return_value = {"success": True, "data": []}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch("app.sportapi_provider.httpx.AsyncClient", return_value=client):
                first = await sportapi_provider.fetch_football_fixtures(
                    fixture_date="2026-12-12", api_key="test-key")
                second = await sportapi_provider.fetch_football_fixtures(
                    fixture_date="2026-12-12", api_key="test-key")
                return first, second
        first, second = asyncio.run(run())
        self.assertIs(first, second)
        self.assertEqual(client.get.await_count, 1)

    def test_team_logo_proxy_caches_image_and_keeps_key_server_side(self):
        response = Mock(status_code=200, content=b"fake-png")
        response.headers = {"content-type": "image/png"}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch.dict("os.environ", {"CRICKET_GURU_SPORTAPI_KEY": "private-key"}), \
                 patch("app.sportapi_provider.httpx.AsyncClient", return_value=client):
                first = await sportapi_provider.fetch_football_team_logo(311)
                second = await sportapi_provider.fetch_football_team_logo(311)
                return first, second
        first, second = asyncio.run(run())
        self.assertEqual(first.body, b"fake-png")
        self.assertEqual(first.media_type, "image/png")
        self.assertEqual(first.headers["cache-control"], "public, max-age=86400")
        self.assertEqual(second.body, b"fake-png")
        self.assertEqual(client.get.await_count, 1)
        self.assertEqual(client.get.call_args.args[0], "https://sportapi.ai/api/teams/311/logo")
        self.assertEqual(client.get.call_args.kwargs["headers"]["X-Api-Key"], "private-key")

    def test_quota_limit_is_reported(self):
        response = Mock(status_code=429)
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch("app.sportapi_provider.httpx.AsyncClient", return_value=client):
                await sportapi_provider.fetch_football_fixtures(
                    fixture_date="2026-12-12", api_key="test-key")
        with self.assertRaises(HTTPException) as error:
            asyncio.run(run())
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(client.get.await_count, 1)


if __name__ == "__main__":
    unittest.main()
