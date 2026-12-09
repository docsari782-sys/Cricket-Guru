"""Security and forwarding tests for the Gemini grounded-search relay."""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ai_gateway_service import app as relay


def make_request(body=b"{}", authorization="Bearer relay-test-token"):
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/v1beta/models/gemini-test:generateContent",
        "raw_path": b"/v1beta/models/gemini-test:generateContent",
        "query_string": b"",
        "headers": [(b"authorization", authorization.encode("ascii"))],
        "server": ("testserver", 443),
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope, receive)


class FakeResponse:
    status_code = 200
    headers = {"content-type": "application/json"}
    content = b'{"candidates":[{"content":{"parts":[{"text":"grounded"}]}}]}'


class FakeClient:
    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FakeResponse()


class GeminiGroundedRelayTests(unittest.TestCase):
    def setUp(self):
        self.token = patch.object(relay, "RELAY_TOKEN", "relay-test-token")
        self.key = patch.object(relay, "GEMINI_API_KEY", "gemini-provider-secret")
        self.token.start()
        self.key.start()

    def tearDown(self):
        self.token.stop()
        self.key.stop()

    def test_grounded_route_requires_shared_relay_auth(self):
        with self.assertRaises(HTTPException) as caught:
            asyncio.run(relay.gemini_grounded_generate(
                "gemini-test",
                make_request(authorization="Bearer wrong-token"),
            ))
        self.assertEqual(caught.exception.status_code, 401)

    def test_grounded_route_rejects_invalid_model_and_oversized_body(self):
        with self.assertRaises(HTTPException) as invalid:
            asyncio.run(relay.gemini_grounded_generate("bad/model", make_request()))
        self.assertEqual(invalid.exception.status_code, 400)

        with self.assertRaises(HTTPException) as oversized:
            asyncio.run(relay.gemini_grounded_generate("gemini-test", make_request(b"x" * 256_001)))
        self.assertEqual(oversized.exception.status_code, 413)

    def test_grounded_route_uses_fixed_upstream_and_server_side_key(self):
        clients = []
        def client_factory(**kwargs):
            client = FakeClient(**kwargs)
            clients.append(client)
            return client
        with patch.object(relay.httpx, "AsyncClient", side_effect=client_factory):
            response = asyncio.run(relay.gemini_grounded_generate("gemini-test", make_request()))
        client = clients[0]

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"grounded", response.body)
        args, kwargs = client.calls[0]
        self.assertEqual(
            args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent",
        )
        self.assertEqual(kwargs["params"], {"key": "gemini-provider-secret"})
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertFalse(client.init_kwargs["follow_redirects"])
        self.assertEqual(client.init_kwargs["timeout"].read, 45.0)
        self.assertNotIn("gemini-provider-secret", response.body.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
