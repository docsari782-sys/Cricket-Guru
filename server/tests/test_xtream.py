"""Security and behavior tests for the Xtream-compatible provider API."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi import HTTPException

from app import xtream


class XtreamAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "xtream.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
            "CRICKET_GURU_CONFIG_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
        }, clear=False)
        self.env.start()
        self.db_patch = patch.object(xtream, "DB_PATH", self.db_path)
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_credentials_are_encrypted_and_never_returned(self):
        payload = xtream.XtreamAccountInput(
            server_url="https://provider.example:8443",
            username="demo-user",
            password="never-store-plaintext",
        )
        with patch.object(xtream, "validate_public_url"):
            result = xtream.save_account(payload, "Bearer owner-secret")
        self.assertTrue(result["configured"])
        account = xtream._load_account()
        self.assertEqual(account["username"], "demo-user")
        self.assertEqual(account["password"], "never-store-plaintext")
        status = xtream.account_status("Bearer owner-secret")
        self.assertTrue(status["configured"])
        self.assertNotIn("password", status)
        self.assertNotIn("demo-user", status["username_hint"])
        with xtream.db_connect() as db:
            stored = db.execute(
                "SELECT server_url,credentials_enc FROM xtream_account WHERE id=1"
            ).fetchone()
        self.assertNotIn("never-store-plaintext", stored["credentials_enc"])
        self.assertNotIn("demo-user", stored["credentials_enc"])


    def test_existing_account_can_update_username_and_password_without_server_url(self):
        first = xtream.XtreamAccountInput(
            server_url="https://provider.example",
            username="old-user",
            password="old-pass",
        )
        with patch.object(xtream, "validate_public_url"):
            xtream.save_account(first, "Bearer owner-secret")
            update = xtream.XtreamAccountInput(username="new-user", password="new-pass")
            xtream.save_account(update, "Bearer owner-secret")
        account = xtream._load_account()
        self.assertEqual(account["server_url"], "https://provider.example")
        self.assertEqual(account["username"], "new-user")
        self.assertEqual(account["password"], "new-pass")

    def test_existing_account_can_update_only_password_and_keep_username_and_host(self):
        first = xtream.XtreamAccountInput(
            server_url="https://provider.example:8080",
            username="same-user",
            password="old-pass",
        )
        with patch.object(xtream, "validate_public_url"):
            xtream.save_account(first, "Bearer owner-secret")
            xtream.save_account(
                xtream.XtreamAccountInput(password="new-pass"),
                "Bearer owner-secret",
            )
        account = xtream._load_account()
        self.assertEqual(account["server_url"], "https://provider.example:8080")
        self.assertEqual(account["username"], "same-user")
        self.assertEqual(account["password"], "new-pass")

    def test_new_account_still_requires_server_and_credentials(self):
        with self.assertRaises(HTTPException) as caught:
            xtream.save_account(
                xtream.XtreamAccountInput(username="user", password="pass"),
                "Bearer owner-secret",
            )
        self.assertEqual(caught.exception.status_code, 422)

    def test_provider_url_without_explicit_port_is_validated_and_preserved(self):
        with patch.object(xtream, "validate_public_url"):
            normalized = xtream._normalize_server_url("https://provider.example")
        self.assertEqual(normalized, "https://provider.example")

    def test_owner_authentication_is_required_for_account_mutations(self):
        payload = xtream.XtreamAccountInput(
            server_url="https://provider.example",
            username="user",
            password="pass",
        )
        with patch.object(xtream, "validate_public_url"):
            with self.assertRaises(HTTPException) as caught:
                xtream.save_account(payload, "Bearer wrong")
        self.assertEqual(caught.exception.status_code, 401)

    def test_provider_url_rejects_embedded_credentials_and_query(self):
        with self.assertRaises(HTTPException):
            xtream._normalize_server_url("https://user:pass@provider.example")
        with self.assertRaises(HTTPException):
            xtream._normalize_server_url("https://provider.example/?token=secret")

    def test_delete_removes_encrypted_account(self):
        payload = xtream.XtreamAccountInput(
            server_url="https://provider.example",
            username="user",
            password="pass",
        )
        with patch.object(xtream, "validate_public_url"):
            xtream.save_account(payload, "Bearer owner-secret")
        result = xtream.delete_account("Bearer owner-secret")
        self.assertFalse(result["configured"])
        self.assertIsNone(xtream._load_account())

    def test_proxy_token_is_encrypted_and_scoped_to_stream(self):
        with patch.object(xtream, "_load_account", return_value={"username": "u", "password": "p"}), patch.object(xtream, "encrypt_provider_token", side_effect=lambda value: "encrypted:" + value):
            token = xtream.create_proxy_token("12345", "ts")
        self.assertFalse(token.startswith("{"))
        with patch.object(xtream, "decrypt_provider_token", side_effect=lambda value: value.removeprefix("encrypted:")):
            claims = xtream.read_proxy_token(token)
        self.assertEqual(claims["stream_id"], "12345")
        self.assertEqual(claims["extension"], "ts")
        self.assertGreater(claims["expires_at"], int(__import__("time").time()))

    def test_hls_playlist_rewrites_segments_to_encrypted_proxy_tokens(self):
        account = {"username": "u", "password": "p"}
        playlist = "#EXTM3U\n#EXTINF:6,Test\n/live/u/p/123.ts\n"
        captured = []
        with patch.object(xtream, "_load_account", return_value=account), patch.object(
            xtream, "encrypt_provider_token",
            side_effect=lambda value: captured.append(value) or "opaque-token"
        ):
            rewritten = xtream._rewrite_hls_playlist(
                playlist, "https://provider.example/live/u/p/123.m3u8",
                "https://provider.example", 9999999999
            )
        self.assertIn("/v1/xtream/proxy/opaque-token", rewritten)
        self.assertNotIn("/live/u/p/123.ts", rewritten)
        self.assertIn('"/live/u/p/123.ts"', captured[0])

    def test_hls_playlist_and_key_tokens_outlive_short_segment_tokens(self):
        import json
        import time
        account = {"username": "u", "password": "p"}
        playlist = '\n'.join([
            '#EXTM3U',
            '#EXT-X-KEY:METHOD=AES-128,URI="/live/u/p/key.key"',
            '/live/u/p/variant.m3u8',
            '#EXTINF:6,Test',
            '/live/u/p/segment.ts',
        ])
        captured = []
        now = int(time.time())
        with patch.object(xtream, "_load_account", return_value=account), patch.object(
            xtream, "encrypt_provider_token",
            side_effect=lambda value: captured.append(json.loads(value)) or "opaque-token"
        ):
            rewritten = xtream._rewrite_hls_playlist(
                playlist, "https://provider.example/live/u/p/master.m3u8",
                "https://provider.example", now + xtream.PROXY_TOKEN_TTL_SECONDS
            )
        expiries = {item["resource_path"].rsplit("/", 1)[-1]: item["expires_at"] for item in captured}
        self.assertGreaterEqual(expiries["variant.m3u8"], now + 6 * 24 * 60 * 60)
        self.assertGreaterEqual(expiries["key.key"], now + 6 * 24 * 60 * 60)
        self.assertLessEqual(expiries["segment.ts"], now + xtream.PROXY_TOKEN_TTL_SECONDS)
        self.assertIn('URI="/v1/xtream/proxy/opaque-token"', rewritten)
        self.assertEqual(len(captured), 3)

    def test_proxy_resource_token_preserves_key_scope_and_rejects_encoded_traversal(self):
        import json
        import time
        account = {"username": "u", "password": "p"}
        captured = []
        with patch.object(xtream, "_load_account", return_value=account), patch.object(
            xtream, "encrypt_provider_token",
            side_effect=lambda value: captured.append(json.loads(value)) or "opaque-key-token"
        ):
            token = xtream._proxy_resource_token("/live/u/p/master.key", "key", int(time.time()) + 3600)
        self.assertEqual(token, "opaque-key-token")
        self.assertEqual(captured[0]["extension"], "key")
        self.assertEqual(captured[0]["resource_path"], "/live/u/p/master.key")
        for unsafe in (
            "/live/u/p/%2e%2e/secret.ts",
            "/live/u/p/%2F..%2Fsecret.ts",
            "/live/u/p/%5csecret.ts",
            "/live/u/p/%0d%0aheader.ts",
        ):
            with patch.object(xtream, "_load_account", return_value=account):
                with self.assertRaises(HTTPException):
                    xtream._proxy_resource_token(unsafe, "ts", int(time.time()) + 3600)

    def test_stream_proxy_has_bounded_idle_read_timeout_and_key_size_cap(self):
        self.assertEqual(xtream.STREAM_IDLE_TIMEOUT_SECONDS, 45)
        self.assertEqual(xtream.MAX_HLS_KEY_BYTES, 64 * 1024)

    def test_hls_playlist_rejects_external_segment_urls(self):
        account = {"username": "u", "password": "p"}
        playlist = "#EXTM3U\nhttps://attacker.example/steal.ts\n"
        with patch.object(xtream, "_load_account", return_value=account):
            with self.assertRaises(HTTPException):
                xtream._rewrite_hls_playlist(
                    playlist, "https://provider.example/live/u/p/123.m3u8",
                    "https://provider.example", 9999999999
                )

    def test_xtream_import_stores_only_internal_proxy_urls(self):
        import asyncio
        from unittest.mock import AsyncMock
        from app import channels
        rows = [{
            "stream_id": "77", "name": "Test Sports", "container_extension": "m3u8",
            "category_id": "9", "stream_icon": "https://provider.example/logo.png",
        }]
        categories = [{"category_id": "9", "category_name": "Sports"}]
        with patch.object(xtream, "require_owner_access"), patch.object(
            xtream, "_provider_request", new=AsyncMock(side_effect=[rows, categories])
        ), patch.object(channels, "DB_PATH", self.db_path):
            result = asyncio.run(xtream.import_xtream_channels(
                xtream.XtreamImportInput(stream_ids=["77"], category_id="9"),
                "Bearer owner-secret",
            ))
        self.assertEqual(result["imported"], 1)
        with patch.object(channels, "DB_PATH", self.db_path):
            channels.ensure_schema()
            with channels.db_connect() as db:
                row = db.execute("SELECT * FROM channels WHERE channel_id='xtream-77'").fetchone()
        self.assertEqual(row["stream_url"], "/v1/xtream/live/77.m3u8")
        self.assertEqual(row["stream_type"], "hls")
        self.assertNotIn("provider.example", row["stream_url"])
        self.assertEqual(row["category"], "Sports")
        self.assertEqual(row["logo_url"], "https://provider.example/logo.png")

    def test_xtream_import_rejects_unknown_selected_streams(self):
        import asyncio
        from unittest.mock import AsyncMock
        with patch.object(xtream, "require_owner_access"), patch.object(
            xtream, "_provider_request", new=AsyncMock(side_effect=[[], []])
        ):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(xtream.import_xtream_channels(
                    xtream.XtreamImportInput(stream_ids=["999"], category_id="9"),
                    "Bearer owner-secret",
                ))
        self.assertEqual(caught.exception.status_code, 422)

    def test_stable_playback_entry_issues_a_fresh_proxy_token(self):
        import asyncio
        from unittest.mock import AsyncMock
        with patch.object(xtream, 'create_proxy_token', side_effect=['first-token', 'second-token']) as issue, patch.object(
            xtream, 'proxy_xtream_stream', new=AsyncMock(side_effect=['first-response', 'second-response'])
        ) as proxy:
            first = asyncio.run(xtream.proxy_xtream_live_entry('77', 'm3u8'))
            second = asyncio.run(xtream.proxy_xtream_live_entry('77', 'm3u8'))
        self.assertEqual((first, second), ('first-response', 'second-response'))
        self.assertEqual(issue.call_count, 2)
        self.assertEqual([call.args[0] for call in proxy.call_args_list], ['first-token', 'second-token'])

    def test_dns_pinned_resolver_uses_only_validated_public_ip_addresses(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        fake_loop = type('FakeLoop', (), {})()
        fake_loop.getaddrinfo = AsyncMock(return_value=[
            (xtream.socket.AF_INET, xtream.socket.SOCK_STREAM, 6, '', ('1.1.1.1', 443))
        ])
        with patch.object(xtream.asyncio, 'get_running_loop', return_value=fake_loop):
            records = asyncio.run(xtream._PinnedPublicResolver().resolve('provider.example', 443))
        self.assertEqual([item['host'] for item in records], ['1.1.1.1'])
        self.assertEqual(records[0]['hostname'], 'provider.example')
        fake_loop.getaddrinfo.assert_awaited_once()

    def test_dns_pinned_resolver_rejects_private_and_mixed_dns_answers(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        for answers in (
            [(xtream.socket.AF_INET, xtream.socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))],
            [
                (xtream.socket.AF_INET, xtream.socket.SOCK_STREAM, 6, '', ('1.1.1.1', 443)),
                (xtream.socket.AF_INET, xtream.socket.SOCK_STREAM, 6, '', ('10.0.0.2', 443)),
            ],
        ):
            fake_loop = type('FakeLoop', (), {})()
            fake_loop.getaddrinfo = AsyncMock(return_value=answers)
            with patch.object(xtream.asyncio, 'get_running_loop', return_value=fake_loop):
                with self.assertRaises(OSError):
                    asyncio.run(xtream._PinnedPublicResolver().resolve('provider.example', 443))

    def test_proxy_forwards_only_single_safe_byte_ranges(self):
        self.assertEqual(xtream._proxy_request_headers('bytes=100-199', 'etag-value'), {
            'Range': 'bytes=100-199', 'If-Range': 'etag-value'
        })
        self.assertEqual(xtream._proxy_request_headers(None, None), {})
        for invalid in ('bytes=1-2,4-5', 'items=1-2', 'bytes=abc', 'bytes=1-2\\r\\nX-Evil: yes'):
            with self.assertRaises(HTTPException):
                xtream._proxy_request_headers(invalid, None)

    def test_proxy_response_preserves_range_metadata_only(self):
        headers = xtream._proxy_response_headers(xtream.httpx.Headers({
            'content-length': '100', 'content-range': 'bytes 0-99/1000',
            'accept-ranges': 'bytes', 'etag': 'abc', 'set-cookie': 'secret=1'
        }))
        self.assertEqual(headers['Content-Length'], '100')
        self.assertEqual(headers['Content-Range'], 'bytes 0-99/1000')
        self.assertNotIn('Set-Cookie', headers)

    def test_proxy_token_rejects_invalid_stream_ids_and_extensions(self):
        with self.assertRaises(HTTPException):
            xtream.create_proxy_token("../admin", "ts")
        with self.assertRaises(HTTPException):
            xtream.create_proxy_token("12345", "avi")

    def test_proxy_token_rejects_expired_or_invalid_claims(self):
        expired = '{"stream_id":"12345","extension":"ts","expires_at":1}'
        with patch.object(xtream, "decrypt_provider_token", return_value=expired):
            with self.assertRaises(HTTPException) as caught:
                xtream.read_proxy_token("expired-token")
        self.assertEqual(caught.exception.status_code, 404)

    def test_account_summary_reports_expiry_without_credentials(self):
        import time
        summary = xtream._account_summary({
            "user_info": {
                "auth": 1,
                "status": "Active",
                "exp_date": str(int(time.time()) + 86400),
                "is_trial": "0",
                "active_cons": "1",
                "max_connections": "2",
            },
            "server_info": {"timezone": "UTC", "url": "provider.example"},
        })
        self.assertTrue(summary["authenticated"])
        self.assertEqual(summary["status"], "Active")
        self.assertIsNotNone(summary["expires_at"])
        self.assertNotIn("password", summary)

    def test_account_summary_rejects_invalid_authentication(self):
        with self.assertRaises(HTTPException) as caught:
            xtream._account_summary({"user_info": {"auth": 0}})
        self.assertEqual(caught.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
