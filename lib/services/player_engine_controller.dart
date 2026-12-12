import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_vlc_player/flutter_vlc_player.dart';
import 'package:video_player/video_player.dart';

enum PlayerEngineKind { exoPlayer, libVlc }

enum PlayerEngineEventType {
  initialized,
  play,
  pause,
  bufferingStart,
  bufferingEnd,
  exception,
}

class PlayerEngineEvent {
  const PlayerEngineEvent(this.type, [this.error]);

  final PlayerEngineEventType type;
  final Object? error;

  @override
  String toString() => error == null ? type.name : '${type.name}: $error';
}

class PlayerDataSource {
  const PlayerDataSource(
    this.url, {
    this.headers = const <String, String>{},
    this.liveStream = false,
    this.resolutions = const <String, String>{},
  });

  final String url;
  final Map<String, String> headers;
  final bool liveStream;
  final Map<String, String> resolutions;
}

enum StreamProtocol { http, https, rtsp, rtmp, srt, udp, rtp, unsupported }

StreamProtocol classifyStreamProtocol(String rawUrl) {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null) return StreamProtocol.unsupported;
  switch (uri.scheme.toLowerCase()) {
    case 'http':
      return StreamProtocol.http;
    case 'https':
      return StreamProtocol.https;
    case 'rtsp':
    case 'rtsps':
      return StreamProtocol.rtsp;
    case 'rtmp':
    case 'rtmps':
      return StreamProtocol.rtmp;
    case 'srt':
      return StreamProtocol.srt;
    case 'udp':
      return StreamProtocol.udp;
    case 'rtp':
      return StreamProtocol.rtp;
    default:
      return StreamProtocol.unsupported;
  }
}

class _VlcValueAdapter {
  const _VlcValueAdapter(this._value);
  final VlcPlayerValue _value;

  bool get isPlaying => _value.isPlaying;
  bool get isBuffering => _value.isBuffering;
  bool get isInitialized => _value.isInitialized;
  bool get hasError => _value.hasError;
  String get errorDescription => _value.errorDescription;
  Duration get position => _value.position;
  Duration get duration => _value.duration;
  double get aspectRatio => _value.aspectRatio;
}

class _VlcControllerAdapter {
  const _VlcControllerAdapter(this.controller);
  final VlcPlayerController controller;
  _VlcValueAdapter get value => _VlcValueAdapter(controller.value);
}

/// One playback facade for the Viewer. Media3/ExoPlayer is the default engine;
/// LibVLC is selected only for protocols not handled by the stock Media3 plugin.
class PlayerEngineController extends ChangeNotifier {
  static const MethodChannel _pipChannel = MethodChannel('cricket_guru/pip');

  VideoPlayerController? _exoController;
  VlcPlayerController? _vlcController;
  PlayerEngineKind? _engineKind;
  final Set<void Function(PlayerEngineEvent)> _listeners =
      <void Function(PlayerEngineEvent)>{};

  bool _controlsEnabled = true;
  bool _lastPlaying = false;
  bool _lastBuffering = false;
  bool _initializedEventSent = false;
  bool _errorEventSent = false;
  PlayerDataSource? _dataSource;

  PlayerEngineKind? get engineKind => _engineKind;
  bool get controlsEnabled => _controlsEnabled;
  PlayerDataSource? get dataSource => _dataSource;

  /// Kept as a small compatibility surface for the existing watchdog logic.
  dynamic get videoPlayerController {
    if (_exoController != null) return _exoController;
    final vlc = _vlcController;
    return vlc == null ? null : _VlcControllerAdapter(vlc);
  }

  bool isPlaying() {
    if (_exoController != null) return _exoController!.value.isPlaying;
    return _vlcController?.value.isPlaying ?? false;
  }

  void addEventsListener(void Function(PlayerEngineEvent) listener) {
    _listeners.add(listener);
  }

  void removeEventsListener(void Function(PlayerEngineEvent) listener) {
    _listeners.remove(listener);
  }

  void _emit(PlayerEngineEventType type, [Object? error]) {
    final event = PlayerEngineEvent(type, error);
    for (final listener in List<void Function(PlayerEngineEvent)>.of(_listeners)) {
      listener(event);
    }
    notifyListeners();
  }

  void _onExoChanged() {
    final controller = _exoController;
    if (controller == null) return;
    final value = controller.value;
    if (value.hasError && !_errorEventSent) {
      _errorEventSent = true;
      _emit(PlayerEngineEventType.exception, value.errorDescription);
      return;
    }
    if (value.isInitialized && !_initializedEventSent) {
      _initializedEventSent = true;
      _emit(PlayerEngineEventType.initialized);
    }
    if (value.isBuffering != _lastBuffering) {
      _lastBuffering = value.isBuffering;
      _emit(value.isBuffering
          ? PlayerEngineEventType.bufferingStart
          : PlayerEngineEventType.bufferingEnd);
    }
    if (value.isPlaying != _lastPlaying) {
      _lastPlaying = value.isPlaying;
      _emit(value.isPlaying ? PlayerEngineEventType.play : PlayerEngineEventType.pause);
    }
  }

