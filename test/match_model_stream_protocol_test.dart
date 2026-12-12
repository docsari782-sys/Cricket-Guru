import 'package:flutter_test/flutter_test.dart';
import 'package:cricket_guru/models/match_model.dart';

void main() {
  group('MatchModel network stream URLs', () {
    test('keeps supported protocol URLs in failover order', () {
      final match = MatchModel(
        title: 'Test Match',
        team1: 'A',
        team2: 'B',
        isLive: true,
        time: '',
        streamUrl: 'rtsp://8.8.8.8:554/live',
        backupStreamUrls: [
          'https://cdn.example.com/live.m3u8',
          'rtmp://8.8.8.8/live/key',
          'srt://8.8.8.8:9000?mode=caller',
          'udp://@239.1.1.1:1234',
          'rtp://@239.1.1.1:5004',
          'file:///sdcard/video.mp4',
          'https://user:secret@cdn.example.com/private.m3u8',
        ],
      );

      expect(match.orderedStreamUrls, [
        'rtsp://8.8.8.8:554/live',
        'https://cdn.example.com/live.m3u8',
        'rtmp://8.8.8.8/live/key',
        'srt://8.8.8.8:9000?mode=caller',
        'udp://@239.1.1.1:1234',
        'rtp://@239.1.1.1:5004',
      ]);
    });

    test('continues to accept HTTP-only quality rendition URLs', () {
      final match = MatchModel(
        title: 'Test Match',
        team1: 'A',
        team2: 'B',
        isLive: true,
        time: '',
        streamUrl: 'https://cdn.example.com/live.m3u8',
        qualityUrls: {
          '240p': 'https://cdn.example.com/240.m3u8',
          '720p': 'rtsp://8.8.8.8:554/720',
        },
      );

      expect(match.qualityUrls, {'240p': 'https://cdn.example.com/240.m3u8'});
    });
  });
}
