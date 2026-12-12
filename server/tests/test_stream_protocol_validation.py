import unittest

from app.sports_source_registry import (
    classify_stream_source_url,
    extract_playlist_entries,
)


class StreamProtocolValidationTests(unittest.TestCase):
    def test_supported_stream_protocols(self):
        cases = {
            "rtsp://8.8.8.8:554/live": "rtsp",
            "rtmp://8.8.8.8/live/key": "rtmp",
            "rtmps://8.8.8.8/live/key": "rtmp",
            "srt://8.8.8.8:9000?mode=caller": "srt",
            "udp://@239.1.1.1:1234": "udp",
            "rtp://@239.1.1.1:5004": "rtp",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(classify_stream_source_url(url), expected)

    def test_http_streams_keep_existing_classification(self):
        self.assertEqual(
            classify_stream_source_url("https://8.8.8.8/live.m3u8"),
            "hls_m3u8",
        )

    def test_m3u_import_accepts_client_playable_protocols(self):
        playlist = (
            "#EXTM3U\n"
            "#EXTINF:-1,RTSP feed\nrtsp://8.8.8.8:554/live\n"
            "#EXTINF:-1,RTMP feed\nrtmp://8.8.8.8/live/key\n"
            "#EXTINF:-1,SRT feed\nsrt://8.8.8.8:9000?mode=caller\n"
        )
        entries = extract_playlist_entries(playlist)
        self.assertEqual([entry["source_type"] for entry in entries],
                         ["rtsp", "rtmp", "srt"])

    def test_credentials_and_private_hosts_are_rejected(self):
        with self.assertRaises(ValueError):
            classify_stream_source_url("rtsp://admin:secret@8.8.8.8:554/live")
        with self.assertRaises(ValueError):
            classify_stream_source_url("rtmp://192.168.1.20/live")
        with self.assertRaises(ValueError):
            classify_stream_source_url("file:///sdcard/video.mp4")

    def test_udp_and_rtp_require_explicit_ports(self):
        with self.assertRaises(ValueError):
            classify_stream_source_url("udp://239.1.1.1")
        with self.assertRaises(ValueError):
            classify_stream_source_url("rtp://239.1.1.1")


if __name__ == "__main__":
    unittest.main()
