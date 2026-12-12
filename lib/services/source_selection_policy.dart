/// Conservative promotion policy for sources ranked by real Player feedback.
///
/// Server probe health alone is not enough to interrupt a working video.
/// Initial selection follows the server's match-scoped recommendation.
/// During playback, promotion requires a meaningful evidence-backed advantage.
class SourceSelectionPolicy {
  static bool shouldPromote({
    required String recommendedSourceId,
    required String activeSourceId,
    required bool hasPlaybackStarted,
    required bool activeSourceIsRegistered,
    int? recommendedScore,
    int? activeScore,
    int recommendedSamples = 0,
    int activeSamples = 0,
  }) {
    if (recommendedSourceId.isEmpty ||
        recommendedSourceId == activeSourceId) {
      return false;
    }

    // Before playback begins, use the Player's best current match-specific
    // recommendation rather than assuming provider slot 1 is always best.
    if (!hasPlaybackStarted) return true;

    // Never interrupt an established stream for weak or sparse evidence.
    if (recommendedScore == null ||
        recommendedSamples < 5 ||
        recommendedScore < 80) {
      return false;
    }

    // A strongly performing registered candidate may replace an unregistered
    // bundled URL; it has fresh server approval and meaningful viewer evidence.
    if (!activeSourceIsRegistered || activeScore == null || activeSamples < 5) {
      return recommendedSamples >= 10;
    }

    // Require a clear margin to prevent switching between near-equal sources.
    return recommendedScore >= activeScore + 12;
  }
}
