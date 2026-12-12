import socket
import sqlite3
from unittest.mock import patch
import unittest
from app.sports_source_registry import (classify_source_url, extract_playlist_entries, store_source_candidates, ensure_schema, list_source_candidates, review_source_candidate, probe_public_hls_url, fetch_public_m3u_playlist)


class SportsSourceRegistryTests(unittest.TestCase):
    def test_classifies_supported_source_types(self):
        self.assertEqual(classify_source_url("https://cdn.example/live/index.m3u8"), "hls_m3u8")
        self.assertEqual(classify_source_url("https://cdn.example/sports.m3u"), "playlist_m3u")
        self.assertEqual(classify_source_url("https://example.com/channel"), "web_source")

    def test_rejects_non_http_and_embedded_credentials(self):
        for url in ("file:///etc/passwd", "javascript:alert(1)", "https://user:pass@example.com/a.m3u8"):
            with self.assertRaises(ValueError):
                classify_source_url(url)

    def test_rejects_private_and_local_destinations(self):
        for url in (
            "http://127.0.0.1/live.m3u8",
            "http://10.0.0.5/stream.m3u8",
            "http://192.168.1.10/live.m3u8",
            "http://[::1]/live.m3u8",
            "http://router.local/live.m3u8",
            "http://service.internal/live.m3u8",
        ):
            with self.assertRaises(ValueError, msg=url):
                classify_source_url(url)

    def test_rejects_malformed_and_oversized_urls(self):
        with self.assertRaises(ValueError):
            classify_source_url("https://")
        with self.assertRaises(ValueError):
            classify_source_url("https://example.com/" + "x" * 2100)

    def test_playlist_skips_unsafe_private_targets(self):
        rows = extract_playlist_entries(
            "#EXTM3U\n#EXTINF:-1,Private\nhttp://127.0.0.1/a.m3u8\n"
            "#EXTINF:-1,Public\nhttps://cdn.example/a.m3u8\n"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Public")

    def test_parses_supplied_m3u(self):
        rows = extract_playlist_entries("#EXTM3U\n#EXTINF:-1, Sports One\nhttps://cdn.example/one.m3u8\n")
        self.assertEqual(rows[0]["name"], "Sports One")
        self.assertEqual(rows[0]["source_type"], "hls_m3u8")

    def test_all_candidates_are_pending_review_and_deduplicated(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        result = store_source_candidates(db, [
            {"url": "https://cdn.example/a.m3u8", "name": "Sports A"},
            {"url": "https://cdn.example/b.m3u", "name": "Sports B"},
            {"url": "file:///bad"}, {"url": "https://cdn.example/a.m3u8"}])
        self.assertEqual((result["stored_count"], result["duplicates"], result["rejected"]), (2, 1, 1))
        ensure_schema(db)
        self.assertEqual([row[0] for row in db.execute("SELECT DISTINCT review_status FROM sports_source_candidates").fetchall()],
                         ["pending_review"])

    def test_hls_probe_pins_public_dns_and_validates_playlist(self):
        class Response:
            status = 200
            def getheader(self, name, default=""):
                return "application/vnd.apple.mpegurl"
            def read(self, limit):
                return b"#EXTM3U\\n#EXT-X-VERSION:3\\n"

        class Connection:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.request_args = None
            def request(self, *args, **kwargs):
                self.request_args = (args, kwargs)
            def getresponse(self):
                return Response()
            def close(self):
                pass

        dns_record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("app.sports_source_registry.socket.getaddrinfo", return_value=[dns_record]), patch("app.sports_source_registry._PinnedHTTPSConnection", side_effect=Connection) as conn:
            result = probe_public_hls_url("https://cdn.example/live.m3u8")
        self.assertEqual(result["technical_status"], "reachable_hls_playlist")
        self.assertTrue(result["playlist_valid"])
        self.assertEqual(conn.call_args.args[2], "93.184.216.34")

    def test_hls_probe_blocks_private_dns_before_connecting(self):
        dns_record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        with patch("app.sports_source_registry.socket.getaddrinfo", return_value=[dns_record]), patch("app.sports_source_registry._PinnedHTTPSConnection") as conn:
            result = probe_public_hls_url("https://cdn.example/live.m3u8")
        self.assertEqual(result["technical_status"], "blocked_non_public_dns")
        conn.assert_not_called()

    def test_hls_probe_never_follows_redirects(self):
        class Response:
            status = 302
            def getheader(self, name, default=""):
                return "text/html"
            def read(self, limit):
                raise AssertionError("redirect response body must not be read")
        class Connection:
            def __init__(self, *args, **kwargs): pass
            def request(self, *args, **kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        dns_record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("app.sports_source_registry.socket.getaddrinfo", return_value=[dns_record]), patch("app.sports_source_registry._PinnedHTTPSConnection", Connection):
            result = probe_public_hls_url("https://cdn.example/live.m3u8")
        self.assertEqual(result["technical_status"], "redirect_manual_review")
        self.assertEqual(result["http_status"], 302)

    def test_m3u_url_fetch_pins_public_dns_and_returns_playlist_text(self):
        class Response:
            status = 200
            def read(self, limit):
                return b"#EXTM3U\\n#EXTINF:-1,Sports\\nhttps://cdn.example/live.m3u8\\n"

        class Connection:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.request_args = None
            def request(self, *args, **kwargs):
                self.request_args = (args, kwargs)
            def getresponse(self):
                return Response()
            def close(self):
                pass

        dns_record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("app.sports_source_registry.socket.getaddrinfo", return_value=[dns_record]), patch(
            "app.sports_source_registry._PinnedHTTPSConnection", side_effect=Connection
        ) as conn:
            playlist = fetch_public_m3u_playlist("https://cdn.example/list.m3u")
        self.assertTrue(playlist.startswith("#EXTM3U"))
        self.assertEqual(conn.call_args.args[2], "93.184.216.34")

    def test_m3u_url_fetch_rejects_private_dns_and_redirects(self):
        private_record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        with patch("app.sports_source_registry.socket.getaddrinfo", return_value=[private_record]), patch(
            "app.sports_source_registry._PinnedHTTPSConnection"
        ) as conn:
            with self.assertRaises(ValueError):
                fetch_public_m3u_playlist("https://cdn.example/list.m3u")
        conn.assert_not_called()

        class RedirectResponse:
            status = 302
            def read(self, limit):
                raise AssertionError("redirect body must not be read")
        class RedirectConnection:
            def __init__(self, *args, **kwargs): pass
            def request(self, *args, **kwargs): pass
            def getresponse(self): return RedirectResponse()
            def close(self): pass
        dns_record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("app.sports_source_registry.socket.getaddrinfo", return_value=[dns_record]), patch(
            "app.sports_source_registry._PinnedHTTPSConnection", RedirectConnection
        ):
            with self.assertRaisesRegex(ValueError, "redirects are not followed"):
                fetch_public_m3u_playlist("https://cdn.example/list.m3u")

    def test_review_queue_and_decision_never_activate_source(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        stored = store_source_candidates(db, [{'url': 'https://cdn.example/live.m3u8'}])
        source_id = stored['stored'][0]['source_id']
        queue = list_source_candidates(db)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]['url'], 'https://cdn.example/live.m3u8')
        self.assertEqual(queue[0]['technical_status'], 'syntax_valid_not_fetched')
        result = review_source_candidate(db, source_id, 'approved', 'Rights evidence reviewed')
        self.assertEqual(result['authorization_status'], 'unknown')
        self.assertFalse(result['activation_performed'])
        self.assertEqual(list_source_candidates(db, status='approved')[0]['review_status'], 'approved')

    def test_unknown_source_can_be_rejected(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        stored = store_source_candidates(db, [{'url': 'https://cdn.example/unknown'}])
        source_id = stored['stored'][0]['source_id']
        result = review_source_candidate(db, source_id, 'rejected')
        self.assertEqual(result['review_status'], 'rejected')
        self.assertFalse(result['activation_performed'])


if __name__ == "__main__":
    unittest.main()
