import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:better_player_enhanced/better_player.dart';
import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/match_model.dart';
import 'match_details_screen.dart';
import '../services/stream_source_service.dart';
import '../services/channel_service.dart';
import '../services/source_selection_policy.dart';

class PlayerScreen extends StatefulWidget {
  final MatchModel match;
  final List<MatchModel> relatedMatches;
  const PlayerScreen({
    super.key,
    required this.match,
    this.relatedMatches = const [],
  });

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> with WidgetsBindingObserver {
  static const MethodChannel _pipChannel = MethodChannel('cricket_guru/pip');
  late BetterPlayerController _controller;
  final GlobalKey<State<StatefulWidget>> _betterPlayerKey = GlobalKey<State<StatefulWidget>>();
  String _preferredQuality = 'Auto';
  late List<String> _sources;
  int _sourceIndex = 0;
  bool _isSwitching = false;
  bool _isRecoveringFromStall = false;
  bool _isLoadingRemoteSourceRecords = false;
  bool _allSourcesFailed = false;
  bool _isLoadingRemoteSources = false;
  bool _isRefreshingChannelHealth = false;
  bool _isAppInForeground = true;
  bool _isInPictureInPictureMode = false;
  bool _hasPlaybackStarted = false;
  bool _userPausedPlayback = false;
  DateTime? _stoppedPlaybackSince;
  Timer? _bufferingTimer;
  Timer? _playbackWatchdog;
  Timer? _channelHealthRefreshTimer;
  Timer? _networkRecoveryTimer;
  Timer? _stablePlaybackTimer;
  Timer? _matchStatusTimer;
  Timer? _connectivityRefreshTimer;
  Timer? _viewerHeartbeatTimer;
  Timer? _viewerCountTimer;
  int? _activeViewerCount;
  StreamSubscription<List<ConnectivityResult>>? _connectivitySubscription;
  String? _lastConnectivitySignature;
  bool _isLiveNow = false;
  Duration? _lastPlaybackPosition;
  DateTime _lastPlaybackProgressAt = DateTime.now();
  DateTime? _lastRecoveryAttemptAt;
  final Set<String> _attemptedSources = <String>{};
  final Map<String, String> _sourceIdsByUrl = <String, String>{};
  final Map<String, int> _sourceQualityScoresByUrl = <String, int>{};
  final Map<String, int> _sourceQualitySamplesByUrl = <String, int>{};
  final Map<String, Map<String, String>> _runtimeHeadersByUrl = <String, Map<String, String>>{};

  bool get _isChannelMatch => widget.match.sport.toLowerCase() == 'channel';

  // Keep one playback candidate per exact URL, preserving provider priority.
  // A provider may expose the same URL under multiple source IDs.
  List<String> _uniqueSourceUrls(Iterable<dynamic> values) {
    final seen = <String>{};
    return values
        .whereType<String>()
        .map((url) => url.trim())
        .where((url) => url.isNotEmpty && seen.add(url))
        .toList(growable: false);
  }
  bool get _isPreviewSession =>
      !_isChannelMatch && !_isLiveNow && !widget.match.isLive && !widget.match.isFinished;
  String get _channelId => widget.match.id.startsWith('channel-')
      ? widget.match.id.substring('channel-'.length)
      : widget.match.id;
  final Map<String, Map<String, String>> _qualityUrlsBySourceUrl = <String, Map<String, String>>{};
  final Map<String, String> _activePlaybackUrls = <String, String>{};
  final Map<String, Set<String>> _qualityFallbackAttempts = <String, Set<String>>{};
  final Set<String> _startedReported = <String>{};
  final Map<String, DateTime> _sourcePlaybackStartedAt = <String, DateTime>{};
  int _failoverCount = 0;
  int _networkRetryAttempt = 0;
  bool _pendingRecoveryReport = false;
  bool _setupFailedDuringSwitch = false;
  int _sourceSetupGeneration = 0;
  Duration? _pendingSeekPosition;

  @override
  void initState() {
    super.initState();
    if (widget.match.isLive && !_isChannelMatch) {
      unawaited(_setLandscapeMode());
    }
    _pipChannel.setMethodCallHandler(_handlePipNativeCall);
    WidgetsBinding.instance.addObserver(this);
    _startViewerTracking();
    _connectivitySubscription = Connectivity().onConnectivityChanged.listen(
      _handleConnectivityChange,
      onError: (_) {},
    );
    _isLiveNow = widget.match.isLive;
    _sources = widget.match.isUpcoming ? <String>[] : widget.match.orderedStreamUrls.toList();
    _isLoadingRemoteSources = _sources.isEmpty;
    if (_sources.isNotEmpty) _attemptedSources.add(_sources.first);
    if (widget.match.qualityUrls.isNotEmpty) {
      _qualityUrlsBySourceUrl[_sources.isNotEmpty ? _sources.first : widget.match.streamUrl] =
          Map<String, String>.from(widget.match.qualityUrls);
    }
    final config = const BetterPlayerConfiguration(
      aspectRatio: 16 / 9,
      // Native PiP decides whether to keep playback alive in the background.
      handleLifecycle: false,
      fit: BoxFit.contain,
      autoPlay: true,
      // HLS/DASH adaptive streams can select the best available rendition
      // according to the current network. Direct single-bitrate URLs cannot.
      controlsConfiguration: BetterPlayerControlsConfiguration(
        enableQualities: true,
        enablePip: true,
      ),
    );

    final initialUrl = _sources.isNotEmpty ? _sources.first : '';
    _controller = BetterPlayerController(
      config,
      betterPlayerDataSource: initialUrl.isEmpty
          ? null
          : _buildDataSource(initialUrl),
    );

    _controller.addEventsListener(_handlePlayerEvent);
    unawaited(_loadPreferredQuality());
    _startPlaybackWatchdog();
    if (!_isChannelMatch && !widget.match.isLive && !widget.match.isFinished) {
      _loadRemotePreviewSources();
      _matchStatusTimer = Timer.periodic(const Duration(seconds: 10), (_) {
        if (_isAppInForeground) unawaited(_checkForActualLiveStatus());
      });
    } else {
      _loadRemoteSources();
    }
    if (_isChannelMatch) _startChannelHealthRefresh();
  }

  String? get _viewerMatchId => _isChannelMatch ? null : widget.match.id;

  void _startViewerTracking() {
    if (!_isAppInForeground) return;
    _viewerHeartbeatTimer?.cancel();
    _viewerCountTimer?.cancel();
    unawaited(StreamSourceService.heartbeatActiveViewer(matchId: _viewerMatchId));
    unawaited(_refreshActiveViewerCount());
    _viewerHeartbeatTimer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (_isAppInForeground) {
        unawaited(StreamSourceService.heartbeatActiveViewer(matchId: _viewerMatchId));
      }
    });
    _viewerCountTimer = Timer.periodic(const Duration(seconds: 15), (_) {
      if (_isAppInForeground) unawaited(_refreshActiveViewerCount());
    });
  }

  Future<void> _refreshActiveViewerCount() async {
    try {
      final result = await StreamSourceService.fetchActiveViewerCount(
        matchId: _viewerMatchId,
      );
      final raw = _viewerMatchId == null
          ? result['active_viewers']
          : result['active_match_viewers'];
      if (!mounted || raw is! num) return;
      setState(() => _activeViewerCount = raw.toInt());
    } catch (_) {
      if (mounted) setState(() => _activeViewerCount = null);
    }
  }

  void _stopViewerTracking() {
    _viewerHeartbeatTimer?.cancel();
    _viewerHeartbeatTimer = null;
    _viewerCountTimer?.cancel();
    _viewerCountTimer = null;
    unawaited(StreamSourceService.endActiveViewerSession());
  }

  Future<void> _loadRemotePreviewSources() async {
    if (!mounted || _isLoadingRemoteSourceRecords || _isLiveNow) return;
    _isLoadingRemoteSourceRecords = true;
    try {
      final records = await StreamSourceService.fetchPreviewSourceRecords(widget.match.id);
      if (!mounted || _isLiveNow || records.isEmpty) return;
      for (final record in records) {
        final url = record['url'];
        final id = record['source_id'];
        if (url != null && id != null) _sourceIdsByUrl[url] = id;
        final qualities = <String, String>{};
        for (final label in const ['240p','360p','480p','720p','1080p']) {
          final value = record['quality:$label'];
          if (value != null) qualities[label] = value;
        }
        if (url != null && qualities.isNotEmpty) _qualityUrlsBySourceUrl[url] = qualities;
      }
      final urls = _uniqueSourceUrls(records.map((item) => item['url']));
      final additions = urls.where((url) => !_sources.contains(url)).toList();
      if (_sources.isEmpty && additions.isNotEmpty) {
        _sources = additions;
        _sourceIndex = 0;
        _attemptedSources.add(_sources.first);
        await _controller.setupDataSource(_buildDataSource(_sources.first));
        _resetPlaybackWatchdog();
      }
    } catch (_) {
      // Preview is optional; never bypass approval or use stale source URLs.
    } finally {
      _isLoadingRemoteSourceRecords = false;
      if (mounted) setState(() => _isLoadingRemoteSources = false);
      if (mounted) unawaited(_applyPreferredQuality());
    }
  }

  Future<void> _checkForActualLiveStatus() async {
    if (!mounted || _isLiveNow || _isSwitching) return;
    try {
      final details = await StreamSourceService.fetchMatchDetails(widget.match.id);
      if (!mounted || _isLiveNow || _isSwitching) return;
      if ((details['status'] ?? '').toString().toLowerCase() != 'live') {
        if (_sources.isEmpty) unawaited(_loadRemotePreviewSources());
        return;
      }
      final liveRecords = await StreamSourceService.fetchHealthySourceRecords(widget.match.id);
      // Another timer, watchdog, or user retry may have started a source change
      // while the live-source request was in flight. Never overlap setupDataSource.
      if (!mounted || _isLiveNow || _isSwitching || liveRecords.isEmpty) return;
      final liveUrl = liveRecords.first['url'];
      if (liveUrl == null) return;
      _isSwitching = true;
      _isLiveNow = true;
      // Preview playback position is not meaningful in the live broadcast timeline.
      _pendingSeekPosition = null;
      _matchStatusTimer?.cancel();
      for (final record in liveRecords) {
        final url = record['url'];
        final id = record['source_id'];
        if (url != null && id != null) _sourceIdsByUrl[url] = id;
        final qualities = <String, String>{};
        for (final label in const ['240p','360p','480p','720p','1080p']) {
          final value = record['quality:$label'];
          if (value != null) qualities[label] = value;
        }
        if (url != null && qualities.isNotEmpty) _qualityUrlsBySourceUrl[url] = qualities;
      }
      _sources = liveRecords.map((item) => item['url']).whereType<String>().toList();
      _sourceIndex = 0;
      _attemptedSources
        ..clear()
        ..add(liveUrl);
      _sourceSetupGeneration++;
      try {
        await _controller.setupDataSource(_buildDataSource(liveUrl));
        _resetPlaybackWatchdog();
        if (mounted) setState(() => _allSourcesFailed = false);
      } catch (_) {
        _isSwitching = false;
        await _switchToNextSource();
        return;
      }
      _isSwitching = false;
    } catch (_) {
      // A transient status API error must not interrupt the current preview.
    }
  }

  Future<void> _loadRemoteSources() async {
    if (!mounted || _isLoadingRemoteSourceRecords || _isSwitching) return;
    _isLoadingRemoteSourceRecords = true;
    try {
      final records = _isChannelMatch
          ? await ChannelService.fetchChannelSources(_channelId)
          : await StreamSourceService.fetchHealthySourceRecords(widget.match.id);
      if (!mounted || _isSwitching) return;
      if (records.isNotEmpty) {
        for (final record in records) {
          final url = record['url'];
          final sourceId = record['source_id'];
          if (url is String && sourceId is String) {
            _sourceIdsByUrl[url] = sourceId;
          }
          if (url is String) {
            final score = int.tryParse(record['source_quality_score'] ?? '');
            final samples = int.tryParse(record['source_quality_samples'] ?? '');
            if (score != null) _sourceQualityScoresByUrl[url] = score;
            if (samples != null) _sourceQualitySamplesByUrl[url] = samples;
          }
          if (url is String) {
            final qualities = <String, String>{};
            for (final label in const ['240p', '360p', '480p', '720p', '1080p']) {
              final qualityUrl = record['quality:$label'];
              if (qualityUrl is String) qualities[label] = qualityUrl;
            }
            if (qualities.isNotEmpty) _qualityUrlsBySourceUrl[url] = qualities;
          }
          final headers = record['headers'];
          if (url is String && headers is Map) {
            _runtimeHeadersByUrl[url] = {
              for (final entry in headers.entries)
                if (entry.key is String && entry.value is String)
                  entry.key as String: entry.value as String,
            };
          }
        }

        final remote = _uniqueSourceUrls(records.map((record) => record['url']));
        final hadNoSources = _sources.isEmpty;
        if (_isChannelMatch && remote.isNotEmpty) {
          final currentUrl = _sourceIndex >= 0 && _sourceIndex < _sources.length
              ? _sources[_sourceIndex] : '';
          final healthByUrl = <String, String>{
            for (final record in records)
              if (record['url'] is String)
                record['url'] as String: (record['health'] ?? 'pending').toString(),
          };
          final known = remote.toSet();
          final remainder = _sources.where((url) => !known.contains(url));
          _sources = [...remote, ...remainder].take(20).toList();
          if (currentUrl.isNotEmpty) _sourceIndex = _sources.indexOf(currentUrl);

          if (hadNoSources) {
            _sourceIndex = 0;
            _attemptedSources.add(_sources.first);
            try {
              _sourceSetupGeneration++;
              await _controller.setupDataSource(_buildDataSource(_sources.first));
              _resetPlaybackWatchdog();
            } catch (_) {
              await _switchToNextSource();
            }
          } else if (currentUrl.isNotEmpty &&
              currentUrl != remote.first &&
              healthByUrl[currentUrl] != 'healthy' &&
              healthByUrl[remote.first] == 'healthy' &&
              !_isSwitching) {
            // Promote only when the active source is no longer healthy;
            // avoid bouncing between two healthy feeds.
            _isSwitching = true;
            _setupFailedDuringSwitch = false;
            _sourceIndex = _sources.indexOf(remote.first);
            _attemptedSources.add(remote.first);
            try {
              _sourceSetupGeneration++;
              await _controller.setupDataSource(_buildDataSource(remote.first));
              if (_setupFailedDuringSwitch) {
                throw StateError('Promoted channel source failed during setup');
              }
              _resetPlaybackWatchdog();
              if (mounted) setState(() => _allSourcesFailed = false);
              _pendingRecoveryReport = true;
            } catch (_) {
              _isSwitching = false;
              await _switchToNextSource();
              return;
            }
            _isSwitching = false;
          }
        } else if (_isChannelMatch) {
          // A temporary empty channel refresh must not enter match-source
          // ranking or disturb the channel's current playback.
        } else {
          // Registered live sources arrive in the Backend's exact-match
          // playback-evidence order. Keep the active source first unless a
          // materially better, evidence-backed candidate can be promoted.
          final previousUrl = _sourceIndex >= 0 && _sourceIndex < _sources.length
              ? _sources[_sourceIndex] : '';
          final rankedRemote = remote.where((url) =>
              url == previousUrl || !_attemptedSources.contains(url)).toList();
          final known = rankedRemote.toSet();
          final remainder = _sources.where((url) =>
              (url == previousUrl || !_attemptedSources.contains(url)) &&
              known.add(url));
          final recommendedOrder = [...rankedRemote, ...remainder].take(20).toList();
          _allSourcesFailed = false;

          if (hadNoSources && recommendedOrder.isNotEmpty) {
            _sources = recommendedOrder;
            _sourceIndex = 0;
            _attemptedSources.add(_sources.first);
            try {
              _sourceSetupGeneration++;
              await _controller.setupDataSource(_buildDataSource(_sources.first));
              _resetPlaybackWatchdog();
            } catch (_) {
              await _switchToNextSource();
            }
          } else if (recommendedOrder.isNotEmpty) {
            final recommendedUrl = rankedRemote.isNotEmpty ? rankedRemote.first : '';
            final recommendedId = _sourceIdsByUrl[recommendedUrl] ?? '';
            final activeId = _sourceIdsByUrl[previousUrl] ?? '';
            final shouldPromote = previousUrl.isNotEmpty &&
                recommendedUrl.isNotEmpty &&
                recommendedUrl != previousUrl &&
                !_isSwitching &&
                !_userPausedPlayback &&
                !_attemptedSources.contains(recommendedUrl) &&
                SourceSelectionPolicy.shouldPromote(
                  recommendedSourceId: recommendedId,
                  activeSourceId: activeId,
                  hasPlaybackStarted: _hasPlaybackStarted,
                  activeSourceIsRegistered: activeId.isNotEmpty,
                  recommendedScore: _sourceQualityScoresByUrl[recommendedUrl],
                  activeScore: _sourceQualityScoresByUrl[previousUrl],
                  recommendedSamples: _sourceQualitySamplesByUrl[recommendedUrl] ?? 0,
                  activeSamples: _sourceQualitySamplesByUrl[previousUrl] ?? 0,
                );

            if (shouldPromote) {
              // Put the recommended candidate first so any setup failure
              // continues through the remaining best-to-worst candidates.
              _sources = recommendedOrder;
              _sourceIndex = _sources.indexOf(previousUrl);
              final targetIndex = _sources.indexOf(recommendedUrl);
              if (targetIndex >= 0) {
                _pendingSeekPosition ??= _isLiveNow ? null : _capturePlaybackPosition();
                _isSwitching = true;
                _setupFailedDuringSwitch = false;
                _sourceIndex = targetIndex;
                _attemptedSources.add(recommendedUrl);
                _sourceSetupGeneration++;
                final promotionStartedAt = DateTime.now();
                _reportRuntimeEvent(
                  'source_switch_start',
                  sourceUrl: recommendedUrl,
                  detailCode: _hasPlaybackStarted
                      ? 'evidence_rank_promotion'
                      : 'initial_recommendation',
                );
                try {
                  await _controller.setupDataSource(_buildDataSource(recommendedUrl));
                  if (_setupFailedDuringSwitch) {
                    throw StateError('Recommended source failed during setup');
                  }
                  _resetPlaybackWatchdog();
                  _cancelNetworkRecovery();
                  _pendingRecoveryReport = true;
                  _reportRuntimeEvent(
                    'source_switch_success',
                    durationMs: DateTime.now()
                        .difference(promotionStartedAt)
                        .inMilliseconds.clamp(0, 600000).toInt(),
                  );
                  if (mounted) setState(() => _allSourcesFailed = false);
                } catch (_) {
                  _reportRuntimeEvent(
                    'source_switch_failure',
                    detailCode: 'recommended_source_setup_failed',
                    durationMs: DateTime.now()
                        .difference(promotionStartedAt)
                        .inMilliseconds.clamp(0, 600000).toInt(),
                  );
                  _isSwitching = false;
                  await _switchToNextSource();
                  return;
                }
                _isSwitching = false;
                if (_pendingSeekPosition != null && !_isLiveNow) {
                  unawaited(_restorePlaybackPosition());
                }
              }
            } else {
              // Preserve the currently playing source at index 0. The next
              // failover then follows the Backend's measured best alternatives.
              _sources = previousUrl.isEmpty
                  ? recommendedOrder
                  : [
                      previousUrl,
                      ...recommendedOrder.where((url) => url != previousUrl),
                    ].take(20).toList();
              _sourceIndex = previousUrl.isEmpty ? -1 : 0;
              if (previousUrl.isEmpty) {
                await _switchToNextSource();
              }
            }
          }
        }
      }
    } catch (_) {
      // Keep bundled/current sources playable if the server is unreachable.
    } finally {
      _isLoadingRemoteSourceRecords = false;
      if (mounted) setState(() => _isLoadingRemoteSources = false);
      if (mounted) unawaited(_applyPreferredQuality());
    }
  }

  Future<void> _loadPreferredQuality() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final value = prefs.getString('cricket_guru_preferred_quality_v1') ?? 'Auto';
      if (!mounted || !{'Auto', '240p', '360p', '480p'}.contains(value)) return;
      _preferredQuality = value;
      await _applyPreferredQuality();
    } catch (_) {
      // Automatic/adaptive quality remains the safe default.
    }
  }

  Future<void> _applyPreferredQuality() async {
    if (!mounted || _preferredQuality == 'Auto' || _isSwitching ||
        _sourceIndex < 0 || _sourceIndex >= _sources.length) return;
    final sourceUrl = _sources[_sourceIndex];
    final targetUrl = _qualityUrlsBySourceUrl[sourceUrl]?[_preferredQuality];
    if (targetUrl == null || targetUrl.isEmpty ||
        (_activePlaybackUrls[sourceUrl] ?? sourceUrl) == targetUrl) return;
    _pendingSeekPosition ??= _isLiveNow ? null : _capturePlaybackPosition();
    _isSwitching = true;
    _setupFailedDuringSwitch = false;
    try {
      _sourceSetupGeneration++;
      await _controller.setupDataSource(
        _buildDataSource(sourceUrl, playbackUrl: targetUrl),
      );
      if (_setupFailedDuringSwitch) {
        throw StateError('Preferred quality failed during setup');
      }
      _activePlaybackUrls[sourceUrl] = targetUrl;
      _resetPlaybackWatchdog();
    } catch (_) {
      // Keep the already working adaptive stream if the requested rendition is unavailable.
    } finally {
      _isSwitching = false;
      if (_pendingSeekPosition != null && !_isLiveNow) {
        unawaited(_restorePlaybackPosition());
      }
    }
  }

  Future<void> _handlePipNativeCall(MethodCall call) async {
    if (!mounted) return;
    if (call.method == 'onPipModeChanged') {
      final inPip = call.arguments == true;
      setState(() => _isInPictureInPictureMode = inPip);
      _controller.setControlsEnabled(!inPip);
    } else if (call.method == 'pausePlaybackOutsidePip') {
      // Do not leave an invisible background stream running if PiP was unavailable.
      if (_controller.isPlaying() == true) {
        await _controller.pause();
      }
    }
  }

  Future<void> _setAutomaticPictureInPicture(bool enabled) async {
    try {
      await _pipChannel.invokeMethod<void>(
        'setAutoEnterEnabled',
        <String, dynamic>{'enabled': enabled},
      );
    } catch (_) {
      // Non-Android platforms or older native hosts may not expose auto PiP.
    }
  }

  Future<void> _enterPictureInPicture() async {
    try {
      final supported = await _controller.isPictureInPictureSupported();
      if (!mounted) return;
      if (!supported) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Picture-in-Picture is not supported on this device.')),
        );
        return;
      }
      await _controller.enablePictureInPicture(_betterPlayerKey);
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not start Floating Player: $error')),
        );
      }
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (!resumed) {
      _isAppInForeground = false;
      _stopViewerTracking();
      _bufferingTimer?.cancel();
      _bufferingTimer = null;
      _playbackWatchdog?.cancel();
      _playbackWatchdog = null;
      _channelHealthRefreshTimer?.cancel();
      _channelHealthRefreshTimer = null;
      _networkRecoveryTimer?.cancel();
      _networkRecoveryTimer = null;
      _cancelStablePlaybackReset();
      return;
    }

    _isAppInForeground = true;
    _startViewerTracking();
    _resetPlaybackWatchdog();
    _startPlaybackWatchdog();
    if (_isChannelMatch) {
      _startChannelHealthRefresh();
    } else if (_isPreviewSession) {
      // Re-check authoritative match status immediately after returning.
      // The periodic timer may have been suspended while the app was backgrounded.
      unawaited(_checkForActualLiveStatus());
    } else {
      // Refresh approved live candidates immediately; do not wait for a later
      // watchdog failure or the next manual retry.
      unawaited(_loadRemoteSources());
    }
    if (_allSourcesFailed) _scheduleNetworkRecovery();
    if (_isCurrentlyPlaying()) _scheduleStablePlaybackReset();

    // Re-arm the buffering timeout only when the decoder still reports an
    // active buffering state after the app returns to the foreground.
    if (_isCurrentlyBuffering() && !_isSwitching) {
      _bufferingTimer?.cancel();
      _bufferingTimer = Timer(const Duration(seconds: 14), () {
        if (mounted && _isAppInForeground && !_isSwitching) {
          _recoverFromStall('buffering_timeout');
        }
      });
    }
  }

  void _handleConnectivityChange(List<ConnectivityResult> results) {
    final signature = results.map((result) => result.name).toSet().toList()
      ..sort();
    final nextSignature = signature.join(',');
    final previousSignature = _lastConnectivitySignature;
    _lastConnectivitySignature = nextSignature;

    // The first event establishes the baseline; only later transitions matter.
    if (previousSignature == null || previousSignature == nextSignature) return;

    // A disconnect alone must not interrupt the current decoder. Refresh only
    // after a usable network becomes available again.
    final hasUsableNetwork =
        results.any((result) => result != ConnectivityResult.none);
    if (!hasUsableNetwork || !mounted || !_isAppInForeground) return;

    _connectivityRefreshTimer?.cancel();
    _connectivityRefreshTimer = Timer(const Duration(milliseconds: 1200), () {
      _connectivityRefreshTimer = null;
      unawaited(_refreshAfterConnectivityChange());
    });
  }

  Future<void> _refreshAfterConnectivityChange() async {
    if (!mounted || !_isAppInForeground) return;
    if (_isSwitching || _isLoadingRemoteSourceRecords ||
        _isRecoveringFromStall || _isRefreshingChannelHealth) {
      _connectivityRefreshTimer?.cancel();
      _connectivityRefreshTimer = Timer(const Duration(seconds: 2), () {
        _connectivityRefreshTimer = null;
        unawaited(_refreshAfterConnectivityChange());
      });
      return;
    }

    // Reuse the existing approved-source pathways. A healthy active stream is
    // left alone; the existing loaders only add/promote eligible alternatives.
    if (_isPreviewSession) {
      await _loadRemotePreviewSources();
    } else {
      await _loadRemoteSources();
    }

    if (!mounted || !_isAppInForeground) return;
    if (_allSourcesFailed) {
      unawaited(_retryPlayback());
    }
  }

  void _scheduleNetworkRecovery() {
    if (!mounted || !_allSourcesFailed || !_isAppInForeground ||
        _networkRecoveryTimer != null) return;
    // Back off repeated full-list retries during a prolonged outage:
    // 30s, 60s, 120s, 240s, then at most 300s.
    final delaySeconds = (30 * (1 << _networkRetryAttempt)).clamp(30, 300);
    _reportRuntimeEvent(
      'retry_scheduled',
      detailCode: 'retry_in_${delaySeconds}s',
    );
    _networkRecoveryTimer = Timer(Duration(seconds: delaySeconds), () {
      _networkRecoveryTimer = null;
      if (!mounted || !_isAppInForeground || !_allSourcesFailed) return;
      if (_isSwitching || _isRecoveringFromStall ||
          _isLoadingRemoteSourceRecords || _isRefreshingChannelHealth) {
        _scheduleNetworkRecovery();
        return;
      }
      _networkRetryAttempt = (_networkRetryAttempt + 1).clamp(0, 4);
      unawaited(_retryPlayback());
    });
  }

  void _cancelNetworkRecovery() {
    _networkRecoveryTimer?.cancel();
    _networkRecoveryTimer = null;
  }

  bool _isCurrentlyPlaying() {
    try {
      final dynamic value = _controller.videoPlayerController?.value;
      return value != null && value.isPlaying == true && value.isBuffering != true;
    } catch (_) {
      return false;
    }
  }

  void _scheduleStablePlaybackReset() {
    _stablePlaybackTimer?.cancel();
    _stablePlaybackTimer = Timer(const Duration(seconds: 45), () {
      _stablePlaybackTimer = null;
      if (!mounted || !_isAppInForeground || !_isCurrentlyPlaying()) return;
      final currentUrl = _sourceIndex >= 0 && _sourceIndex < _sources.length
          ? _sources[_sourceIndex] : null;
      // A source that has played continuously for 45 seconds is considered
      // recovered. Permit previously failed same-match sources to be retried
      // later, in case the network/provider endpoint has recovered too.
      if (_pendingRecoveryReport) {
        // Count recovery only after the replacement source/rendition has
        // played continuously for the full stability window.
        _reportCurrentSource('recovered');
        _pendingRecoveryReport = false;
      }
      _attemptedSources
        ..clear()
        ..addAll(currentUrl == null ? const <String>[] : <String>[currentUrl]);
      _failoverCount = 0;
      _networkRetryAttempt = 0;
    });
  }

  void _cancelStablePlaybackReset() {
    _stablePlaybackTimer?.cancel();
    _stablePlaybackTimer = null;
  }

  void _startChannelHealthRefresh() {
    _channelHealthRefreshTimer?.cancel();
    // Re-check server-side source health periodically while a channel is open.
    // This lets the player react to recovery without waiting for every local
    // candidate to fail first.
    _channelHealthRefreshTimer = Timer.periodic(
      const Duration(seconds: 30),
      (_) => _refreshChannelSourceHealth(),
    );
  }

  Future<void> _refreshChannelSourceHealth() async {
    if (!mounted || !_isAppInForeground || !_isChannelMatch || _isSwitching || _isLoadingRemoteSourceRecords || _isRecoveringFromStall || _allSourcesFailed || _isRefreshingChannelHealth) return;
    _isRefreshingChannelHealth = true;
    try {
      final records = await ChannelService.fetchChannelSources(_channelId);
      if (!mounted || records.isEmpty || _isSwitching) return;

      final refreshedUrls = <String>[];
      final healthByUrl = <String, String>{};
      for (final record in records) {
        final url = record['url'];
        if (url is! String || url.isEmpty) continue;
        refreshedUrls.add(url);
        healthByUrl[url] = (record['health'] ?? 'pending').toString();
        final headers = record['headers'];
        if (headers is Map) {
          _runtimeHeadersByUrl[url] = {
            for (final entry in headers.entries)
              if (entry.key is String && entry.value is String)
                entry.key as String: entry.value as String,
          };
        }
      }
      if (refreshedUrls.isEmpty) return;

      final currentUrl = _sourceIndex >= 0 && _sourceIndex < _sources.length
          ? _sources[_sourceIndex] : '';
      final currentHealth = healthByUrl[currentUrl] ?? 'unhealthy';
      final bestUrl = refreshedUrls.first;
      final bestHealth = healthByUrl[bestUrl] ?? 'pending';

      // Keep the currently playing source if it is healthy. Never bounce
      // between two healthy feeds just because server priority changed.
      final shouldPromote = currentUrl.isNotEmpty &&
          currentUrl != bestUrl &&
          currentHealth != 'healthy' &&
          bestHealth == 'healthy';

      final known = refreshedUrls.toSet();
      final retained = _sources.where((url) => !known.contains(url));
      _sources = [...refreshedUrls, ...retained].take(20).toList();

      if (!shouldPromote) {
        if (currentUrl.isNotEmpty) _sourceIndex = _sources.indexOf(currentUrl);
        return;
      }

      final previousUrl = currentUrl;
      _pendingSeekPosition ??= _isLiveNow ? null : _capturePlaybackPosition();
      _isSwitching = true;
      _setupFailedDuringSwitch = false;
      _sourceIndex = _sources.indexOf(bestUrl);
      _attemptedSources.add(bestUrl);
      try {
        _sourceSetupGeneration++;
        await _controller.setupDataSource(_buildDataSource(bestUrl));
        if (_setupFailedDuringSwitch) {
          throw StateError('Recovered channel source failed during setup');
        }
        _resetPlaybackWatchdog();
        if (mounted) setState(() => _allSourcesFailed = false);
        _pendingRecoveryReport = true;
      } catch (_) {
        _sourceIndex = _sources.indexOf(previousUrl);
        _isSwitching = false;
        await _switchToNextSource();
        return;
      } finally {
        _isSwitching = false;
      }
      if (_pendingSeekPosition != null && !_isLiveNow) {
        unawaited(_restorePlaybackPosition());
      }
    } catch (_) {
      // A temporary API/network failure must not interrupt a working stream.
    } finally {
      _isRefreshingChannelHealth = false;
    }
  }

  BetterPlayerDataSource _buildDataSource(String url, {String? playbackUrl}) {
    final qualityUrls = _qualityUrlsBySourceUrl[url];
    return BetterPlayerDataSource(
      BetterPlayerDataSourceType.network,
      playbackUrl ?? _activePlaybackUrls[url] ?? url,
      headers: {
        ...widget.match.httpHeaders,
        ...(widget.match.sourceHeaders[url] ?? const <String, String>{}),
        ...(_runtimeHeadersByUrl[url] ?? const <String, String>{}),
      }.isEmpty ? null : {
        ...widget.match.httpHeaders,
        ...(widget.match.sourceHeaders[url] ?? const <String, String>{}),
        ...(_runtimeHeadersByUrl[url] ?? const <String, String>{}),
      },
      liveStream: _isLiveNow,
      useAsmsTracks: true,
      useAsmsAudioTracks: true,
      resolutions: qualityUrls == null || qualityUrls.isEmpty ? null : qualityUrls,
    );
  }

  Future<bool> _tryLowerQualityForCurrentSource() async {
    if (!mounted || _isSwitching || _sourceIndex < 0 || _sourceIndex >= _sources.length) {
      return false;
    }
    final sourceUrl = _sources[_sourceIndex];
    final qualityUrls = _qualityUrlsBySourceUrl[sourceUrl];
    if (qualityUrls == null || qualityUrls.isEmpty) return false;

    const ascending = ['240p', '360p', '480p', '720p', '1080p'];
    final activeUrl = _activePlaybackUrls[sourceUrl] ?? sourceUrl;
    String? activeLabel;
    for (final entry in qualityUrls.entries) {
      if (entry.value == activeUrl) {
        activeLabel = entry.key;
        break;
      }
    }
    final attempts = _qualityFallbackAttempts.putIfAbsent(sourceUrl, () => <String>{});
    final candidates = <String>[];

    if (activeLabel != null) {
      final currentIndex = ascending.indexOf(activeLabel);
      for (var i = currentIndex - 1; i >= 0; i--) {
        final label = ascending[i];
        if (qualityUrls[label] != null && !attempts.contains(label)) {
          candidates.add(label);
        }
      }
    } else {
      // If the master feed stalls, try supplied conservative renditions first.
      for (final label in const ['720p', '480p', '360p', '240p']) {
        if (qualityUrls[label] != null && !attempts.contains(label)) {
          candidates.add(label);
        }
      }
    }
    if (candidates.isEmpty) return false;

    _pendingSeekPosition ??= _isLiveNow ? null : _capturePlaybackPosition();
    for (final targetLabel in candidates) {
      final targetUrl = qualityUrls[targetLabel]!;
      attempts.add(targetLabel);
      _isSwitching = true;
      _setupFailedDuringSwitch = false;
      _bufferingTimer?.cancel();
      try {
        _sourceSetupGeneration++;
        await _controller.setupDataSource(
          _buildDataSource(sourceUrl, playbackUrl: targetUrl),
        );
        if (_setupFailedDuringSwitch) {
          throw StateError('Lower quality rendition failed during setup');
        }
        _activePlaybackUrls[sourceUrl] = targetUrl;
        _pendingRecoveryReport = true;
        _reportRuntimeEvent('quality_fallback', detailCode: targetLabel);
        _resetPlaybackWatchdog();
        if (mounted) setState(() => _allSourcesFailed = false);
        if (_pendingSeekPosition != null && !_isLiveNow) {
          unawaited(_restorePlaybackPosition());
        }
        return true;
      } catch (_) {
        // Try the next lower rendition of this same source before switching feeds.
      } finally {
        _isSwitching = false;
      }
    }
    return false;
  }

  bool _isCurrentlyBuffering() {
    try {
      final dynamic value = _controller.videoPlayerController?.value;
      return value != null && value.isBuffering == true;
    } catch (_) {
      return false;
    }
  }

  Future<void> _recoverFromStall(String errorCode) async {
    if (!mounted || !_isAppInForeground || _isSwitching ||
        _isRecoveringFromStall) return;

    // Buffering can clear just before the timer callback runs. Re-check the
    // decoder state so a recovered connection does not trigger needless
    // quality changes or source switching.
    if (errorCode == 'buffering_timeout' && !_isCurrentlyBuffering()) {
      return;
    }

    final now = DateTime.now();
    final lastAttempt = _lastRecoveryAttemptAt;
    if (lastAttempt != null &&
        now.difference(lastAttempt) < const Duration(seconds: 12)) {
      return;
    }

    // One recovery transaction owns quality fallback and source failover.
    // Concurrent timer/player events are ignored until this transaction ends.
    _isRecoveringFromStall = true;
    _lastRecoveryAttemptAt = now;
    try {
      _reportCurrentSource('stalled', errorCode: errorCode);
      final recoveredAtLowerQuality = await _tryLowerQualityForCurrentSource();
      if (!recoveredAtLowerQuality && mounted && !_isSwitching) {
        await _switchToNextSource();
      }
    } finally {
      _isRecoveringFromStall = false;
    }
  }

  void _startPlaybackWatchdog() {
    _playbackWatchdog?.cancel();
    _playbackWatchdog = Timer.periodic(const Duration(seconds: 5), (_) {
      if (!mounted || !_isAppInForeground || _isSwitching || _allSourcesFailed) return;
      try {
        // BetterPlayer wraps video_player; read the actual decoded playback
        // position rather than treating an HTTP response as proof of playback.
        final dynamic videoController = _controller.videoPlayerController;
        final dynamic value = videoController?.value;
        if (value == null) return;
        if (value.isBuffering == true) {
          _stoppedPlaybackSince = null;
          return;
        }

        final now = DateTime.now();
        if (value.isPlaying != true) {
          // Some network interruptions stop the decoder without emitting a
          // buffering or exception event. Only monitor after playback began,
          // and never override an intentional user pause.
          if (!_hasPlaybackStarted || _userPausedPlayback || _isSwitching) {
            _stoppedPlaybackSince = null;
            return;
          }
          _stoppedPlaybackSince ??= now;
          if (now.difference(_stoppedPlaybackSince!) >=
              const Duration(seconds: 12)) {
            _stoppedPlaybackSince = now;
            _recoverFromStall('playback_stopped');
          }
          return;
        }

        _stoppedPlaybackSince = null;
        final dynamic rawPosition = value.position;
        if (rawPosition is! Duration) return;

        if (_lastPlaybackPosition == null ||
            rawPosition > _lastPlaybackPosition!) {
          _lastPlaybackPosition = rawPosition;
          _lastPlaybackProgressAt = now;
          return;
        }

        if (now.difference(_lastPlaybackProgressAt) >=
            const Duration(seconds: 18)) {
          _lastPlaybackProgressAt = now;
          _recoverFromStall('playback_position_stalled');
        }
      } catch (_) {
        // Some platform/player states do not expose a position yet. Wait for
        // the next watchdog tick rather than failing over on an unknown state.
      }
    });
  }

  String _classifyPlayerError(Object error) {
    final message = error.toString().toLowerCase();
    if (message.contains('timeout') || message.contains('timed out') ||
        message.contains('socketexception') || message.contains('connection reset') ||
        message.contains('connection refused') || message.contains('network is unreachable')) {
      return 'network_timeout';
    }
    if (message.contains('http 4') || message.contains('http 5') ||
        message.contains('status code') || message.contains('responsecode')) {
      return 'server_http_error';
    }
    if (message.contains('format') || message.contains('demux') ||
        message.contains('no stream') || message.contains('invalid data') ||
        message.contains('unsupported container')) {
      return 'invalid_media';
    }
    if (message.contains('decoder') || message.contains('codec') ||
        message.contains('mediacodec') || message.contains('render')) {
      return 'decoder_error';
    }
    return 'unknown_player_error';
  }

  void _reportCurrentSource(String event, {String errorCode = ''}) {
    if (_sourceIndex < 0 || _sourceIndex >= _sources.length) return;
    final sourceId = _sourceIdsByUrl[_sources[_sourceIndex]];
    if (sourceId == null) return; // Bundled URLs are not registered server sources.
    if (event == 'started') {
      _sourcePlaybackStartedAt.putIfAbsent(sourceId, DateTime.now);
      if (!_startedReported.add(sourceId)) return;
    }
    int? durationMs;
    if (event == 'failed' || event == 'stalled' || event == 'recovered') {
      final startedAt = _sourcePlaybackStartedAt.remove(sourceId);
      if (startedAt != null) {
        durationMs = DateTime.now().difference(startedAt).inMilliseconds
            .clamp(0, 600000).toInt();
      }
    }
    unawaited(StreamSourceService.reportPlaybackFeedback(
      matchId: widget.match.id,
      sourceId: sourceId,
      event: event,
      errorCode: errorCode,
      durationMs: durationMs,
    ));
  }

  void _reportRuntimeEvent(
    String event, {
    String? sourceUrl,
    String detailCode = '',
    int? durationMs,
  }) {
    // Channel sources use the separate channel registry/API; do not post
    // channel IDs into the live-match stream diagnostics endpoint.
    if (_isChannelMatch) return;
    final url = sourceUrl ??
        (_sourceIndex >= 0 && _sourceIndex < _sources.length
            ? _sources[_sourceIndex] : '');
    final sourceId = _sourceIdsByUrl[url];
    if (sourceId == null) return;
    unawaited(StreamSourceService.reportRuntimeEvent(
      matchId: widget.match.id,
      sourceId: sourceId,
      event: event,
      detailCode: detailCode,
      durationMs: durationMs,
    ));
  }

  void _resetPlaybackWatchdog() {
    _lastPlaybackPosition = null;
    _lastPlaybackProgressAt = DateTime.now();
  }

  void _handlePlayerEvent(BetterPlayerEvent event) {
    final type = event.betterPlayerEventType;
    // PiP controls remain interactive while the app is backgrounded.
    if (type == BetterPlayerEventType.play) {
      unawaited(_setAutomaticPictureInPicture(true));
    } else if (type == BetterPlayerEventType.pause) {
      unawaited(_setAutomaticPictureInPicture(false));
    }
    if (!_isAppInForeground) return;
    if (type == BetterPlayerEventType.bufferingStart) {
      _reportRuntimeEvent('buffering_start');
      // A long buffering episode is treated as a possible stalled source.
      _bufferingTimer?.cancel();
      _bufferingTimer = Timer(const Duration(seconds: 14), () {
        if (mounted && _isAppInForeground && !_isSwitching) {
          _recoverFromStall('buffering_timeout');
        }
      });
    } else if (type == BetterPlayerEventType.bufferingEnd ||
        type == BetterPlayerEventType.play ||
        type == BetterPlayerEventType.initialized) {
      if (type == BetterPlayerEventType.bufferingEnd) {
        _reportRuntimeEvent('buffering_end');
      }
      if (type == BetterPlayerEventType.play) {
        _hasPlaybackStarted = true;
        _userPausedPlayback = false;
        _stoppedPlaybackSince = null;
        if (_pendingRecoveryReport) _reportRuntimeEvent('network_recovered');
        _reportRuntimeEvent('buffering_end');
        _cancelNetworkRecovery();
        _scheduleStablePlaybackReset();
        _reportCurrentSource('started');
        _failoverCount = 0;
        _lastRecoveryAttemptAt = null;
      }
      if (type == BetterPlayerEventType.initialized &&
          _pendingSeekPosition != null && !_isLiveNow) {
        unawaited(_restorePlaybackPosition());
      }
      _bufferingTimer?.cancel();
      _resetPlaybackWatchdog();
    } else if (type == BetterPlayerEventType.pause) {
      // A deliberate user pause must never be mistaken for a network stall.
      if (!_isSwitching) {
        _userPausedPlayback = true;
        _stoppedPlaybackSince = null;
      }
    } else if (type == BetterPlayerEventType.exception) {
      _reportCurrentSource('failed', errorCode: _classifyPlayerError(event));
      _bufferingTimer?.cancel();
      if (_isSwitching) {
        _setupFailedDuringSwitch = true;
      } else {
        _switchToNextSource();
      }
    }
  }

  Future<void> _retryPlayback() async {
    if (_isSwitching || _isRecoveringFromStall ||
        _isLoadingRemoteSourceRecords || !mounted) return;
    _cancelNetworkRecovery();
    setState(() {
      _allSourcesFailed = false;
      _isLoadingRemoteSources = true;
    });
    _sourceIndex = -1;
    _attemptedSources.clear();
    _resetPlaybackWatchdog();
    if (_isPreviewSession) {
      try {
        final records = await StreamSourceService.fetchPreviewSourceRecords(widget.match.id);
        if (!mounted) return;
        for (final record in records) {
          final url = record['url'];
          final sourceId = record['source_id'];
          if (url is! String || url.isEmpty) continue;
          if (sourceId is String) _sourceIdsByUrl[url] = sourceId;
          final qualities = <String, String>{};
          for (final label in const ['240p', '360p', '480p', '720p', '1080p']) {
            final value = record['quality:$label'];
            if (value is String && value.isNotEmpty) qualities[label] = value;
          }
          if (qualities.isNotEmpty) _qualityUrlsBySourceUrl[url] = qualities;
        }
        _sources = _uniqueSourceUrls(records.map((record) => record['url']))
            .take(20).toList();
        _sourceIndex = -1;
        _attemptedSources.clear();
      } catch (_) {
        // Keep the retry path safe if the preview endpoint is temporarily unavailable.
      }
    } else {
      await _loadRemoteSources();
    }
    if (!mounted) return;
    setState(() => _isLoadingRemoteSources = false);
    if (_sources.isNotEmpty) {
      // Preview retries must reload approved preview feeds, not the live-only endpoint.
      // The same source-switch routine then tries each fresh candidate in priority order.
      if (_sourceIndex < 0) await _switchToNextSource();
    } else {
      setState(() => _allSourcesFailed = true);
      _scheduleNetworkRecovery();
    }
  }

  Duration? _capturePlaybackPosition() {
    try {
      final dynamic value = _controller.videoPlayerController?.value;
      final dynamic position = value?.position;
      return position is Duration && position > Duration.zero ? position : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> _restorePlaybackPosition() async {
    final position = _pendingSeekPosition;
    final setupGeneration = _sourceSetupGeneration;
    if (position == null || _isLiveNow || !mounted) return;
    try {
      await Future<void>.delayed(const Duration(milliseconds: 350));
      // A newer source/quality setup may have completed during this delay.
      // Never apply an old source's position to a different playback session.
      if (!mounted || _isLiveNow || _isSwitching ||
          setupGeneration != _sourceSetupGeneration) return;
      await _controller.seekTo(position);
      if (setupGeneration == _sourceSetupGeneration) {
        _pendingSeekPosition = null;
      }
    } catch (_) {
      // Keep the pending position for a later safe retry if seeking is unsupported.
    }
  }

  Future<void> _switchToNextSource() async {
    if (_isSwitching || !mounted) return;
    _isSwitching = true;
    _bufferingTimer?.cancel();
    _pendingSeekPosition ??= _isLiveNow ? null : _capturePlaybackPosition();
    _resetPlaybackWatchdog();

    var nextIndex = _sourceIndex + 1;
    if (nextIndex >= _sources.length) {
      // Refresh once the current list is exhausted; newly approved healthy
      // backups may have appeared while the viewer was watching.
      try {
        final refreshed = _isChannelMatch
            ? await ChannelService.fetchChannelSources(_channelId)
            : _isPreviewSession
                ? await StreamSourceService.fetchPreviewSourceRecords(widget.match.id)
                : await StreamSourceService.fetchHealthySourceRecords(widget.match.id);
        for (final record in refreshed) {
          final url = record['url'];
          final sourceId = record['source_id'];
          if (url != null && sourceId != null) _sourceIdsByUrl[url] = sourceId;
          final headers = record['headers'];
          if (url is String && headers is Map) {
            _runtimeHeadersByUrl[url] = {
              for (final entry in headers.entries)
                if (entry.key is String && entry.value is String)
                  entry.key as String: entry.value as String,
            };
          }
          if (url != null) {
            final qualities = <String, String>{};
            for (final label in const ['240p', '360p', '480p', '720p', '1080p']) {
              final qualityUrl = record['quality:$label'];
              if (qualityUrl != null) qualities[label] = qualityUrl;
            }
            if (qualities.isNotEmpty) _qualityUrlsBySourceUrl[url] = qualities;
          }
        }
        final fresh = _uniqueSourceUrls(
          refreshed.map((record) => record['url']),
        ).where((url) => !_attemptedSources.contains(url) &&
            !_sources.contains(url)).toList();
        _sources = [..._sources, ...fresh].take(20).toList();
      } catch (_) {
        // Keep the already-known backup list if the API is temporarily offline.
      }
    }
    if (nextIndex >= _sources.length) {
      _reportRuntimeEvent('retry_exhausted', detailCode: 'no_remaining_source');
      _isSwitching = false;
      if (mounted) setState(() => _allSourcesFailed = true);
      _scheduleNetworkRecovery();
      return;
    }

    // Exponential backoff limits rapid repeated reconnect attempts.
    _failoverCount += 1;
    final delayMs = _failoverCount >= 4 ? 4000 : 500 * (1 << (_failoverCount - 1));
    await Future<void>.delayed(Duration(milliseconds: delayMs));
    if (!mounted) {
      _isSwitching = false;
      return;
    }

    // Advance before setup so an exception during setup cannot retry the
    // same source recursively.
    final switchStartedAt = DateTime.now();
    // Attribute the switch attempt to its target source so start/success/failure
    // events remain grouped under the same source in Admin analytics.
    _reportRuntimeEvent('source_switch_start', sourceUrl: _sources[nextIndex],
        detailCode: 'source_change');
    _sourceIndex = nextIndex;
    _attemptedSources.add(_sources[nextIndex]);
    _pendingRecoveryReport = true;
    _setupFailedDuringSwitch = false;
    _resetPlaybackWatchdog();
    try {
      _sourceSetupGeneration++;
      await _controller.setupDataSource(_buildDataSource(_sources[nextIndex]));
      if (_setupFailedDuringSwitch) {
        throw StateError('The selected backup source failed during setup');
      }
      _resetPlaybackWatchdog();
      _cancelNetworkRecovery();
      _reportRuntimeEvent(
        'source_switch_success',
        durationMs: DateTime.now().difference(switchStartedAt).inMilliseconds.clamp(0, 600000).toInt(),
      );
      if (mounted) setState(() => _allSourcesFailed = false);
    } catch (_) {
      _reportRuntimeEvent(
        'source_switch_failure',
        detailCode: 'setup_failed',
        durationMs: DateTime.now().difference(switchStartedAt).inMilliseconds.clamp(0, 600000).toInt(),
      );
      _isSwitching = false;
      await _switchToNextSource();
      return;
    }
    _isSwitching = false;
    if (_pendingSeekPosition != null && !_isLiveNow) {
      unawaited(_restorePlaybackPosition());
    }
  }

  @override
  void dispose() {
    _pipChannel.setMethodCallHandler(null);
    unawaited(_setAutomaticPictureInPicture(false));
    _bufferingTimer?.cancel();
    _playbackWatchdog?.cancel();
    _channelHealthRefreshTimer?.cancel();
    _matchStatusTimer?.cancel();
    _connectivityRefreshTimer?.cancel();
    _connectivitySubscription?.cancel();
    _viewerHeartbeatTimer?.cancel();
    _viewerCountTimer?.cancel();
    unawaited(StreamSourceService.endActiveViewerSession());
    _cancelNetworkRecovery();
    _cancelStablePlaybackReset();
    WidgetsBinding.instance.removeObserver(this);
    unawaited(_restorePortraitMode());
    _controller.removeEventsListener(_handlePlayerEvent);
    _controller.dispose();
    super.dispose();
  }

  Future<void> _setLandscapeMode() async {
    await SystemChrome.setPreferredOrientations(const [
      DeviceOrientation.landscapeLeft,
      DeviceOrientation.landscapeRight,
    ]);
    await SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
  }

  Future<void> _setPortraitMode() async {
    await SystemChrome.setPreferredOrientations(const [
      DeviceOrientation.portraitUp,
    ]);
    await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
  }

  Future<void> _restorePortraitMode() async {
    await SystemChrome.setPreferredOrientations(const [
      DeviceOrientation.portraitUp,
    ]);
    await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
  }

  Widget _buildVideoSurface({required bool landscape}) {
    return Stack(
      fit: StackFit.expand,
      children: [
        _sources.isEmpty
            ? Center(
                child: _isLoadingRemoteSources
                    ? const Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          CircularProgressIndicator(color: Colors.orange),
                          SizedBox(height: 10),
                          Text('Finding an active live source…',
                              style: TextStyle(color: Colors.white70)),
                        ],
                      )
                    : const Text(
                        'No valid stream source is available.',
                        style: TextStyle(color: Colors.white70),
                      ),
              )
            : BetterPlayer(key: _betterPlayerKey, controller: _controller),
        if (_allSourcesFailed)
          Container(
            color: Colors.black87,
            alignment: Alignment.center,
            padding: const EdgeInsets.all(20),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text(
                  'All verified streams for this match are currently unavailable.',
                  textAlign: TextAlign.center,
                  style: TextStyle(color: Colors.white),
                ),
                const SizedBox(height: 12),
                ElevatedButton.icon(
                  onPressed: _retryPlayback,
                  icon: const Icon(Icons.refresh, color: Colors.black),
                  label: const Text('Try Again',
                      style: TextStyle(color: Colors.black)),
                  style: ElevatedButton.styleFrom(backgroundColor: Colors.orange),
                ),
              ],
            ),
          ),
        if (landscape)
          Positioned(
            top: 8,
            left: 8,
            child: SafeArea(
              child: Material(
                color: Colors.black54,
                shape: const CircleBorder(),
                child: IconButton(
                  tooltip: 'Back',
                  onPressed: () => Navigator.maybePop(context),
                  icon: const Icon(Icons.arrow_back, color: Colors.white),
                ),
              ),
            ),
          ),
        if (!_isChannelMatch)
          Positioned(
            top: 8,
            right: 8,
            child: SafeArea(
              child: Material(
                color: Colors.black54,
                shape: const CircleBorder(),
                child: IconButton(
                  tooltip: landscape ? 'Portrait view' : 'Landscape full screen',
                  onPressed: landscape ? _setPortraitMode : _setLandscapeMode,
                  icon: Icon(
                    landscape ? Icons.stay_current_portrait : Icons.screen_rotation,
                    color: Colors.white,
                  ),
                ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _buildRelatedMatchList() {
    final related = widget.relatedMatches
        .where((item) => item.id != widget.match.id &&
            (item.isLive && !item.isFinished || item.isUpcoming))
        .toList(growable: false);
    if (related.isEmpty) {
      return const Center(
        child: Text('No other live or upcoming matches.',
            style: TextStyle(color: Colors.white60)),
      );
    }
    return ListView.separated(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 16),
      itemCount: related.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (context, index) {
        final item = related[index];
        final live = item.isLive && !item.isFinished;
        return Material(
          color: const Color(0xFF151B26),
          borderRadius: BorderRadius.circular(10),
          child: ListTile(
            leading: Icon(
              live ? Icons.play_circle_fill : Icons.schedule,
              color: live ? Colors.redAccent : Colors.orangeAccent,
            ),
            title: Text(
              item.title.isNotEmpty ? item.title : '${item.team1} vs ${item.team2}',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
            ),
            subtitle: Text(
              live ? 'LIVE NOW' : (item.time.isNotEmpty ? item.time : 'UPCOMING'),
              style: TextStyle(color: live ? Colors.redAccent : Colors.white60),
            ),
            trailing: const Icon(Icons.chevron_right, color: Colors.white54),
            onTap: () {
              if (live) {
                Navigator.pushReplacement(
                  context,
                  MaterialPageRoute(
                    builder: (_) => PlayerScreen(
                      match: item,
                      relatedMatches: widget.relatedMatches,
                    ),
                  ),
                );
              } else {
                Navigator.push(
                  context,
                  MaterialPageRoute(
                    builder: (_) => MatchDetailsScreen(match: item),
                  ),
                );
              }
            },
          ),
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_isInPictureInPictureMode) {
      return Scaffold(
        backgroundColor: Colors.black,
        body: Center(
          child: AspectRatio(
            aspectRatio: 16 / 9,
            child: BetterPlayer(key: _betterPlayerKey, controller: _controller),
          ),
        ),
      );
    }
    return OrientationBuilder(
      builder: (context, orientation) {
        final landscape = orientation == Orientation.landscape && !_isChannelMatch;
        return Scaffold(
          backgroundColor: Colors.black,
          appBar: landscape
              ? null
              : AppBar(
                  backgroundColor: Colors.black54,
                  title: Text(
                    '${widget.match.team1} vs ${widget.match.team2}',
                    style: const TextStyle(fontSize: 14),
                  ),
                  actions: [
                    IconButton(
                      tooltip: 'Floating Player',
                      onPressed: _enterPictureInPicture,
                      icon: const Icon(Icons.picture_in_picture_alt),
                    ),
                    Padding(
                      padding: const EdgeInsets.only(right: 15.0),
                      child: Row(
                        children: [
                          const Icon(Icons.remove_red_eye, color: Colors.cyan, size: 16),
                          const SizedBox(width: 4),
                          Text(
                            _activeViewerCount == null ? '—' : _activeViewerCount.toString(),
                            style: const TextStyle(color: Colors.white, fontSize: 13),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
          body: landscape
              ? SizedBox.expand(child: _buildVideoSurface(landscape: true))
              : Column(
                  children: [
                    AspectRatio(
                      aspectRatio: 16 / 9,
                      child: _buildVideoSurface(landscape: false),
                    ),
                    if (!_isChannelMatch) ...[
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.fromLTRB(14, 10, 14, 4),
                        child: const Text(
                          'More Live & Upcoming Matches',
                          style: TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.bold,
                            fontSize: 15,
                          ),
                        ),
                      ),
                      Expanded(child: _buildRelatedMatchList()),
                    ],
                  ],
                ),
        );
      },
    );
  }
}
