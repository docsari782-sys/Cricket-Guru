import unittest

from app.source_intelligence import (
    annotate_failover_candidate,
    assess_playback_failure_pattern,
    build_admin_review_proposals,
    build_priority_proposal,
    failover_recommendation_key,
    historical_domain_metrics,
    match_quality_metrics,
    predict_source_recovery,
    playback_duration_metrics,
    playback_runtime_metrics,
    playback_buffering_metrics,
    source_intelligence,
    simulate_failover_decision,
    decide_after_probe_recheck,
    summarize_ai_decision_trends,
    should_record_automated_probe_decision,
    probe_schedule_interval_seconds,
    advance_recovery_verification,
)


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

    def test_probe_failure_streak_reduces_score_independently_of_viewer_reports(self):
        clean = source_intelligence("healthy", 0, 0, 0, 0)
        repeated = source_intelligence(
            "healthy", 0, 0, 0, 0, consecutive_probe_failures=3,
        )
        self.assertEqual(clean["reliability_score"], 85)
        self.assertEqual(repeated["reliability_score"], 67)
        self.assertEqual(repeated["probe_failure_streak_penalty"], 18)
        self.assertEqual(repeated["consecutive_probe_failures"], 3)
        self.assertEqual(repeated["priority_advice"], "recheck_after_probe_failure_streak")

    def test_probe_failure_streak_penalty_is_bounded(self):
        result = source_intelligence(
            "healthy", 0, 0, 0, 0, consecutive_probe_failures=99,
        )
        self.assertEqual(result["probe_failure_streak_penalty"], 30)
        self.assertGreaterEqual(result["reliability_score"], 0)

    def test_reliability_confidence_reflects_actual_feedback_sample_count(self):
        low = source_intelligence("healthy", 0, 0, 0, 0)
        developing = source_intelligence("healthy", 5, 0, 0, 0)
        strong = source_intelligence("healthy", 20, 0, 0, 0)
        self.assertEqual(low["reliability_confidence"], "low")
        self.assertEqual(developing["reliability_confidence"], "developing")
        self.assertEqual(strong["reliability_confidence"], "strong")
        self.assertEqual(low["reliability_evidence_sample_count"], 0)


    def test_only_approved_enabled_fresh_healthy_source_is_viewer_eligible(self):
        cutoff = "2026-12-05T00:00:00+00:00"
        item = {
            "approved": 1, "enabled": 1, "health": "healthy",
            "checked_at": "2026-12-05T00:01:00+00:00",
        }
        result = annotate_failover_candidate(item, cutoff)
        self.assertTrue(result["viewer_eligible"])
        self.assertEqual(result["failover_advice"], "eligible_for_viewer_failover")

    def test_stale_or_unapproved_source_is_not_viewer_eligible(self):
        cutoff = "2026-12-05T00:00:00+00:00"
        stale = annotate_failover_candidate({
            "approved": 1, "enabled": 1, "health": "healthy",
            "checked_at": "2026-12-04T23:00:00+00:00",
        }, cutoff)
        unapproved = annotate_failover_candidate({
            "approved": 0, "enabled": 1, "health": "healthy",
            "checked_at": "2026-12-05T00:01:00+00:00",
        }, cutoff)
        self.assertFalse(stale["viewer_eligible"])
        self.assertEqual(stale["failover_advice"], "await_fresh_server_probe")
        self.assertFalse(unapproved["viewer_eligible"])
        self.assertEqual(unapproved["failover_advice"], "requires_admin_approval")

    def test_recommendation_order_prefers_eligible_then_health_and_score(self):
        eligible_low_score = {
            "viewer_eligible": True, "health": "healthy",
            "reliability_score": 40, "priority": 9, "source_id": "b",
        }
        eligible_high_score = {
            "viewer_eligible": True, "health": "healthy",
            "reliability_score": 90, "priority": 10, "source_id": "a",
        }
        degraded_high_score = {
            "viewer_eligible": False, "health": "degraded",
            "reliability_score": 99, "priority": 1, "source_id": "c",
        }
        ordered = sorted(
            [degraded_high_score, eligible_low_score, eligible_high_score],
            key=failover_recommendation_key,
        )
        self.assertEqual([x["source_id"] for x in ordered], ["a", "b", "c"])


    def test_playback_failure_assessment_requires_minimum_evidence(self):
        result = assess_playback_failure_pattern(4, 3, "healthy")
        self.assertEqual(result["failure_pattern"], "insufficient_evidence")
        self.assertEqual(result["recommended_action"], "collect_more_player_telemetry")
        self.assertEqual(result["switch_failure_rate_percent"], 75.0)
        self.assertTrue(result["advisory_only"])

    def test_playback_failure_assessment_flags_recurrent_failures(self):
        result = assess_playback_failure_pattern(10, 5, "healthy")
        self.assertEqual(result["switch_failure_rate_percent"], 50.0)
        self.assertEqual(result["failure_pattern"], "recurrent_switch_failures")
        self.assertEqual(result["recommended_action"], "request_admin_probe_recheck")
        self.assertEqual(result["failure_pattern_confidence"], "developing")
        self.assertFalse(result["source_state_changed"])

    def test_playback_failure_assessment_does_not_overreact_to_low_rate(self):
        result = assess_playback_failure_pattern(20, 2, "healthy")
        self.assertEqual(result["failure_pattern"], "no_recurrent_failure_signal")
        self.assertEqual(result["recommended_action"], "no_change")
        self.assertEqual(result["failure_pattern_confidence"], "strong")

    def test_playback_failure_assessment_clamps_inconsistent_counts(self):
        result = assess_playback_failure_pattern(5, 99, "degraded")
        self.assertEqual(result["switch_failure_count"], 5)
        self.assertEqual(result["switch_failure_rate_percent"], 100.0)

    def test_playback_duration_metrics_separate_recovery_and_failure(self):
        result = playback_duration_metrics([
            {"event": "recovered", "total_duration_ms": 90000, "average_duration_ms": 45000},
            {"event": "failed", "total_duration_ms": 20000, "average_duration_ms": 10000},
            {"event": "stalled", "total_duration_ms": 40000, "average_duration_ms": 20000},
        ])
        self.assertEqual(result["feedback_recovered_total_duration_ms"], 90000)
        self.assertEqual(result["feedback_recovered_average_duration_ms"], 45000)
        self.assertEqual(result["feedback_failure_total_duration_ms"], 60000)
        self.assertEqual(result["feedback_failure_average_duration_ms"], 15000)

    def test_playback_duration_metrics_handles_empty_data(self):
        result = playback_duration_metrics([])
        self.assertEqual(result["feedback_recovered_total_duration_ms"], 0)
        self.assertIsNone(result["feedback_recovered_average_duration_ms"])
        self.assertEqual(result["feedback_failure_total_duration_ms"], 0)
        self.assertIsNone(result["feedback_failure_average_duration_ms"])


    def test_admin_review_proposal_exposes_safe_probe_error_category_not_raw_error(self):
        proposals = build_admin_review_proposals([{
            "source_id": "timeout", "approved": True, "enabled": True,
            "health": "degraded", "checked_at": "fresh", "probe_stale": False,
            "last_error": "Request timed out for https://secret.example/live.m3u8?token=abc",
        }])
        self.assertEqual(proposals[0]["last_probe_error_category"], "timeout")
        self.assertEqual(proposals[0]["probe_evidence_status"], "fresh")
        self.assertNotIn("secret.example", str(proposals[0]))
        self.assertNotIn("token=abc", str(proposals[0]))

    def test_admin_review_proposal_categorizes_manifest_and_upstream_errors(self):
        proposals = build_admin_review_proposals([
            {"source_id": "manifest", "approved": True, "enabled": True,
             "health": "unhealthy", "last_error": "invalid m3u8 manifest"},
            {"source_id": "upstream", "approved": True, "enabled": True,
             "health": "degraded", "last_error": "HTTP 503 upstream unavailable"},
        ])
        categories = {item["source_id"]: item["last_probe_error_category"] for item in proposals}
        self.assertEqual(categories["manifest"], "manifest_validation")
        self.assertEqual(categories["upstream"], "upstream_server_error")

    def test_admin_review_proposal_flags_unapproved_source_without_approving_it(self):
        proposals = build_admin_review_proposals([{
            "source_id": "pending", "label": "Pending source", "approved": False,
            "enabled": True, "health": "healthy", "checked_at": "fresh",
            "consecutive_failures": 0,
        }])
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["recommended_action"], "admin_review_source_and_rights")
        self.assertIn("source_not_admin_approved", proposals[0]["reason_codes"])
        self.assertTrue(proposals[0]["requires_owner_decision"])
        self.assertFalse(proposals[0]["source_state_changed"])

    def test_admin_review_proposal_escalates_recurrent_player_failures(self):
        proposals = build_admin_review_proposals([{
            "source_id": "unstable", "approved": True, "enabled": True,
            "health": "healthy", "checked_at": "fresh", "consecutive_failures": 0,
            "player_switch_attempts": 10, "player_switch_failures": 5,
        }])
        self.assertEqual(proposals[0]["recommended_action"], "admin_probe_recheck")
        self.assertEqual(proposals[0]["urgency"], "high")
        self.assertIn("recurrent_player_switch_failures", proposals[0]["reason_codes"])
        self.assertEqual(proposals[0]["player_switch_failure_rate_percent"], 50.0)

    def test_admin_review_proposal_prioritizes_unhealthy_and_probe_streak(self):
        proposals = build_admin_review_proposals([
            {"source_id": "degraded", "approved": True, "enabled": True,
             "health": "degraded", "checked_at": "fresh", "consecutive_failures": 0},
            {"source_id": "critical", "approved": True, "enabled": True,
             "health": "unhealthy", "checked_at": "fresh", "consecutive_failures": 4},
        ])
        self.assertEqual(proposals[0]["source_id"], "critical")
        self.assertEqual(proposals[0]["urgency"], "critical")
        self.assertEqual(proposals[1]["source_id"], "degraded")

    def test_admin_review_proposal_ignores_sources_without_actionable_signals(self):
        proposals = build_admin_review_proposals([{
            "source_id": "stable", "approved": True, "enabled": True,
            "health": "healthy", "checked_at": "fresh", "consecutive_failures": 0,
            "player_switch_attempts": 10, "player_switch_failures": 1,
        }])
        self.assertEqual(proposals, [])

    def test_admin_review_proposal_flags_stale_probe_only_for_enabled_approved_source(self):
        proposals = build_admin_review_proposals([
            {"source_id": "stale", "approved": True, "enabled": True,
             "health": "healthy", "checked_at": "old", "probe_stale": True},
            {"source_id": "disabled", "approved": True, "enabled": False,
             "health": "healthy", "checked_at": "old", "probe_stale": True},
        ])
        self.assertEqual([item["source_id"] for item in proposals], ["stale"])
        self.assertIn("probe_evidence_stale", proposals[0]["reason_codes"])

    def test_priority_proposal_requires_two_qualified_viewer_sources(self):
        candidates = [
            {"viewer_eligible": True, "feedback_sample_count": 5,
             "source_id": "a", "priority": 100, "health": "healthy",
             "reliability_score": 90, "checked_at": "fresh"},
            {"viewer_eligible": True, "feedback_sample_count": 4,
             "source_id": "b", "priority": 200, "health": "healthy",
             "reliability_score": 99, "checked_at": "fresh"},
            {"viewer_eligible": False, "feedback_sample_count": 10,
             "source_id": "c", "priority": 300, "health": "degraded",
             "reliability_score": 100, "checked_at": "fresh"},
        ]
        self.assertEqual(build_priority_proposal(candidates), [])

    def test_priority_proposal_ranks_qualified_sources_and_preserves_slots(self):
        candidates = [
            {"viewer_eligible": True, "feedback_sample_count": 8,
             "source_id": "lower", "label": "Lower", "priority": 100,
             "health": "healthy", "reliability_score": 72, "checked_at": "fresh"},
            {"viewer_eligible": True, "feedback_sample_count": 12,
             "source_id": "higher", "label": "Higher", "priority": 300,
             "health": "healthy", "reliability_score": 94, "checked_at": "fresh"},
            {"viewer_eligible": False, "feedback_sample_count": 20,
             "source_id": "excluded", "priority": 200, "health": "degraded",
             "reliability_score": 99, "checked_at": "fresh"},
        ]
        proposal = build_priority_proposal(candidates)
        self.assertEqual([item["source_id"] for item in proposal], ["higher", "lower"])
        self.assertEqual([item["proposed_priority"] for item in proposal], [100, 300])
        self.assertEqual([item["previous_priority"] for item in proposal], [300, 100])


    def test_historical_domain_requires_three_other_matches_and_twenty_samples(self):
        index = {"cdn.example": [
            {"match_id": "m1", "event": "started", "amount": 8},
            {"match_id": "m2", "event": "recovered", "amount": 7},
            {"match_id": "m3", "event": "failed", "amount": 4},
        ]}
        result = historical_domain_metrics(index, "cdn.example", "current")
        self.assertFalse(result["historical_domain_qualified"])
        self.assertIsNone(result["historical_domain_score"])
        self.assertEqual(result["historical_domain_match_count"], 3)
        self.assertEqual(result["historical_domain_sample_count"], 19)

    def test_historical_domain_excludes_current_match_and_qualifies_other_matches(self):
        index = {"cdn.example": [
            {"match_id": "current", "event": "failed", "amount": 100},
            {"match_id": "m1", "event": "started", "amount": 8},
            {"match_id": "m2", "event": "recovered", "amount": 7},
            {"match_id": "m3", "event": "failed", "amount": 5},
        ]}
        result = historical_domain_metrics(index, "cdn.example", "current")
        self.assertTrue(result["historical_domain_qualified"])
        self.assertEqual(result["historical_domain_sample_count"], 20)
        self.assertEqual(result["historical_domain_match_count"], 3)
        self.assertEqual(result["historical_domain_score"], 66.7)

    def test_historical_score_adjustment_is_bounded_and_requires_evidence(self):
        no_history = source_intelligence(
            "healthy", 0, 0, 0, 0, historical_domain_score=100,
            historical_domain_sample_count=19, historical_domain_match_count=3,
        )
        high = source_intelligence(
            "healthy", 0, 0, 0, 0, historical_domain_score=100,
            historical_domain_sample_count=20, historical_domain_match_count=3,
        )
        low = source_intelligence(
            "healthy", 0, 0, 0, 0, historical_domain_score=0,
            historical_domain_sample_count=200, historical_domain_match_count=10,
        )
        self.assertEqual(no_history["historical_domain_adjustment"], 0)
        self.assertEqual(high["historical_domain_adjustment"], 8)
        self.assertEqual(low["historical_domain_adjustment"], -8)


    def test_match_quality_comparison_scores_only_with_five_samples(self):
        low = match_quality_metrics(
            3, 1, 0, 0, "healthy", True, True,
            "2026-12-05T00:01:00+00:00", "2026-12-05T00:00:00+00:00",
        )
        self.assertEqual(low["feedback_sample_count"], 4)
        self.assertIsNone(low["quality_score"])
        self.assertFalse(low["rankable"])
        self.assertEqual(low["confidence"], "low")

        qualified = match_quality_metrics(
            4, 1, 0, 0, "healthy", True, True,
            "2026-12-05T00:01:00+00:00", "2026-12-05T00:00:00+00:00",
        )
        self.assertEqual(qualified["quality_score"], 93)
        self.assertTrue(qualified["rankable"])
        self.assertEqual(qualified["confidence"], "developing")

    def test_playback_buffering_metrics_reports_only_measured_durations(self):
        measured = playback_buffering_metrics([
            {"event": "buffering_end", "amount": 6, "duration_samples": 6,
             "average_duration_ms": 1800.4, "max_duration_ms": 4200},
        ])
        self.assertEqual(measured["player_buffering_recoveries"], 6)
        self.assertEqual(measured["player_buffering_duration_sample_count"], 6)
        self.assertEqual(measured["player_buffering_average_duration_ms"], 1800)
        self.assertEqual(measured["player_buffering_max_duration_ms"], 4200)
        self.assertEqual(measured["player_buffering_duration_evidence"], "developing")

        missing = playback_buffering_metrics([
            {"event": "buffering_end", "amount": 3, "duration_samples": 0,
             "average_duration_ms": None, "max_duration_ms": None},
        ])
        self.assertEqual(missing["player_buffering_recoveries"], 3)
        self.assertIsNone(missing["player_buffering_average_duration_ms"])
        self.assertIsNone(missing["player_buffering_max_duration_ms"])
        self.assertEqual(missing["player_buffering_duration_evidence"], "low")

    def test_player_runtime_metrics_report_switch_success_only_when_observed(self):
        empty = playback_runtime_metrics([])
        self.assertEqual(empty["player_switch_attempts"], 0)
        self.assertIsNone(empty["player_switch_success_rate_percent"])
        self.assertEqual(empty["player_switch_evidence_confidence"], "low")

        observed = playback_runtime_metrics([
            {"event": "source_switch_start", "amount": 10},
            {"event": "source_switch_success", "amount": 8,
             "duration_samples": 7, "average_duration_ms": 2400.4,
             "max_duration_ms": 5100},
            {"event": "source_switch_failure", "amount": 2},
            {"event": "buffering_start", "amount": 4},
            {"event": "quality_fallback", "amount": 1},
        ])
        self.assertEqual(observed["player_switch_success_rate_percent"], 80.0)
        self.assertEqual(observed["player_switch_duration_sample_count"], 7)
        self.assertEqual(observed["player_switch_average_duration_ms"], 2400)
        self.assertEqual(observed["player_switch_max_duration_ms"], 5100)
        self.assertEqual(observed["player_switch_duration_evidence"], "developing")
        self.assertEqual(observed["player_buffering_starts"], 4)
        self.assertEqual(observed["player_switch_evidence_confidence"], "developing")

    def test_switch_duration_is_not_invented_without_success_event_samples(self):
        result = playback_runtime_metrics([
            {"event": "source_switch_start", "amount": 6},
            {"event": "source_switch_success", "amount": 5,
             "duration_samples": 0, "average_duration_ms": None,
             "max_duration_ms": None},
        ])
        self.assertEqual(result["player_switch_duration_sample_count"], 0)
        self.assertIsNone(result["player_switch_average_duration_ms"])
        self.assertIsNone(result["player_switch_max_duration_ms"])
        self.assertEqual(result["player_switch_duration_evidence"], "low")

    def test_quality_score_uses_player_switch_success_after_five_attempts(self):
        result = match_quality_metrics(
            0, 0, 0, 0, "healthy", True, True,
            "2026-12-05T00:01:00+00:00", "2026-12-05T00:00:00+00:00",
            player_switch_attempts=10, player_switch_successes=8,
            player_switch_failures=2,
        )
        self.assertEqual(result["quality_score"], 94)
        self.assertTrue(result["rankable"])
        self.assertEqual(result["quality_score_evidence"], "probe_and_player_switches")
        self.assertEqual(result["rank_evidence_sample_count"], 10)

    def test_player_switch_data_is_ignored_below_five_attempts(self):
        result = match_quality_metrics(
            0, 0, 0, 0, "healthy", True, True,
            "2026-12-05T00:01:00+00:00", "2026-12-05T00:00:00+00:00",
            player_switch_attempts=4, player_switch_successes=4,
        )
        self.assertIsNone(result["quality_score"])
        self.assertFalse(result["rankable"])
        self.assertEqual(result["player_switch_success_rate_percent"], 100.0)
        self.assertEqual(result["quality_score_evidence"], "insufficient")

    def test_match_quality_never_ranks_stale_unapproved_or_unhealthy_sources(self):
        common = ("2026-12-05T00:01:00+00:00", "2026-12-05T00:00:00+00:00")
        cases = [
            ("healthy", False, True, common[0]),
            ("healthy", True, False, common[0]),
            ("unhealthy", True, True, common[0]),
            ("healthy", True, True, "2026-12-04T23:00:00+00:00"),
        ]
        for health, approved, enabled, checked_at in cases:
            result = match_quality_metrics(
                8, 1, 1, 1, health, approved, enabled,
                checked_at, common[1],
            )
            self.assertFalse(result["viewer_eligible"])
            self.assertFalse(result["rankable"])

    def test_match_quality_reports_failure_rate_and_probe_health_separately(self):
        result = match_quality_metrics(
            10, 5, 5, 0, "degraded", True, True,
            "2026-12-05T00:01:00+00:00", "2026-12-05T00:00:00+00:00",
        )
        self.assertEqual(result["failure_rate_percent"], 50.0)
        self.assertEqual(result["probe_health_score"], 45)
        self.assertEqual(result["playback_success_score"], 50.0)
        self.assertEqual(result["quality_score"], 47)


    def test_recovery_prediction_requires_five_exact_match_feedback_samples(self):
        low = predict_source_recovery(2, 1, 0, 0, "healthy", 0)
        self.assertIsNone(low["recovery_prediction_score"])
        self.assertEqual(low["recovery_prediction_confidence"], "low")
        self.assertEqual(
            low["recovery_prediction_decision"],
            "insufficient_evidence_keep_priority",
        )

        qualified = predict_source_recovery(4, 1, 0, 0, "healthy", 0)
        self.assertEqual(qualified["recovery_prediction_score"], 40)
        self.assertEqual(qualified["recovery_prediction_confidence"], "developing")
        self.assertEqual(
            qualified["recovery_prediction_decision"],
            "low_recovery_likelihood_keep_as_last_resort",
        )

    def test_recovery_prediction_never_recommends_unhealthy_or_repeatedly_failing_source(self):
        unhealthy = predict_source_recovery(15, 0, 0, 5, "unhealthy", 0)
        repeated = predict_source_recovery(15, 0, 0, 5, "healthy", 3)
        self.assertEqual(
            unhealthy["recovery_prediction_decision"],
            "exclude_until_probe_recovers",
        )
        self.assertEqual(
            repeated["recovery_prediction_decision"],
            "exclude_until_probe_recovers",
        )
        self.assertEqual(unhealthy["recovery_prediction_score"], 0)
        self.assertEqual(repeated["recovery_prediction_score"], 48)

    def test_recovery_prediction_is_bounded_and_health_sensitive(self):
        healthy = predict_source_recovery(20, 0, 0, 10, "healthy", 0)
        degraded = predict_source_recovery(20, 0, 0, 10, "degraded", 0)
        self.assertGreaterEqual(healthy["recovery_prediction_score"], 0)
        self.assertLessEqual(healthy["recovery_prediction_score"], 100)
        self.assertGreater(
            healthy["recovery_prediction_score"],
            degraded["recovery_prediction_score"],
        )
        self.assertTrue(healthy["recovery_prediction_is_heuristic"])


    def test_failure_simulation_selects_only_next_eligible_exact_match_candidate(self):
        sources = [
            {"source_id": "primary", "label": "Primary", "priority": 10},
            {"source_id": "backup-a", "label": "Backup A", "priority": 20},
            {"source_id": "backup-b", "label": "Backup B", "priority": 30},
        ]
        result = simulate_failover_decision("network_timeout", sources)
        self.assertEqual(result["simulated_failed_source_id"], "primary")
        self.assertEqual(result["selected_backup_source_id"], "backup-a")
        self.assertEqual(result["decision"], "switch_to_backup")
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["mutations"])
        self.assertEqual(result["eligible_backup_count"], 2)

    def test_buffering_simulation_recommends_configured_quality_before_backup(self):
        result = simulate_failover_decision(
            "buffering_timeout",
            [{"source_id": "primary", "priority": 1},
             {"source_id": "backup", "priority": 2}],
        )
        self.assertEqual(result["trigger"], "buffering_timeout")
        self.assertEqual(
            result["steps"][1],
            "try_only_admin_configured_lower_quality_if_available",
        )
        self.assertEqual(result["selected_backup_source_id"], "backup")

    def test_failure_simulation_with_no_backup_fails_closed_without_mutation(self):
        result = simulate_failover_decision(
            "http_5xx", [{"source_id": "only", "priority": 1}]
        )
        self.assertEqual(result["decision"], "no_eligible_backup")
        self.assertIsNone(result["selected_backup_source_id"])
        self.assertFalse(result["mutations"])
        self.assertEqual(result["steps"][-1], "no_approved_healthy_fresh_backup")

    def test_failure_simulation_rejects_unknown_scenario(self):
        with self.assertRaises(ValueError):
            simulate_failover_decision("different_match", [])


    def test_probe_decision_marks_recovery_without_mutating_source(self):
        result = decide_after_probe_recheck("healthy", "unhealthy", 0)
        self.assertEqual(result["decision"], "recovered")
        self.assertEqual(result["recommended_next_action"], "monitor_and_collect_playback_telemetry")
        self.assertTrue(result["advisory_only"])
        self.assertFalse(result["source_state_changed"])
        self.assertFalse(result["approval_changed"])

    def test_probe_decision_requests_owner_review_for_repeated_unhealthy_source(self):
        result = decide_after_probe_recheck("unhealthy", "degraded", 3, "timeout")
        self.assertEqual(result["decision"], "unhealthy")
        self.assertEqual(result["urgency"], "critical")
        self.assertEqual(result["recommended_next_action"], "request_owner_source_review")
        self.assertTrue(result["requires_owner_decision_for_source_changes"])

    def test_probe_decision_does_not_bypass_upstream_access_controls(self):
        result = decide_after_probe_recheck("degraded", "healthy", 1, "upstream_client_error")
        self.assertEqual(result["recommended_next_action"], "request_owner_availability_and_rights_review")
        self.assertFalse(result["enabled_state_changed"])
        self.assertFalse(result["priority_changed"])

    def test_probe_decision_treats_missing_health_as_inconclusive(self):
        result = decide_after_probe_recheck(None, "unknown", 0)
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(result["recommended_next_action"], "collect_more_probe_evidence")
        self.assertEqual(result["confidence"], "low")


    def test_decision_trends_require_minimum_samples(self):
        result = summarize_ai_decision_trends([
            {"source_id": "s1", "created_at": "2026-01-01T00:00:00Z",
             "decision": {"decision": "unhealthy", "urgency": "high"}}
        ])
        self.assertEqual(result["trend"], "insufficient_evidence")
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["recommended_next_action"], "collect_more_decision_evidence")
        self.assertFalse(result["source_state_changed"])

    def test_decision_trends_detect_worsening_only_with_enough_samples(self):
        outcomes = ["healthy", "healthy", "healthy", "degraded", "unhealthy", "unhealthy"]
        rows = [
            {"source_id": "s1", "created_at": f"2026-01-01T00:0{i}:00Z",
             "decision": {"decision": outcome, "urgency": "critical" if outcome == "unhealthy" else "normal"}}
            for i, outcome in enumerate(outcomes)
        ]
        result = summarize_ai_decision_trends(rows)
        self.assertEqual(result["trend"], "worsening")
        self.assertEqual(result["confidence"], "developing")
        self.assertEqual(result["decision_counts"]["unhealthy"], 2)
        self.assertEqual(result["recommended_next_action"], "prioritize_owner_review_of_recurring_failures")
        self.assertFalse(result["approval_changed"])
        self.assertFalse(result["priority_changed"])

    def test_decision_trends_detect_improvement_and_group_sources(self):
        outcomes = ["unhealthy", "degraded", "unhealthy", "healthy", "recovered", "healthy"]
        rows = [
            {"source_id": "source-a" if i < 4 else "source-b",
             "created_at": f"2026-01-01T00:0{i}:00Z",
             "decision": {"decision": outcome, "urgency": "high" if outcome in {"unhealthy", "degraded"} else "normal"}}
            for i, outcome in enumerate(outcomes)
        ]
        result = summarize_ai_decision_trends(rows)
        self.assertEqual(result["trend"], "improving")
        self.assertEqual(result["sample_count"], 6)
        self.assertEqual(len(result["sources"]), 2)
        self.assertFalse(result["enabled_state_changed"])


    def test_automated_probe_decisions_are_recorded_on_change(self):
        previous = {"decision": "healthy", "urgency": "normal",
                    "recommended_next_action": "monitor_and_collect_playback_telemetry",
                    "current_health": "healthy", "error_category": None}
        changed = dict(previous, decision="degraded", current_health="degraded", urgency="high")
        self.assertTrue(should_record_automated_probe_decision(
            previous, changed, "2026-01-01T00:00:00+00:00", "2026-01-01T00:01:00+00:00"
        ))

    def test_automated_probe_decisions_are_throttled_until_interval(self):
        same = {"decision": "healthy", "urgency": "normal",
                "recommended_next_action": "monitor_and_collect_playback_telemetry",
                "current_health": "healthy", "error_category": None}
        self.assertFalse(should_record_automated_probe_decision(
            same, same, "2026-01-01T00:00:00+00:00", "2026-01-01T00:10:00+00:00"
        ))
        self.assertTrue(should_record_automated_probe_decision(
            same, same, "2026-01-01T00:00:00+00:00", "2026-01-01T00:15:00+00:00"
        ))


    def test_probe_schedule_is_faster_for_degraded_and_recovered_sources(self):
        self.assertEqual(probe_schedule_interval_seconds({"decision": "degraded"}), 300)
        self.assertEqual(probe_schedule_interval_seconds({"decision": "recovered"}), 300)
        self.assertEqual(probe_schedule_interval_seconds({"decision": "healthy"}), 900)

    def test_probe_schedule_backs_off_for_upstream_availability_errors(self):
        self.assertEqual(probe_schedule_interval_seconds({
            "decision": "unhealthy", "error_category": "upstream_client_error"
        }), 1800)
        self.assertEqual(probe_schedule_interval_seconds({
            "decision": "unhealthy", "error_category": "upstream_server_error"
        }), 1800)
        self.assertEqual(probe_schedule_interval_seconds({"decision": "unhealthy"}), 600)



    def test_recovery_verification_requires_two_consecutive_successes(self):
        first = advance_recovery_verification(None, 0, "unhealthy", "healthy", True)
        self.assertEqual(first["status"], "pending_verification")
        second = advance_recovery_verification(
            first["status"], first["successful_probes"], "healthy", "healthy", True
        )
        self.assertEqual(second["status"], "verified")
        self.assertTrue(second["verified"])

    def test_recovery_verification_fails_when_followup_probe_fails(self):
        first = advance_recovery_verification(None, 0, "degraded", "healthy", True)
        failed = advance_recovery_verification(
            first["status"], first["successful_probes"], "healthy", "degraded", False
        )
        self.assertEqual(failed["status"], "verification_failed")
        self.assertFalse(failed["verified"])

    def test_verified_recovery_is_marked_regressed_after_later_failure(self):
        result = advance_recovery_verification("verified", 2, "healthy", "degraded", False)
        self.assertEqual(result["status"], "regressed")
        self.assertFalse(result["verified"])

    def test_recovery_verification_does_not_start_without_recovery_transition(self):
        result = advance_recovery_verification(None, 0, "healthy", "healthy", True)
        self.assertEqual(result["status"], "not_required")
        self.assertEqual(result["successful_probes"], 0)



    def test_live_match_health_probes_are_at_most_two_minutes_apart(self):
        healthy = probe_schedule_interval_seconds({"decision": "healthy"}, "live")
        inconclusive = probe_schedule_interval_seconds({"decision": "inconclusive"}, "live")
        self.assertEqual(healthy, 120)
        self.assertEqual(inconclusive, 120)

    def test_live_match_failure_or_recovery_is_rechecked_within_one_minute(self):
        for outcome in ("degraded", "recovered", "unhealthy"):
            with self.subTest(outcome=outcome):
                self.assertEqual(
                    probe_schedule_interval_seconds({"decision": outcome}, "live"), 60
                )

    def test_live_provider_denials_are_backed_off_not_hammered(self):
        self.assertEqual(
            probe_schedule_interval_seconds({
                "decision": "unhealthy", "error_category": "upstream_server_error"
            }, "live"),
            1800,
        )

    def test_non_live_probe_schedule_keeps_existing_backoff(self):
        self.assertEqual(probe_schedule_interval_seconds({"decision": "healthy"}, "upcoming"), 900)
        self.assertEqual(probe_schedule_interval_seconds({"decision": "degraded"}, "upcoming"), 300)

if __name__ == "__main__":
    unittest.main()