  void _onVlcChanged() {
    final controller = _vlcController;
    if (controller == null) return;
    final value = controller.value;
    if (value.hasError && !_errorEventSent) {
      _errorEventSent = true;
      _emit(PlayerEngineEventType.exception, value.errorDescription);
      return;
    }
    if (value.isInitialized && !_initializedEventSent) {
      _initializedEventSent = true;
      _emit(PlayerEngineEventType.initialized);
    }
    if (value.isBuffering != _lastBuffering) {
      _lastBuffering = value.isBuffering;
      _emit(value.isBuffering
          ? PlayerEngineEventType.bufferingStart
          : PlayerEngineEventType.bufferingEnd);
    }
    if (value.isPlaying != _lastPlaying) {
      _lastPlaying = value.isPlaying;
      _emit(value.isPlaying ? PlayerEngineEventType.play : PlayerEngineEventType.pause);
    }
  }

  Future<void> setupDataSource(PlayerDataSource source) async {
    final protocol = classifyStreamProtocol(source.url);
    if (protocol == StreamProtocol.unsupported) {
      throw FormatException('Unsupported stream protocol: ${Uri.tryParse(source.url)?.scheme ?? 'unknown'}');
    }

    final oldExo = _exoController;
    final oldVlc = _vlcController;
    _exoController = null;
    _vlcController = null;
    oldExo?.removeListener(_onExoChanged);
    oldVlc?.removeListener(_onVlcChanged);
    if (oldExo != null) await oldExo.dispose();
    if (oldVlc != null) await oldVlc.dispose();

    _dataSource = source;
    _lastPlaying = false;
    _lastBuffering = false;
    _initializedEventSent = false;
    _errorEventSent = false;

    // Media3 ExoPlayer supports HTTP(S), HLS, DASH, progressive files and RTSP.
    // LibVLC is reserved for RTMP/SRT/raw UDP/RTP protocol families.
    final useVlc = const {
      StreamProtocol.rtmp,
      StreamProtocol.srt,
      StreamProtocol.udp,
      StreamProtocol.rtp,
    }.contains(protocol);

    try {
      if (useVlc) {
        if (source.headers.isNotEmpty) {
          throw UnsupportedError(
            'Custom HTTP headers are not available for this LibVLC protocol route.',
          );
        }
        final controller = VlcPlayerController.network(
          source.url,
          autoInitialize: false,
          allowBackgroundPlayback: true,
          autoPlay: true,
          hwAcc: HwAcc.auto,
          options: VlcPlayerOptions(),
        );
        _vlcController = controller;
        controller.addListener(_onVlcChanged);
        await controller.initialize();
        if (!controller.value.isInitialized) {
          throw StateError(controller.value.errorDescription.isNotEmpty
              ? controller.value.errorDescription
              : 'LibVLC did not initialize the stream.');
        }
        await controller.play();
      } else {
        final controller = VideoPlayerController.networkUrl(
          Uri.parse(source.url),
          httpHeaders: source.headers,
          videoPlayerOptions: const VideoPlayerOptions(
            mixWithOthers: false,
            allowBackgroundPlayback: true,
          ),
        );
        _exoController = controller;
        controller.addListener(_onExoChanged);
        await controller.initialize();
        if (!controller.value.isInitialized) {
          throw StateError('Media3 ExoPlayer did not initialize the stream.');
        }
        await controller.setLooping(false);
        await controller.setVolume(1);
        await controller.play();
      }
      notifyListeners();
    } catch (error) {
      _emit(PlayerEngineEventType.exception, error);
      rethrow;
    }
  }

  Future<void> play() async {
    if (_exoController != null) {
      await _exoController!.play();
    } else if (_vlcController != null) {
      await _vlcController!.play();
    }
  }

  Future<void> pause() async {
    if (_exoController != null) {
      await _exoController!.pause();
    } else if (_vlcController != null) {
      await _vlcController!.pause();
    }
  }

  Future<void> seekTo(Duration position) async {
    if (_exoController != null) {
      await _exoController!.seekTo(position);
    } else if (_vlcController != null) {
      await _vlcController!.seekTo(position);
    }
  }

  void setControlsEnabled(bool enabled) {
    if (_controlsEnabled == enabled) return;
    _controlsEnabled = enabled;
    notifyListeners();
  }

  Future<bool> isPictureInPictureSupported() async =>
      defaultTargetPlatform == TargetPlatform.android;

  Future<void> enablePictureInPicture(GlobalKey key) async {
    await _pipChannel.invokeMethod<void>('enterPictureInPicture');
  }

  Widget buildPlayer({Key? key}) =>
      PlayerEngineSurface(key: key, controller: this);

