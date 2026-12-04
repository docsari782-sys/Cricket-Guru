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
