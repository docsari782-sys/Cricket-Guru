"""Tests for Owner-configured M3U and JSON discovery feeds."""
import json
import os
import unittest
from unittest.mock import patch, AsyncMock

from app import provider_feeds


class ProviderFeedParserTests(unittest.TestCase):
    def test_m3u_requires_exact_match_id_metadata(self):
        text = """#EXTM3U
#EXTINF:-1 tvg-name="Bangladesh v India" match_id="live-1",Bangladesh v India HD
https://1.1.1.1/live.m3u8
#EXTINF:-1 tvg-name="Unmapped sports channel",Unknown
https://1.1.1.1/other.m3u8
"""
        parsed = provider_feeds._parse_m3u(text, "public-feed", "SG")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["match_id"], "live-1")
        self.assertEqual(parsed[0]["label"], "Bangladesh v India HD")

    def test_json_feed_accepts_sources_array_and_exact_match_id(self):
        body = json.dumps({"sources": [
            {"match_id": "live-2", "url": "https://1.1.1.1/a.m3u8", "name": "Feed A"},
            {"url": "https://1.1.1.1/no-match.m3u8", "name": "No mapping"},
        ]})
        parsed = provider_feeds._parse_json(body, "provider-x", "GB")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["match_id"], "live-2")
        self.assertEqual(parsed[0]["provider"], "provider-x")

    def test_feed_config_must_be_json_array(self):
        with patch.dict(os.environ, {"CRICFY_DISCOVERY_FEEDS_JSON": '{"url":"https://1.1.1.1/feed.m3u'}):
            with self.assertRaises(ValueError):
                provider_feeds._configured_feeds()

    def test_unconfigured_feeds_do_not_fetch(self):
        with patch.dict(os.environ, {"CRICFY_DISCOVERY_FEEDS_JSON": ""}, clear=False):
            import asyncio
            result = asyncio.run(provider_feeds.discover_from_configured_feeds())
        self.assertFalse(result["configured"])
        self.assertEqual(result["feeds_checked"], 0)


if __name__ == "__main__":
    unittest.main()
