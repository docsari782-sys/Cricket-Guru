"""Advisory reliability scoring for stream source ordering.

This module never changes source approval, enabled state, or stored priority.
"""
from __future__ import annotations


def source_intelligence(probe_health: str, sample_count: int,
                        failed: int, stalled: int, recovered: int,
                        historical_domain_score: float | None = None,
                        historical_domain_sample_count: int = 0,
                        historical_domain_match_count: int = 0,
                        consecutive_probe_failures: int = 0) -> dict:
    """Return a bounded advisory score and recommendation from probe + telemetry."""
    health = (probe_health or "pending").lower()
    base = {
        "healthy": 85,
        "pending": 50,
        "degraded": 35,
        "unhealthy": 10,
    }.get(health, 40)

    samples = max(0, int(sample_count or 0))
    failures = max(0, int(failed or 0)) + max(0, int(stalled or 0))
    recoveries = max(0, int(recovered or 0))
    penalty = 0
    if samples:
        penalty = round(35 * min(1.0, failures / samples)) if samples >= 5 else round(
            15 * min(1.0, failures / samples)
        )
    recovery_bonus = min(10, recoveries * 2) if samples >= 3 else 0
    probe_failure_streak = max(0, min(10, int(consecutive_probe_failures or 0)))
    # A recent probe-failure streak is independent evidence from Viewer telemetry.
    # It is deliberately bounded and never overrides current probe health.
    streak_penalty = min(30, probe_failure_streak * 6)
    score = max(0, min(100, base - penalty - streak_penalty + recovery_bonus))
    history_qualified = (
        historical_domain_score is not None
        and int(historical_domain_sample_count or 0) >= 20
        and int(historical_domain_match_count or 0) >= 3
    )
    history_adjustment = 0
    if history_qualified:
        # Cross-match domain history is deliberately weak: at most +/- 8 points.
        history_adjustment = round(
            max(-8.0, min(8.0, (float(historical_domain_score) - 50.0) * 0.16))
        )
        score = max(0, min(100, score + history_adjustment))

    if health == "unhealthy":
        advice = "avoid_until_probe_recovers"
    elif health == "degraded":
        advice = "monitor_and_recheck"
    elif probe_failure_streak >= 2:
        advice = "recheck_after_probe_failure_streak"
    elif samples >= 5 and failures / max(samples, 1) >= 0.6:
        advice = "viewer_reports_weak_monitor"
    elif health == "healthy":
        advice = "eligible_keep_admin_priority"
    else:
        advice = "collect_more_health_data"

    return {
        "reliability_score": score,
        "priority_advice": advice,
        "priority_is_advisory": True,
        "historical_domain_adjustment": history_adjustment,
        "historical_domain_used": history_qualified,
        "consecutive_probe_failures": probe_failure_streak,
        "probe_failure_streak_penalty": streak_penalty,
        "reliability_confidence": (
            "strong" if samples >= 20 else
            "developing" if samples >= 5 else
            "low"
        ),
        "reliability_evidence_sample_count": samples,
    }


def annotate_failover_candidate(item: dict, freshness_cutoff: str) -> dict:
    """Add exact-match viewer eligibility and an operator-facing next step."""
    approved = bool(item.get("approved"))
    enabled = bool(item.get("enabled"))
    health = str(item.get("health") or "pending").lower()
    checked_at = item.get("checked_at")
    fresh = bool(checked_at and checked_at >= freshness_cutoff)
    item["viewer_eligible"] = bool(
        approved and enabled and health == "healthy" and fresh
    )
    if not approved:
        advice = "requires_admin_approval"
    elif health == "unhealthy":
        advice = "exclude_until_probe_recovers"
    elif health == "degraded":
        advice = "backup_candidate_after_recheck"
    elif item["viewer_eligible"]:
        advice = "eligible_for_viewer_failover"
    else:
        advice = "await_fresh_server_probe"
    item["failover_advice"] = advice
    return item


def failover_recommendation_key(item: dict) -> tuple:
    """Stable advisory sort; does not persist or alter provider priority."""
    health_rank = {"healthy": 0, "degraded": 1, "pending": 2, "unhealthy": 3}
    return (
        0 if item.get("viewer_eligible") else 1,
        health_rank.get(str(item.get("health") or "pending").lower(), 4),
        -int(item.get("reliability_score") or 0),
        int(item.get("priority") or 0),
        str(item.get("source_id") or ""),
    )



