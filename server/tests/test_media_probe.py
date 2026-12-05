import unittest

import httpx

from app.media_probe import probe_http_media, validate_media_payload


class MediaPayloadValidationTests(unittest.TestCase):
    def test_valid_hls_media_playlist(self):
        body = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nsegment.ts\n"
        self.assertEqual(validate_media_payload("https://8.8.8.8/live.m3u8", "", body), (True, ""))

    def test_valid_hls_master_playlist(self):
        body = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nlow/index.m3u8\n"
        self.assertEqual(validate_media_payload("https://8.8.8.8/master", "", body), (True, ""))

    def test_rejects_malformed_hls(self):
        self.assertEqual(
            validate_media_payload("https://8.8.8.8/live.m3u8", "", b"not a playlist"),
            (False, "invalid_hls_header"),
        )

    def test_valid_dash_manifest(self):
        body = b'<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="dynamic"><Period /></MPD>'
        self.assertEqual(validate_media_payload("https://8.8.8.8/live.mpd", "", body), (True, ""))

    def test_rejects_malformed_dash_xml(self):
        self.assertEqual(
            validate_media_payload("https://8.8.8.8/live.mpd", "", b"<MPD>"),
            (False, "invalid_dash_xml"),
        )

    def test_direct_media_keeps_bounded_reachability_behavior(self):
        self.assertEqual(
            validate_media_payload("https://8.8.8.8/live.ts", "video/mp2t", b"\x47" * 188),
            (True, ""),
        )


class HttpMediaProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_reads_and_validates_manifest(self):
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg.ts\n"

        def handler(request):
            return httpx.Response(206, headers={"content-type": "application/vnd.apple.mpegurl"}, content=playlist)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.m3u8"), (True, ""))

    async def test_hls_probe_checks_referenced_segment(self):
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nsegment.ts\n"
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path.endswith("live.m3u8"):
                return httpx.Response(200, headers={"content-type": "application/vnd.apple.mpegurl"}, content=playlist)
            return httpx.Response(206, headers={"content-type": "video/mp2t"}, content=b"\x47" * 188)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.m3u8"), (True, ""))
        self.assertEqual(len(requests), 2)
        self.assertTrue(requests[1].url.path.endswith("segment.ts"))
        self.assertEqual(requests[1].headers.get("range"), "bytes=0-1023")

    async def test_hls_master_probe_checks_variant_and_segment(self):
        master = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nlow/index.m3u8\n"
        media = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg.ts\n"
        seen = []

        def handler(request):
            seen.append(request)
            if request.url.path.endswith("master.m3u8"):
                return httpx.Response(200, content=master)
            if request.url.path.endswith("index.m3u8"):
                return httpx.Response(200, content=media)
            return httpx.Response(206, content=b"segment")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/master.m3u8"), (True, ""))
        self.assertEqual(len(seen), 3)
        self.assertTrue(seen[1].url.path.endswith("low/index.m3u8"))
        self.assertTrue(seen[2].url.path.endswith("low/seg.ts"))
        self.assertEqual(seen[2].headers.get("range"), "bytes=0-1023")

    async def test_hls_probe_fails_when_segment_is_missing(self):
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nmissing.ts\n"

        def handler(request):
            if request.url.path.endswith("live.m3u8"):
                return httpx.Response(200, content=playlist)
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.m3u8"), (False, "segment_http_404"))

    async def test_hls_probe_checks_initialization_segment(self):
        playlist = (
            b'#EXTM3U\\n#EXT-X-MAP:URI="init.mp4"\\n'
            b'#EXTINF:6.0,\\nsegment.m4s\\n'
        )
        seen = []

        def handler(request):
            seen.append(request.url.path)
            if request.url.path.endswith("live.m3u8"):
                return httpx.Response(200, content=playlist)
            if request.url.path.endswith("segment.m4s"):
                return httpx.Response(206, content=b"media")
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(
                await probe_http_media(client, "https://8.8.8.8/live.m3u8"),
                (False, "initialization_http_404"),
            )
        self.assertIn("/init.mp4", seen)

    async def test_dash_probe_resolves_segment_template(self):
        manifest = (
            b'<MPD><Period><AdaptationSet><Representation id="video" bandwidth="800">'
            b'<SegmentTemplate media="chunk-$RepresentationID$-$Number%03d$.m4s" startNumber="7" />'
            b'</Representation></AdaptationSet></Period></MPD>'
        )
        seen = []

        def handler(request):
            seen.append(request.url.path)
            if request.url.path.endswith("live.mpd"):
                return httpx.Response(200, content=manifest)
            return httpx.Response(206, content=b"segment")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.mpd"), (True, ""))
        self.assertIn("/chunk-video-007.m4s", seen)

    async def test_dash_probe_checks_explicit_segment_url(self):
        manifest = b'<MPD><Period><AdaptationSet><Representation><SegmentList><SegmentURL media="chunk-1.m4s" /></SegmentList></Representation></AdaptationSet></Period></MPD>'
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path.endswith("live.mpd"):
                return httpx.Response(200, headers={"content-type": "application/dash+xml"}, content=manifest)
            return httpx.Response(206, content=b"segment-bytes")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.mpd"), (True, ""))
        self.assertEqual(len(requests), 2)
        self.assertTrue(requests[1].url.path.endswith("chunk-1.m4s"))

    async def test_manifest_private_segment_reference_is_rejected(self):
        playlist = b"#EXTM3U\n#EXTINF:6.0,\nhttp://127.0.0.1/private.ts\n"

        def handler(request):
            return httpx.Response(200, content=playlist)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.m3u8"), (False, "unsafe_manifest_reference"))

    async def test_probe_rejects_http_error(self):
        def handler(request):
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
            self.assertEqual(await probe_http_media(client, "https://8.8.8.8/live.m3u8"), (False, "http_503"))


if __name__ == "__main__":
    unittest.main()
