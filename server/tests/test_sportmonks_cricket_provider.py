import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from app import sportmonks_cricket_provider as provider


class SportmonksCricketProviderTests(unittest.TestCase):
    def setUp(self):
        provider._CACHE.clear()
        provider._CACHE.update({"expires_at": 0.0, "payload": None})

    def _client(self, body, status=200):
        response = Mock(status_code=status)
        response.json.return_value = body
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)
        return client

    def test_fixtures_uses_date_filter_and_sanitizes(self):
        client = self._client({"data": [{
            "id": 55, "starting_at": "2026-12-12T10:00:00Z", "status": "NS",
            "localteam": {"data": {"id": 1, "name": "Bangladesh"}},
            "visitorteam": {"data": {"id": 2, "name": "South Africa"}},
            "api_token": "should-not-pass", "unknown_secret": "hidden"
        }]})
        async def run():
            with patch.dict("os.environ", {"CRICKET_GURU_SPORTMONKS_API_TOKEN": "private-key"}), \
                 patch.object(provider.httpx, "AsyncClient", return_value=client):
                return await provider.get_cricket_fixtures("2026-12-12")
        result = asyncio.run(run())
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["matches"][0]["id"], 55)
        self.assertNotIn("unknown_secret", str(result))
        self.assertNotIn("private-key", str(result))
        self.assertEqual(client.get.call_args.args[0], provider.BASE_URL + "/fixtures")
        self.assertEqual(client.get.call_args.kwargs["params"]["filter[starts_between]"],
                         "2026-12-12,2026-12-12")

    def test_live_uses_livescores_now(self):
        client = self._client({"data": []})
        async def run():
            with patch.dict("os.environ", {"CRICKET_GURU_SPORTMONKS_API_TOKEN": "private-key"}), \
                 patch.object(provider.httpx, "AsyncClient", return_value=client):
                return await provider.get_cricket_live()
        result = asyncio.run(run())
        self.assertEqual(result["count"], 0)
        self.assertEqual(client.get.call_args.args[0], provider.BASE_URL + "/livescores/now")

    def test_rejects_invalid_date_and_include(self):
        with self.assertRaises(HTTPException) as date_error:
            asyncio.run(provider.get_cricket_fixtures("12-12-2026"))
        self.assertEqual(date_error.exception.status_code, 422)
        with self.assertRaises(HTTPException) as include_error:
            asyncio.run(provider.get_cricket_live(include="invalid"))
        self.assertEqual(include_error.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