def playback_duration_metrics(rows) -> dict:
    """Summarize bounded per-event duration aggregates for operator diagnostics."""
    by_event = {str(row["event"]): dict(row) for row in rows}
    recovered = by_event.get("recovered")
    failed = by_event.get("failed")
    stalled = by_event.get("stalled")
    recovered_total = int((recovered or {}).get("total_duration_ms") or 0)
    failure_total = sum(
        int((item or {}).get("total_duration_ms") or 0)
        for item in (failed, stalled)
    )
    recovered_avg = (recovered or {}).get("average_duration_ms")
    failure_avgs = [
        float(item["average_duration_ms"])
        for item in (failed, stalled)
        if item is not None and item.get("average_duration_ms") is not None
    ]
    return {
        "feedback_recovered_total_duration_ms": recovered_total,
        "feedback_recovered_average_duration_ms": (
            round(float(recovered_avg)) if recovered_avg is not None else None
        ),
        "feedback_failure_total_duration_ms": failure_total,
        "feedback_failure_average_duration_ms": (
            round(sum(failure_avgs) / len(failure_avgs)) if failure_avgs else None
        ),
    }


def build_priority_proposal(candidates: list[dict], minimum_feedback_samples: int = 5) -> list[dict]:
    """Build an admin-review proposal from fresh, approved, healthy exact-match sources."""
    eligible = [
        dict(item) for item in candidates
        if item.get("viewer_eligible")
        and int(item.get("feedback_sample_count") or 0) >= minimum_feedback_samples
    ]
    if len(eligible) < 2:
        return []

    ranked = sorted(eligible, key=failover_recommendation_key)
    # Reuse the existing priority slots so excluded/unapproved sources retain
    # their positions and no new priority collision is introduced.
    slots = sorted(int(item.get("priority") or 0) for item in ranked)
    proposal = []
    for item, proposed_priority in zip(ranked, slots):
        proposal.append({
            "source_id": str(item["source_id"]),
            "label": str(item.get("label") or item["source_id"]),
            "previous_priority": int(item.get("priority") or 0),
            "proposed_priority": proposed_priority,
            "reliability_score": int(item.get("reliability_score") or 0),
            "feedback_sample_count": int(item.get("feedback_sample_count") or 0),
            "historical_domain": str(item.get("historical_domain") or ""),
            "historical_domain_score": item.get("historical_domain_score"),
            "historical_domain_sample_count": int(item.get("historical_domain_sample_count") or 0),
            "historical_domain_match_count": int(item.get("historical_domain_match_count") or 0),
            "historical_domain_used": bool(item.get("historical_domain_used")),
            "health": str(item.get("health") or "pending"),
            "checked_at": str(item.get("checked_at") or ""),
        })
    return proposal


def historical_domain_metrics(index: dict, domain: str | None,
                              exclude_match_id: str,
                              minimum_matches: int = 3,
                              minimum_samples: int = 20) -> dict:
    """Aggregate domain-level history while excluding the current match."""
    if not domain or domain not in index:
        rows = []
    else:
        rows = [
            row for row in index[domain]
            if str(row.get("match_id")) != str(exclude_match_id)
        ]
    totals = {"started": 0, "recovered": 0, "failed": 0, "stalled": 0}
    match_ids = set()
    for row in rows:
        event = str(row.get("event") or "")
        if event in totals:
            totals[event] += max(0, int(row.get("amount") or 0))
            if int(row.get("amount") or 0) > 0:
                match_ids.add(str(row.get("match_id")))
    samples = sum(totals.values())
    matches = len(match_ids)
    positive = totals["started"] + totals["recovered"]
    negative = totals["failed"] + totals["stalled"]
    qualified = samples >= minimum_samples and matches >= minimum_matches
    score = round(100.0 * (positive + 5) / (samples + 10), 1) if qualified else None
    return {
        "historical_domain": domain or "",
        "historical_domain_sample_count": samples,
        "historical_domain_match_count": matches,
        "historical_domain_score": score,
        "historical_domain_qualified": qualified,
        "historical_domain_events": totals,
    }


