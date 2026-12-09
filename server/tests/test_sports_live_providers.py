import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from app import sports_live_providers


class LiveFootballProviderTests(unittest.TestCase):
    def setUp(self):
        sports_live_providers._FOOTBALL_CACHE.update({"expires_at": 0.0, "payload": None})

    def test_requires_server_side_api_key(self):
        async def run():
            with patch.dict("os.environ", {}, clear=True):
                return await sports_live_providers.fetch_live_football_scores()
        import asyncio
        with self.assertRaises(HTTPException) as error:
            asyncio.run(run())
        self.assertEqual(error.exception.status_code, 503)

    def test_fetches_and_sanitizes_live_fixtures(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "errors": [],
            "response": [{
                "fixture": {"id": 123, "date": "2026-12-09T12:00:00+00:00",
                            "timestamp": 1796817600,
                            "status": {"long": "Second Half", "short": "2H", "elapsed": 67}},
                "league": {"name": "Premier League", "country": "England"},
                "teams": {"home": {"name": "Arsenal", "logo": "private-logo"},
                          "away": {"name": "Chelsea"}},
                "goals": {"home": 2, "away": 1},
                "score": {"halftime": {"home": 1, "away": 0}},
                "extra_private_field": "must not pass through",
            }],
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch("app.sports_live_providers.httpx.AsyncClient", return_value=client):
                return await sports_live_providers.fetch_live_football_scores(api_key="test-key")
        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["match_count"], 1)
        self.assertEqual(result["matches"][0]["home_team"], "Arsenal")
        self.assertEqual(result["matches"][0]["home_goals"], 2)
        self.assertNotIn("extra_private_field", str(result))
        self.assertNotIn("test-key", str(result))
        self.assertEqual(client.get.call_args.kwargs["params"], {"live": "all"})
        self.assertEqual(client.get.call_args.kwargs["headers"]["x-apisports-key"], "test-key")

    def test_successful_result_is_cached(self):
        response = Mock(status_code=200)
        response.json.return_value = {"errors": [], "response": []}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch("app.sports_live_providers.httpx.AsyncClient", return_value=client):
                first = await sports_live_providers.fetch_live_football_scores(api_key="test-key")
                second = await sports_live_providers.fetch_live_football_scores(api_key="test-key")
                return first, second
        import asyncio
        first, second = asyncio.run(run())
        self.assertIs(first, second)
        self.assertEqual(client.get.await_count, 1)

    def test_rate_limit_is_reported_without_retry_storm(self):
        response = Mock(status_code=429)
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)

        async def run():
            with patch("app.sports_live_providers.httpx.AsyncClient", return_value=client):
                return await sports_live_providers.fetch_live_football_scores(api_key="test-key")
        import asyncio
        with self.assertRaises(HTTPException) as error:
            asyncio.run(run())
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(client.get.await_count, 1)


if __name__ == "__main__":
    unittest.main()
