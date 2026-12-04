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