def match_quality_metrics(started: int, stalled: int, failed: int,
                          recovered: int, probe_health: str,
                          approved: bool, enabled: bool,
                          checked_at: str | None, freshness_cutoff: str,
                          player_switch_attempts: int = 0,
                          player_switch_successes: int = 0,
                          player_switch_failures: int = 0) -> dict:
    """Compare source telemetry within one exact match; confidence-gate viewer evidence."""
    counts = {
        "started": max(0, int(started or 0)),
        "stalled": max(0, int(stalled or 0)),
        "failed": max(0, int(failed or 0)),
        "recovered": max(0, int(recovered or 0)),
    }
    samples = sum(counts.values())
    failures = counts["failed"] + counts["stalled"]
    positive = counts["started"] + counts["recovered"]
    playback_score = round(100.0 * positive / samples, 1) if samples else None
    failure_rate = round(100.0 * failures / samples, 1) if samples else None
    health = str(probe_health or "pending").lower()
    health_score = {"healthy": 100, "degraded": 45, "pending": 30, "unhealthy": 0}.get(health, 20)
    confidence = "strong" if samples >= 20 else "developing" if samples >= 5 else "low"
    switch_attempts = max(0, int(player_switch_attempts or 0))
    switch_successes = max(0, int(player_switch_successes or 0))
    switch_failures = max(0, int(player_switch_failures or 0))
    switch_rate = (
        round(100.0 * switch_successes / switch_attempts, 1)
        if switch_attempts else None
    )
    # Player telemetry contributes only after five real switch attempts.
    # Without that evidence, preserve the existing probe + feedback score.
    if switch_attempts >= 5 and switch_rate is not None:
        if samples >= 5 and playback_score is not None:
            quality_score = round(
                health_score * 0.50 + playback_score * 0.25 + switch_rate * 0.25
            )
        else:
            quality_score = round(health_score * 0.70 + switch_rate * 0.30)
    else:
        quality_score = (
            round(health_score * 0.65 + playback_score * 0.35)
            if samples >= 5 and playback_score is not None else None
        )
    rank_evidence_samples = max(samples, switch_attempts if switch_attempts >= 5 else 0)
    fresh = bool(checked_at and checked_at >= freshness_cutoff)
    viewer_eligible = bool(approved and enabled and health == "healthy" and fresh)
    rankable = bool(viewer_eligible and quality_score is not None)
    return {
        "feedback_sample_count": samples,
        "feedback_started": counts["started"],
        "feedback_stalled": counts["stalled"],
        "feedback_failed": counts["failed"],
        "feedback_recovered": counts["recovered"],
        "playback_success_score": playback_score,
        "failure_rate_percent": failure_rate,
        "probe_health_score": health_score,
        "quality_score": quality_score,
        "confidence": confidence,
        "probe_fresh": fresh,
        "viewer_eligible": viewer_eligible,
        "rankable": bool(viewer_eligible and quality_score is not None),
        "player_switch_attempts": switch_attempts,
        "player_switch_successes": switch_successes,
        "player_switch_failures": switch_failures,
        "player_switch_success_rate_percent": switch_rate,
        "player_switch_evidence_confidence": (
            "strong" if switch_attempts >= 20 else
            "developing" if switch_attempts >= 5 else "low"
        ),
        "quality_score_evidence": (
            "probe_feedback_and_player_switches" if switch_attempts >= 5 and samples >= 5 else
            "probe_and_player_switches" if switch_attempts >= 5 else
            "probe_and_viewer_feedback" if samples >= 5 else "insufficient"
        ),
        "rank_evidence_sample_count": rank_evidence_samples,
    }




