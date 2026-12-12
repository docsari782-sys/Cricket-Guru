import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:cricket_guru/services/player_engine_controller.dart';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  const cases = <({
    String name,
    String url,
    PlayerEngineKind engine,
  })>[
    (
      name: 'HTTP progressive MP4 uses ExoPlayer',
      url: 'http://10.0.2.2:8000/smoke.mp4',
      engine: PlayerEngineKind.exoPlayer,
    ),
    (
      name: 'HLS uses ExoPlayer',
      url: 'http://10.0.2.2:8888/smoke/index.m3u8',
      engine: PlayerEngineKind.exoPlayer,
    ),
    (
      name: 'RTSP uses ExoPlayer',
      url: 'rtsp://10.0.2.2:8554/smoke',
      engine: PlayerEngineKind.exoPlayer,
    ),
    (
      name: 'RTMP uses LibVLC',
      url: 'rtmp://10.0.2.2:1935/smoke',
      engine: PlayerEngineKind.libVlc,
    ),
    (
      name: 'SRT uses LibVLC',
      url: 'srt://10.0.2.2:8890?streamid=read:smoke',
      engine: PlayerEngineKind.libVlc,
    ),
    (
      name: 'UDP MPEG-TS uses LibVLC',
      url: 'udp://@:1234',
      engine: PlayerEngineKind.libVlc,
    ),
    (
      name: 'RTP MPEG-TS uses LibVLC',
      url: 'rtp://@:5004',
      engine: PlayerEngineKind.libVlc,
    ),
  ];

  for (final item in cases) {
    testWidgets(item.name, (tester) async {
      final controller = PlayerEngineController();
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            backgroundColor: Colors.black,
            body: Center(
              child: SizedBox(
                width: 320,
                height: 180,
                child: controller.buildPlayer(),
              ),
            ),
          ),
        ),
      );

      try {
        await tester.runAsync(() async {
          await controller.setupDataSource(
            PlayerDataSource(item.url, liveStream: true),
          );
        });

        await tester.runAsync(() async {
          final deadline = DateTime.now().add(const Duration(seconds: 30));
          while (DateTime.now().isBefore(deadline)) {
            final dynamic value = controller.videoPlayerController?.value;
            if (value != null &&
                value.isInitialized == true &&
                value.isPlaying == true) {
              return;
            }
            await Future<void>.delayed(const Duration(milliseconds: 250));
          }
        });

        final dynamic initial = controller.videoPlayerController?.value;
        expect(initial, isNotNull, reason: 'No player value was created for ${item.url}');
        expect(initial.isInitialized, isTrue, reason: 'Player did not initialize: ${item.url}');
        expect(initial.isPlaying, isTrue, reason: 'Playback did not start: ${item.url}');
        expect(controller.engineKind, item.engine);

        final Duration initialPosition = initial.position as Duration;
        await tester.runAsync(() => Future<void>.delayed(const Duration(seconds: 3)));
        final dynamic later = controller.videoPlayerController?.value;
        expect(later.isPlaying, isTrue, reason: 'Playback stopped: ${item.url}');
        expect(
          (later.position as Duration) > initialPosition,
          isTrue,
          reason: 'Stream position did not advance: ${item.url}',
        );
      } finally {
        await tester.runAsync(() => controller.dispose());
        await tester.pump();
      }
    }, timeout: const Timeout(Duration(minutes: 2)));
  }

  testWidgets('Android PiP native channel is available', (tester) async {
    const pip = MethodChannel('cricket_guru/pip');
    final supported = await pip.invokeMethod<bool>('isPictureInPictureSupported');
    expect(supported, isTrue);
    await pip.invokeMethod<void>(
      'setAutoEnterEnabled',
      <String, dynamic>{'enabled': true},
    );
    await pip.invokeMethod<void>(
      'setAutoEnterEnabled',
      <String, dynamic>{'enabled': false},
    );
  });
}
