import unittest

import httpx

from app.media_probe import probe_http_media, validate_media_payload


class MediaPayloadValidationTests(unittest.TestCase):
    def test_valid_hls_media_playlist(self):
        body = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nsegment.ts\n"
        self.assertEqual(validate_media_payload("https://cdn.example/live.m3u8", "", body), (True, ""))

    def test_valid_hls_master_playlist(self):
        body = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nlow/index.m3u8\n"
        self.assertEqual(validate_media_payload("https://cdn.example/master", "", body), (True, ""))

    def test_rejects_malformed_hls(self):
        self.assertEqual(
            validate_media_payload("https://cdn.example/live.m3u8", "", b"not a playlist"),
            (False, "invalid_hls_header"),
        )

    def test_valid_dash_manifest(self):
        body = b'<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="dynamic"><Period /></MPD>'
        self.assertEqual(validate_media_payload("https://cdn.example/live.mpd", "", body), (True, ""))

    def test_rejects_malformed_dash_xml(self):
        self.assertEqual(
            validate_media_payload("https://cdn.example/live.mpd", "", b"<MPD>"),
            (False, "invalid_dash_xml"),
        )

    def test_direct_media_keeps_bounded_reachability_behavior(self):
        self.assertEqual(
            validate_media_payload("https://cdn.example/live.ts", "video/mp2t", b"\x47" * 188),
            (True, ""),
        )


class HttpMediaProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_reads_and_validates_manifest(self):
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg.ts\n"

        def handler(request):
            return httpx.Response(206, headers={"content-type": "application/vnd.apple.mpegurl"}, content=playlist)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://cdn.example/live.m3u8"), (True, ""))

    async def test_probe_rejects_http_error(self):
        def handler(request):
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://cdn.example/live.m3u8"), (False, "http_503"))


if __name__ == "__main__":
    unittest.main()