def assess_playback_failure_pattern(switch_attempts: int, switch_failures: int,
                                   probe_health: str = "unknown") -> dict:
    """Classify repeated Player switch failures without changing source state."""
    attempts = max(0, int(switch_attempts or 0))
    failures = min(attempts, max(0, int(switch_failures or 0)))
    rate = round(failures * 100.0 / attempts, 1) if attempts else None
    health = str(probe_health or "unknown").lower()
    confidence = "strong" if attempts >= 20 else "developing" if attempts >= 5 else "low"
    if attempts < 5:
        status, recommendation = "insufficient_evidence", "collect_more_player_telemetry"
    elif failures >= 3 and rate is not None and rate >= 40:
        status, recommendation = "recurrent_switch_failures", "request_admin_probe_recheck"
    elif failures >= 2 and rate is not None and rate >= 20:
        status, recommendation = "watch", "monitor_source_and_recheck"
    else:
        status, recommendation = "no_recurrent_failure_signal", "no_change"
    return {
        "switch_attempt_count": attempts,
        "switch_failure_count": failures,
        "switch_failure_rate_percent": rate,
        "failure_pattern": status,
        "failure_pattern_confidence": confidence,
        "probe_health_at_assessment": health,
        "recommended_action": recommendation,
        "advisory_only": True,
        "source_state_changed": False,
    }


def build_admin_review_proposals(candidates: list[dict]) -> list[dict]:
    """Create explainable, read-only Admin review proposals from exact-match evidence."""
    proposals = []
    for item in candidates:
        reasons = []
        health = str(item.get("health") or "unknown").lower()
        failures = max(0, int(item.get("consecutive_failures") or 0))
        assessment = item.get("playback_failure_assessment") or assess_playback_failure_pattern(
            item.get("player_switch_attempts") or 0,
            item.get("player_switch_failures") or 0,
            health,
        )
        action = None
        urgency = "normal"
        if not bool(item.get("approved")):
            reasons.append("source_not_admin_approved")
            action = "admin_review_source_and_rights"
            urgency = "high"
        if health == "unhealthy":
            reasons.append("latest_probe_unhealthy")
            action = "admin_probe_recheck"
            urgency = "critical"
        elif health == "degraded":
            reasons.append("latest_probe_degraded")
            action = "admin_probe_recheck"
            urgency = "high"
        if failures >= 2:
            reasons.append("consecutive_probe_failures")
            action = "admin_probe_recheck"
            urgency = "critical" if failures >= 4 or health == "unhealthy" else "high"
        if assessment.get("failure_pattern") == "recurrent_switch_failures":
            reasons.append("recurrent_player_switch_failures")
            action = "admin_probe_recheck"
            urgency = "critical" if health == "unhealthy" or failures >= 4 else "high"
        elif assessment.get("failure_pattern") == "watch":
            reasons.append("player_switch_failures_need_monitoring")
            if action is None:
                action = "monitor_source"
        if bool(item.get("probe_stale")) and bool(item.get("approved")) and bool(item.get("enabled")):
            reasons.append("probe_evidence_stale")
            if action is None:
                action = "admin_probe_recheck"
                urgency = "high"
        if action is None:
            continue
        error_text = str(item.get("last_error") or "").lower()
        if any(token in error_text for token in ("timeout", "timed out")):
            error_category = "timeout"
        elif any(token in error_text for token in ("dns", "name resolution", "resolve host")):
            error_category = "dns_or_network"
        elif any(token in error_text for token in ("tls", "ssl", "certificate")):
            error_category = "tls_certificate"
        elif any(token in error_text for token in ("manifest", "m3u8", "mpd", "playlist")):
            error_category = "manifest_validation"
        elif any(token in error_text for token in ("http 4", "status 4", "403", "404")):
            error_category = "upstream_client_error"
        elif any(token in error_text for token in ("http 5", "status 5", "502", "503", "504")):
            error_category = "upstream_server_error"
        elif error_text:
            error_category = "other_probe_error"
        else:
            error_category = None
        proposals.append({
            "source_id": str(item.get("source_id") or ""),
            "label": str(item.get("label") or item.get("source_id") or "Source"),
            "recommended_action": action,
            "urgency": urgency,
            "reason_codes": reasons,
            "health": health,
            "approved": bool(item.get("approved")),
            "enabled": bool(item.get("enabled")),
            "checked_at": item.get("checked_at"),
            "probe_evidence_status": "stale" if bool(item.get("probe_stale")) else ("fresh" if item.get("checked_at") else "missing"),
            "last_probe_error_category": error_category,
            "consecutive_probe_failures": failures,
            "player_switch_attempts": int(assessment.get("switch_attempt_count") or 0),
            "player_switch_failures": int(assessment.get("switch_failure_count") or 0),
            "player_switch_failure_rate_percent": assessment.get("switch_failure_rate_percent"),
            "failure_pattern": assessment.get("failure_pattern"),
            "failure_pattern_confidence": assessment.get("failure_pattern_confidence"),
            "evidence_scope": "exact_match_only",
            "requires_owner_decision": True,
            "source_state_changed": False,
        })
    order = {"critical": 0, "high": 1, "normal": 2}
    return sorted(proposals, key=lambda row: (order.get(row["urgency"], 3), row["source_id"]))


