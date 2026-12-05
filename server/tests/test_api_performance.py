"""Bounded API performance metrics and expensive-operation concurrency tests."""
import unittest

from app import main


class ApiPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.old_metrics = dict(main.API_METRICS)
        self.old_in_flight = dict(main.API_IN_FLIGHT)
        self.old_limits = dict(main.API_EXPENSIVE_LIMITS)
        main.API_METRICS.clear()
        main.API_IN_FLIGHT.clear()

    def tearDown(self):
        main.API_METRICS.clear()
        main.API_METRICS.update(self.old_metrics)
        main.API_IN_FLIGHT.clear()
        main.API_IN_FLIGHT.update(self.old_in_flight)
        main.API_EXPENSIVE_LIMITS.clear()
        main.API_EXPENSIVE_LIMITS.update(self.old_limits)

    def test_match_operation_routes_are_normalized(self):
        self.assertEqual(
            main._api_metric_route("/v1/matches/match-123/streams/check-now"),
            "/v1/matches/{match_id}/streams/check-now",
        )
        self.assertEqual(
            main._api_metric_route("/v1/matches/match-456/verify-now"),
            "/v1/matches/{match_id}/verify-now",
        )

    def test_metrics_track_average_max_and_server_errors(self):
        main._record_api_metric("/v1/matches", 200, 10)
        main._record_api_metric("/v1/matches", 503, 30)
        report = main.admin_api_performance()
        item = next(row for row in report["routes"] if row["route"] == "/v1/matches")
        self.assertEqual(item["requests"], 2)
        self.assertEqual(item["server_errors"], 1)
        self.assertEqual(item["average_duration_ms"], 20)
        self.assertEqual(item["max_duration_ms"], 30)
        self.assertEqual(report["scope"], "process_local_since_restart")

    def test_metrics_route_count_is_bounded(self):
        main.API_METRICS.clear()
        for index in range(main.API_METRICS_MAX_ROUTES + 10):
            main._record_api_metric(f"/route/{index}", 200, 1)
        self.assertLessEqual(len(main.API_METRICS), main.API_METRICS_MAX_ROUTES)

    def test_expensive_route_concurrency_limit_and_release(self):
        route = "/v1/matches/{match_id}/streams/check-now"
        main.API_EXPENSIVE_LIMITS[route] = 2
        self.assertTrue(main._try_acquire_api_slot(route))
        self.assertTrue(main._try_acquire_api_slot(route))
        self.assertFalse(main._try_acquire_api_slot(route))
        self.assertEqual(main.API_IN_FLIGHT[route], 2)
        main._release_api_slot(route)
        self.assertTrue(main._try_acquire_api_slot(route))
        main._release_api_slot(route)
        main._release_api_slot(route)
        self.assertNotIn(route, main.API_IN_FLIGHT)

    def test_unlimited_route_does_not_create_slot_state(self):
        route = "/v1/matches"
        self.assertTrue(main._try_acquire_api_slot(route))
        main._release_api_slot(route)
        self.assertNotIn(route, main.API_IN_FLIGHT)


if __name__ == "__main__":
    unittest.main()
