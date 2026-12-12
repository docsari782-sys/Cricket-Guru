import 'package:flutter_test/flutter_test.dart';
import 'package:cricket_guru/services/source_selection_policy.dart';

void main() {
  group('SourceSelectionPolicy.shouldPromote', () {
    test('selects recommended source before playback starts', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: 'source-1',
          hasPlaybackStarted: false,
          activeSourceIsRegistered: true,
        ),
        isTrue,
      );
    });

    test('promotes source 3 when its measured playback score is clearly better', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: 'source-1',
          hasPlaybackStarted: true,
          activeSourceIsRegistered: true,
          recommendedScore: 92,
          activeScore: 61,
          recommendedSamples: 24,
          activeSamples: 18,
        ),
        isTrue,
      );
    });

    test('does not promote on sparse or missing evidence', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: 'source-1',
          hasPlaybackStarted: true,
          activeSourceIsRegistered: true,
          recommendedScore: 95,
          activeScore: 60,
          recommendedSamples: 4,
          activeSamples: 20,
        ),
        isFalse,
      );
    });

    test('promotes a qualified source when the active source has too little evidence', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: 'source-1',
          hasPlaybackStarted: true,
          activeSourceIsRegistered: true,
          recommendedScore: 87,
          activeScore: 85,
          recommendedSamples: 5,
          activeSamples: 0,
        ),
        isTrue,
      );
    });

    test('does not switch for a small score difference', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: 'source-1',
          hasPlaybackStarted: true,
          activeSourceIsRegistered: true,
          recommendedScore: 86,
          activeScore: 80,
          recommendedSamples: 20,
          activeSamples: 20,
        ),
        isFalse,
      );
    });

    test('promotes a strongly evidenced registered source over an unregistered URL', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: '',
          hasPlaybackStarted: true,
          activeSourceIsRegistered: false,
          recommendedScore: 85,
          recommendedSamples: 12,
        ),
        isTrue,
      );
    });

    test('never promotes a source over itself', () {
      expect(
        SourceSelectionPolicy.shouldPromote(
          recommendedSourceId: 'source-3',
          activeSourceId: 'source-3',
          hasPlaybackStarted: false,
          activeSourceIsRegistered: true,
        ),
        isFalse,
      );
    });
  });
}