def playback_buffering_metrics(rows) -> dict:
    """Summarize client-measured buffering recovery; absent samples stay null."""
    events = {str(row["event"]): dict(row) for row in rows}
    ended = events.get("buffering_end") or {}
    samples = max(0, int(ended.get("duration_samples") or 0))
    average = ended.get("average_duration_ms")
    maximum = ended.get("max_duration_ms")
    return {
        "player_buffering_recoveries": max(0, int(ended.get("amount") or 0)),
        "player_buffering_duration_sample_count": samples,
        "player_buffering_average_duration_ms": (
            round(float(average)) if average is not None else None
        ),
        "player_buffering_max_duration_ms": (
            int(maximum) if maximum is not None else None
        ),
        "player_buffering_duration_evidence": (
            "developing" if samples >= 5 else "low"
        ),
    }


def playback_runtime_metrics(rows) -> dict:
    """Summarize exact-match Player recovery events without inferring missing telemetry."""
    events = {str(row["event"]): dict(row) for row in rows}
    def amount(name):
        return max(0, int((events.get(name) or {}).get("amount") or 0))
    attempts = amount("source_switch_start")
    successes = amount("source_switch_success")
    failures = amount("source_switch_failure")
    successful_switch = events.get("source_switch_success") or {}
    duration_samples = max(0, int(successful_switch.get("duration_samples") or 0))
    average_duration = successful_switch.get("average_duration_ms")
    maximum_duration = successful_switch.get("max_duration_ms")
    return {
        "player_buffering_starts": amount("buffering_start"),
        "player_switch_attempts": attempts,
        "player_switch_successes": successes,
        "player_switch_failures": failures,
        "player_quality_fallbacks": amount("quality_fallback"),
        "player_switch_success_rate_percent": (
            round(successes * 100.0 / attempts, 1) if attempts else None
        ),
        "player_switch_duration_sample_count": duration_samples,
        "player_switch_average_duration_ms": (
            round(float(average_duration)) if average_duration is not None else None
        ),
        "player_switch_max_duration_ms": (
            int(maximum_duration) if maximum_duration is not None else None
        ),
        "player_switch_duration_evidence": (
            "developing" if duration_samples >= 5 else "low"
        ),
        "player_switch_evidence_confidence": (
            "strong" if attempts >= 20 else "developing" if attempts >= 5 else "low"
        ),
    }


def predict_source_recovery(started: int, stalled: int, failed: int,
                            recovered: int, probe_health: str,
                            consecutive_failures: int = 0) -> dict:
    """Heuristic recovery likelihood from exact-match evidence; never a guarantee."""
    counts = {
        "started": max(0, int(started or 0)),
        "stalled": max(0, int(stalled or 0)),
        "failed": max(0, int(failed or 0)),
        "recovered": max(0, int(recovered or 0)),
    }
    samples = sum(counts.values())
    negative = counts["stalled"] + counts["failed"]
    recovery_events = counts["recovered"]
    health = str(probe_health or "pending").lower()
    failures_now = max(0, int(consecutive_failures or 0))

    # Bayesian-style smoothing prevents tiny samples from producing extreme rates.
    recovery_probability = round(
        100.0 * (recovery_events + 2) / (recovery_events + negative + 4), 1
    )
    health_factor = {"healthy": 1.0, "degraded": 0.65, "pending": 0.45, "unhealthy": 0.0}.get(health, 0.35)
    penalty = min(45, failures_now * 10)
    prediction = round(max(0.0, min(100.0, recovery_probability * health_factor - penalty)))
    confidence = "strong" if samples >= 20 else "developing" if samples >= 5 else "low"

    if health == "unhealthy" or failures_now >= 3:
        decision = "exclude_until_probe_recovers"
    elif samples < 5:
        decision = "insufficient_evidence_keep_priority"
    elif health != "healthy":
        decision = "recheck_before_failover"
    elif prediction >= 70:
        decision = "preferred_recovery_candidate"
    elif prediction >= 45:
        decision = "eligible_secondary_candidate"
    else:
        decision = "low_recovery_likelihood_keep_as_last_resort"

    return {
        "recovery_prediction_score": prediction if samples >= 5 else None,
        "recovery_prediction_confidence": confidence,
        "recovery_prediction_samples": samples,
        "recovery_prediction_decision": decision,
        "recovery_prediction_is_heuristic": True,
    }


