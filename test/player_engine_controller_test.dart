import 'package:flutter_test/flutter_test.dart';
import 'package:cricket_guru/services/player_engine_controller.dart';

void main() {
  group('classifyStreamProtocol', () {
    test('recognizes HTTP and HTTPS as ExoPlayer-compatible protocols', () {
      expect(classifyStreamProtocol('https://cdn.example.com/live.m3u8'),
          StreamProtocol.https);
      expect(classifyStreamProtocol('http://cdn.example.com/movie.mp4'),
          StreamProtocol.http);
    });

    test('recognizes RTSP for Media3 ExoPlayer', () {
      expect(classifyStreamProtocol('rtsp://camera.example.com/live'),
          StreamProtocol.rtsp);
    });

    test('recognizes RTMP, SRT, UDP and RTP for secondary engine routing', () {
      expect(classifyStreamProtocol('rtmp://origin.example.com/live/key'),
          StreamProtocol.rtmp);
      expect(classifyStreamProtocol('srt://origin.example.com:9000?mode=caller'),
          StreamProtocol.srt);
      expect(classifyStreamProtocol('udp://239.10.10.10:1234'),
          StreamProtocol.udp);
      expect(classifyStreamProtocol('rtp://239.10.10.10:5004'),
          StreamProtocol.rtp);
    });

    test('routes RTSP through Media3 ExoPlayer and other advanced protocols through LibVLC', () {
      expect(engineForProtocol(StreamProtocol.rtsp), PlayerEngineKind.exoPlayer);
      expect(engineForProtocol(StreamProtocol.http), PlayerEngineKind.exoPlayer);
      expect(engineForProtocol(StreamProtocol.https), PlayerEngineKind.exoPlayer);
      expect(engineForProtocol(StreamProtocol.rtmp), PlayerEngineKind.libVlc);
      expect(engineForProtocol(StreamProtocol.srt), PlayerEngineKind.libVlc);
      expect(engineForProtocol(StreamProtocol.udp), PlayerEngineKind.libVlc);
      expect(engineForProtocol(StreamProtocol.rtp), PlayerEngineKind.libVlc);
    });

    test('rejects unsupported and malformed schemes', () {
      expect(classifyStreamProtocol('file:///sdcard/video.mp4'),
          StreamProtocol.unsupported);
      expect(classifyStreamProtocol('javascript:alert(1)'),
          StreamProtocol.unsupported);
      expect(classifyStreamProtocol('not a url'),
          StreamProtocol.unsupported);
    });
  });
}
