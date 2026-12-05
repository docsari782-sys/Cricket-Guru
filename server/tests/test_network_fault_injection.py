"""Deterministic local network-fault tests for client recovery behavior."""
import unittest

import httpx

from network_fault_server import local_fault_server


class NetworkFaultInjectionTests(unittest.TestCase):
    def test_normal_stream_endpoint_is_reachable(self):
        with local_fault_server() as base:
            response = httpx.get(base + "/ok", timeout=1.0)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"stream-ready", response.content)

    def test_slow_endpoint_times_out_then_recovers(self):
        with local_fault_server() as base:
            with self.assertRaises(httpx.TimeoutException):
                httpx.get(base + "/slow", timeout=0.05)
            response = httpx.get(base + "/recover", timeout=1.0)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"recovered-after-fault")

    def test_upstream_5xx_is_detected_and_next_request_succeeds(self):
        with local_fault_server() as base:
            failed = httpx.get(base + "/http-503", timeout=1.0)
            recovered = httpx.get(base + "/recover", timeout=1.0)
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(recovered.status_code, 200)

    def test_connection_drop_is_reported_as_transport_error(self):
        with local_fault_server() as base:
            with self.assertRaises(httpx.TransportError):
                httpx.get(base + "/disconnect", timeout=1.0)

    def test_local_hls_fixture_and_segment_are_available(self):
        with local_fault_server() as base:
            manifest = httpx.get(base + "/hls", timeout=1.0)
            segment = httpx.get(base + "/segment.ts", timeout=1.0)
        self.assertTrue(manifest.content.startswith(b"#EXTM3U"))
        self.assertEqual(segment.status_code, 200)
        self.assertGreater(len(segment.content), 0)


if __name__ == "__main__":
    unittest.main()