SIMULATION_SCENARIOS = {
    "network_timeout": {
        "error_code": "network_timeout",
        "failure_signal": "request_or_manifest_timeout",
        "recovery_action": "try_next_approved_healthy_source",
    },
    "http_5xx": {
        "error_code": "server_http_error",
        "failure_signal": "upstream_server_error",
        "recovery_action": "try_next_approved_healthy_source",
    },
    "buffering_timeout": {
        "error_code": "buffering_timeout",
        "failure_signal": "playback_stall_timeout",
        "recovery_action": "try_lower_configured_quality_then_next_source",
    },
    "decoder_error": {
        "error_code": "decoder_error",
        "failure_signal": "media_decoder_failure",
        "recovery_action": "try_next_approved_healthy_source",
    },
}


def simulate_failover_decision(scenario: str, sources: list[dict]) -> dict:
    """Dry-run recovery decision; never changes source state or contacts stream URLs."""
    if scenario not in SIMULATION_SCENARIOS:
        raise ValueError("Unsupported simulation scenario")
    ordered = sorted(
        [dict(item) for item in sources],
        key=lambda item: (int(item.get("priority") or 0), str(item.get("source_id") or "")),
    )
    if not ordered:
        return {
            "scenario": scenario,
            "trigger": SIMULATION_SCENARIOS[scenario]["error_code"],
            "decision": "no_eligible_backup",
            "selected_backup_source_id": None,
            "eligible_backup_count": 0,
            "steps": ["simulated_failure_detected", "no_approved_healthy_fresh_backup"],
            "dry_run": True,
            "mutations": False,
        }
    failed_source = ordered[0]
    backups = ordered[1:]
    selected = backups[0] if backups else None
    steps = ["simulated_failure_detected"]
    if scenario == "buffering_timeout":
        steps.append("try_only_admin_configured_lower_quality_if_available")
    if selected:
        steps.extend(["skip_simulated_failed_source", "select_next_approved_healthy_fresh_backup"])
    else:
        steps.append("no_approved_healthy_fresh_backup")
    return {
        "scenario": scenario,
        "trigger": SIMULATION_SCENARIOS[scenario]["error_code"],
        "failure_signal": SIMULATION_SCENARIOS[scenario]["failure_signal"],
        "recovery_action": SIMULATION_SCENARIOS[scenario]["recovery_action"],
        "simulated_failed_source_id": failed_source.get("source_id"),
        "decision": "switch_to_backup" if selected else "no_eligible_backup",
        "selected_backup_source_id": selected.get("source_id") if selected else None,
        "selected_backup_label": selected.get("label") if selected else None,
        "eligible_backup_count": len(backups),
        "steps": steps,
        "dry_run": True,
        "mutations": False,
    }


