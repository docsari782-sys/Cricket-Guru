"""Advisory reliability scoring for stream source ordering.

This module never changes source approval, enabled state, or stored priority.
"""
from __future__ import annotations


def source_intelligence(probe_health: str, sample_count: int,
                        failed: int, stalled: int, recovered: int) -> dict:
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
    score = max(0, min(100, base - penalty + recovery_bonus))

    if health == "unhealthy":
        advice = "avoid_until_probe_recovers"
    elif health == "degraded":
        advice = "monitor_and_recheck"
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
            "health": str(item.get("health") or "pending"),
            "checked_at": str(item.get("checked_at") or ""),
        })
    return proposal