  Widget _buildVideoSurface() {
    final exo = _exoController;
    if (exo != null) {
      if (!exo.value.isInitialized) {
        return const Center(child: CircularProgressIndicator(color: Colors.orange));
      }
      return Center(
        child: AspectRatio(
          aspectRatio: exo.value.aspectRatio > 0 ? exo.value.aspectRatio : 16 / 9,
          child: VideoPlayer(exo),
        ),
      );
    }
    final vlc = _vlcController;
    if (vlc != null) {
      if (!vlc.value.isInitialized) {
        return const Center(child: CircularProgressIndicator(color: Colors.orange));
      }
      return VlcPlayer(
        controller: vlc,
        aspectRatio: vlc.value.aspectRatio > 0 ? vlc.value.aspectRatio : 16 / 9,
        placeholder: const Center(child: CircularProgressIndicator(color: Colors.orange)),
      );
    }
    return const Center(child: CircularProgressIndicator(color: Colors.orange));
  }

  @override
  void dispose() {
    final exo = _exoController;
    final vlc = _vlcController;
    exo?.removeListener(_onExoChanged);
    vlc?.removeListener(_onVlcChanged);
    if (exo != null) unawaited(exo.dispose());
    if (vlc != null) unawaited(vlc.dispose());
    _listeners.clear();
    super.dispose();
  }
}

class PlayerEngineSurface extends StatefulWidget {
  const PlayerEngineSurface({
    super.key,
    required this.controller,
  });

  final PlayerEngineController controller;

  @override
  State<PlayerEngineSurface> createState() => _PlayerEngineSurfaceState();
}

class _PlayerEngineSurfaceState extends State<PlayerEngineSurface> {
  bool _showControls = true;

  @override
  void initState() {
    super.initState();
    widget.controller.addListener(_refresh);
  }

  @override
  void didUpdateWidget(covariant PlayerEngineSurface oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller.removeListener(_refresh);
      widget.controller.addListener(_refresh);
    }
  }

  void _refresh() {
    if (mounted) setState(() {});
  }

  String _formatTime(Duration value) {
    final seconds = value.inSeconds;
    final hours = seconds ~/ 3600;
    final minutes = (seconds % 3600) ~/ 60;
    final remainder = seconds % 60;
    if (hours > 0) {
      return '${hours.toString().padLeft(2, '0')}:${minutes.toString().padLeft(2, '0')}:${remainder.toString().padLeft(2, '0')}';
    }
    return '${minutes.toString().padLeft(2, '0')}:${remainder.toString().padLeft(2, '0')}';
  }

  @override
  Widget build(BuildContext context) {
    final controller = widget.controller;
    final value = controller.videoPlayerController?.value;
    final initialized = value?.isInitialized == true;
    final isPlaying = value?.isPlaying == true;
    final duration = value?.duration is Duration ? value.duration as Duration : Duration.zero;
    final position = value?.position is Duration ? value.position as Duration : Duration.zero;
    final canSeek = initialized &&
        duration > Duration.zero &&
        controller.dataSource?.liveStream != true &&
        controller.engineKind != PlayerEngineKind.libVlc;
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () => setState(() => _showControls = !_showControls),
      child: Stack(
        fit: StackFit.expand,
        children: [
          ColoredBox(color: Colors.black, child: controller._buildVideoSurface()),
          if (controller.controlsEnabled && _showControls)
            Positioned.fill(
              child: DecoratedBox(
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    colors: [Colors.black38, Colors.transparent, Colors.black54],
                    stops: [0, 0.45, 1],
                  ),
                ),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    IconButton(
                      onPressed: initialized
                          ? () => isPlaying
                              ? unawaited(controller.pause())
                              : unawaited(controller.play())
                          : null,
                      iconSize: 46,
                      color: Colors.white,
                      icon: Icon(isPlaying ? Icons.pause_circle_filled : Icons.play_circle_fill),
                    ),
                    if (canSeek)
                      Padding(
                        padding: const EdgeInsets.fromLTRB(12, 0, 12, 4),
                        child: Row(
                          children: [
                            Text(_formatTime(position),
                                style: const TextStyle(color: Colors.white, fontSize: 11)),
                            Expanded(
                              child: Slider(
                                min: 0,
                                max: duration.inMilliseconds.toDouble().clamp(1, double.infinity).toDouble(),
                                value: position.inMilliseconds
                                    .toDouble()
                                    .clamp(0, duration.inMilliseconds.toDouble())
                                    .toDouble(),
                                onChanged: (milliseconds) => unawaited(
                                  controller.seekTo(Duration(milliseconds: milliseconds.round())),
                                ),
                              ),
                            ),
                            Text(_formatTime(duration),
                                style: const TextStyle(color: Colors.white, fontSize: 11)),
                          ],
                        ),
                      )
                    else
                      const Padding(
                        padding: EdgeInsets.only(bottom: 12),
                        child: Text('LIVE', style: TextStyle(
                          color: Colors.redAccent,
                          fontWeight: FontWeight.bold,
                        )),
                      ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }

  @override
  void dispose() {
    widget.controller.removeListener(_refresh);
    super.dispose();
  }
}