def decide_after_probe_recheck(
    health: str,
    previous_health: str,
    consecutive_failures: int,
    error_category: str | None = None,
    evidence_basis: str = "single_owner_requested_probe",
) -> dict:
    """Recommend a bounded next step from one measured probe; never mutate source state."""
    current = str(health or "unknown").lower()
    previous = str(previous_health or "unknown").lower()
    failures = max(0, int(consecutive_failures or 0))
    category = str(error_category or "").lower() or None

    if current == "healthy":
        decision = "recovered" if previous in {"degraded", "unhealthy"} else "healthy"
        action = "monitor_and_collect_playback_telemetry"
        urgency = "normal"
    elif current == "degraded":
        decision = "degraded"
        action = "schedule_owner_visible_recheck_after_backoff"
        urgency = "high" if failures >= 2 else "normal"
    elif current == "unhealthy":
        decision = "unhealthy"
        action = "request_owner_source_review"
        urgency = "critical" if failures >= 3 else "high"
    else:
        decision = "inconclusive"
        action = "collect_more_probe_evidence"
        urgency = "normal"

    if category in {"upstream_client_error", "upstream_server_error"}:
        action = "request_owner_availability_and_rights_review"
        urgency = "high" if current != "unhealthy" else urgency

    return {
        "decision": decision,
        "recommended_next_action": action,
        "urgency": urgency,
        "current_health": current,
        "previous_health": previous,
        "consecutive_failures": failures,
        "error_category": category,
        "evidence_basis": str(evidence_basis or "single_owner_requested_probe")[:80],
        "confidence": "low",
        "advisory_only": True,
        "requires_owner_decision_for_source_changes": True,
        "source_state_changed": False,
        "approval_changed": False,
        "enabled_state_changed": False,
        "priority_changed": False,
    }

def summarize_ai_decision_trends(decisions: list[dict]) -> dict:
    """Summarize persisted exact-match AI decisions without inferring unsupported trends."""
    records = []
    for item in decisions or []:
        if not isinstance(item, dict):
            continue
        detail = item.get("decision") if isinstance(item.get("decision"), dict) else item
        outcome = str(detail.get("decision") or "").lower()
        if outcome not in {"healthy", "recovered", "degraded", "unhealthy", "inconclusive"}:
            continue
        records.append({
            "source_id": str(item.get("source_id") or ""),
            "created_at": str(item.get("created_at") or ""),
            "decision": outcome,
            "urgency": str(detail.get("urgency") or "normal").lower(),
            "recommended_next_action": str(detail.get("recommended_next_action") or ""),
        })
    records.sort(key=lambda row: row["created_at"])
    total = len(records)
    counts = {key: 0 for key in ("healthy", "recovered", "degraded", "unhealthy", "inconclusive")}
    urgency_counts = {key: 0 for key in ("normal", "high", "critical")}
    for row in records:
        counts[row["decision"]] += 1
        if row["urgency"] in urgency_counts:
            urgency_counts[row["urgency"]] += 1
    bad_count = counts["degraded"] + counts["unhealthy"]
    bad_rate = round(bad_count / total, 3) if total else None
    confidence = "strong" if total >= 10 else "developing" if total >= 5 else "low"
    trend = "insufficient_evidence"
    first_rate = second_rate = None
    if total >= 5:
        midpoint = total // 2
        earlier, recent = records[:midpoint], records[midpoint:]
        if len(earlier) >= 2 and len(recent) >= 2:
            first_rate = round(sum(row["decision"] in {"degraded", "unhealthy"} for row in earlier) / len(earlier), 3)
            second_rate = round(sum(row["decision"] in {"degraded", "unhealthy"} for row in recent) / len(recent), 3)
            if second_rate <= first_rate - 0.2:
                trend = "improving"
            elif second_rate >= first_rate + 0.2:
                trend = "worsening"
            else:
                trend = "stable"
    by_source = {}
    for row in records:
        source_id = row["source_id"] or "unknown"
        entry = by_source.setdefault(source_id, {
            "source_id": source_id, "samples": 0, "healthy": 0, "recovered": 0,
            "degraded": 0, "unhealthy": 0, "inconclusive": 0,
            "latest_decision": None, "latest_at": None,
        })
        entry["samples"] += 1
        entry[row["decision"]] += 1
        entry["latest_decision"] = row["decision"]
        entry["latest_at"] = row["created_at"]
    source_summaries = sorted(
        by_source.values(),
        key=lambda row: (-(row["unhealthy"] + row["degraded"]), -row["samples"], row["source_id"]),
    )[:20]
    if trend == "worsening":
        recommendation = "prioritize_owner_review_of_recurring_failures"
    elif trend == "improving":
        recommendation = "continue_monitoring_recovery"
    elif total < 5:
        recommendation = "collect_more_decision_evidence"
    elif bad_rate is not None and bad_rate >= 0.4:
        recommendation = "request_owner_source_review"
    else:
        recommendation = "continue_bounded_monitoring"
    return {
        "sample_count": total,
        "decision_counts": counts,
        "urgency_counts": urgency_counts,
        "degraded_or_unhealthy_rate": bad_rate,
        "earlier_failure_rate": first_rate,
        "recent_failure_rate": second_rate,
        "trend": trend,
        "confidence": confidence,
        "recommended_next_action": recommendation,
        "sources": source_summaries,
        "advisory_only": True,
        "source_state_changed": False,
        "approval_changed": False,
        "enabled_state_changed": False,
        "priority_changed": False,
    }

