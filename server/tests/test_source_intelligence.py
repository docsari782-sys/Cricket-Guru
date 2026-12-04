import unittest

from app.source_intelligence import source_intelligence


class SourceIntelligenceTests(unittest.TestCase):
    def test_healthy_source_without_reports_keeps_high_score(self):
        result = source_intelligence("healthy", 0, 0, 0, 0)
        self.assertEqual(result["reliability_score"], 85)
        self.assertEqual(result["priority_advice"], "eligible_keep_admin_priority")
        self.assertTrue(result["priority_is_advisory"])

    def test_unhealthy_probe_is_never_recommended(self):
        result = source_intelligence("unhealthy", 0, 0, 0, 0)
        self.assertEqual(result["reliability_score"], 10)
        self.assertEqual(result["priority_advice"], "avoid_until_probe_recovers")

    def test_degraded_probe_requests_recheck(self):
        result = source_intelligence("degraded", 0, 0, 0, 0)
        self.assertEqual(result["priority_advice"], "monitor_and_recheck")

    def test_many_viewer_failures_reduce_score_but_remain_advisory(self):
        result = source_intelligence("healthy", 10, 5, 2, 0)
        self.assertLess(result["reliability_score"], 85)
        self.assertEqual(result["priority_advice"], "viewer_reports_weak_monitor")
        self.assertTrue(result["priority_is_advisory"])

    def test_recoveries_add_bounded_bonus(self):
        result = source_intelligence("healthy", 5, 0, 0, 20)
        self.assertEqual(result["reliability_score"], 95)

    def test_score_is_clamped_to_zero_to_one_hundred(self):
        low = source_intelligence("unhealthy", 100, 100, 100, 0)
        high = source_intelligence("healthy", 100, 0, 0, 1000)
        self.assertGreaterEqual(low["reliability_score"], 0)
        self.assertLessEqual(high["reliability_score"], 100)


if __name__ == "__main__":
    unittest.main()