def should_record_automated_probe_decision(
    previous_decision: dict | None,
    new_decision: dict,
    last_recorded_at: str | None,
    checked_at: str,
    minimum_interval_seconds: int = 900,
) -> bool:
    """Persist worker decisions on material change or at a bounded 15-minute cadence."""
    if not isinstance(previous_decision, dict) or not last_recorded_at:
        return True
    keys = ("decision", "urgency", "recommended_next_action", "current_health", "error_category", "evidence_basis")
    if any(previous_decision.get(key) != new_decision.get(key) for key in keys):
        return True
    try:
        from datetime import datetime
        last = datetime.fromisoformat(str(last_recorded_at).replace("Z", "+00:00"))
        current = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
        if last.tzinfo is None or current.tzinfo is None:
            return True
        return (current - last).total_seconds() >= max(60, int(minimum_interval_seconds))
    except (TypeError, ValueError, OverflowError):
        return True

def probe_schedule_interval_seconds(
    decision: dict | None, match_status: str | None = None,
) -> int:
    """Choose a measured-evidence interval; monitor live playback more closely."""
    item = decision if isinstance(decision, dict) else {}
    category = str(item.get("error_category") or "").lower()
    outcome = str(item.get("decision") or "inconclusive").lower()
    if category in {"upstream_client_error", "upstream_server_error"}:
        # Avoid hammering providers that explicitly deny or reject requests.
        return 1800
    if outcome in {"degraded", "recovered"}:
        interval = 300
    elif outcome in {"unhealthy", "inconclusive"}:
        interval = 600
    else:
        interval = 900

    if str(match_status or "").lower() == "live":
        # Live sources are rechecked at most every two minutes; a source with
        # a measured failure/recovery signal is rechecked after one minute.
        return min(interval, 60 if outcome in {"degraded", "recovered", "unhealthy"} else 120)
    return interval



def advance_recovery_verification(
    previous_status: str | None,
    previous_successful_probes: int,
    previous_health: str,
    current_health: str,
    probe_succeeded: bool,
    required_successes: int = 2,
) -> dict:
    """Require consecutive measured worker successes before recovery is verified."""
    required = max(2, min(3, int(required_successes or 2)))
    status = str(previous_status or "not_required").lower()
    count = max(0, int(previous_successful_probes or 0))
    old_health = str(previous_health or "unknown").lower()
    new_health = str(current_health or "unknown").lower()
    if probe_succeeded and old_health in {"degraded", "unhealthy"} and new_health == "healthy":
        return {"status": "pending_verification", "successful_probes": 1,
                "required_successes": required, "event": "recovery_detected", "verified": False}
    if status == "verified" and not probe_succeeded and new_health != "healthy":
        return {"status": "regressed", "successful_probes": 0,
                "required_successes": required, "event": "verified_source_regressed",
                "verified": False}
    if status == "pending_verification":
        if not probe_succeeded:
            return {"status": "verification_failed", "successful_probes": 0,
                    "required_successes": required, "event": "verification_probe_failed",
                    "verified": False}
        count += 1
        verified = count >= required
        return {"status": "verified" if verified else "pending_verification",
                "successful_probes": count, "required_successes": required,
                "event": "recovery_verified" if verified else "verification_probe_succeeded",
                "verified": verified}
    return {"status": status, "successful_probes": count, "required_successes": required,
            "event": "no_recovery_verification_change", "verified": status == "verified"}
