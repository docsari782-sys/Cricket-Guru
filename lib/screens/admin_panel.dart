import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import '../services/stream_source_service.dart';
import 'channel_manager_screen.dart';
import 'admin_ai_assistant_screen.dart';
import 'ai_zero_cost_control_screen.dart';
import 'discovery_feed_manager_screen.dart';
import 'discovery_review_screen.dart';

class AdminPanelScreen extends StatefulWidget {
  final String adminToken;

  const AdminPanelScreen({super.key, required this.adminToken});

  @override
  State<AdminPanelScreen> createState() => _AdminPanelScreenState();
}

class _AdminPanelScreenState extends State<AdminPanelScreen> {
  // ==========================================
  // 🚀 ১. রিয়েল-টাইম ডাটা ভেরিয়েবল
  // ==========================================
  bool isBotOnline = false;
  bool isMaintenanceMode = false;
  String _lastCreatedMatchId = '';

  Timer? _healthTimer;
  String _streamAdminToken = '';
  Map<String, dynamic>? _serverHealth;
  Map<String, dynamic>? _streamHealth;
  Map<String, dynamic>? _channelHealth;
  bool _channelCheckBusy = false;
  Map<String, dynamic>? _botStatus;
  bool _botControlBusy = false;
  Duration? _serverPing;
  DateTime? _healthCheckedAt;
  bool _healthBusy = false;
  String? _healthError;

  @override
  void initState() {
    super.initState();
    _streamAdminToken = widget.adminToken;
    unawaited(_refreshServerHealth());
    _healthTimer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (_streamAdminToken.isNotEmpty) _refreshServerHealth();
    });
  }

  @override
  void dispose() {
    _healthTimer?.cancel();
    super.dispose();
  }

  int _sourceCount(String key) {
    final counts = _streamHealth?['by_reliability'];
    if (counts is! Map) return 0;
    final value = counts[key];
    return value is num ? value.toInt() : int.tryParse('$value') ?? 0;
  }

  int get _healthySourceCount => _sourceCount('healthy');
  int get _channelHealthyCount => _channelCountByHealth('healthy_count');
  int get _channelDegradedCount => _channelCountByHealth('degraded_count');
  int get _channelUnhealthyCount => _channelCountByHealth('unhealthy_count');
  int get _unhealthySourceCount =>
      _sourceCount('probe_unhealthy') + _sourceCount('probe_degraded');
  String get _serverUptime {
    final raw = _serverHealth?['uptime_seconds'];
    if (raw is! num) return '—';
    final duration = Duration(seconds: raw.toInt());
    final hours = duration.inHours;
    final minutes = duration.inMinutes.remainder(60);
    final seconds = duration.inSeconds.remainder(60);
    return hours > 0 ? '${hours}h ${minutes}m' : '${minutes}m ${seconds}s';
  }

  Future<void> _refreshServerHealth() async {
    if (_healthBusy) return;
    _healthBusy = true;
    if (mounted) setState(() {});
    final stopwatch = Stopwatch()..start();
    try {
      final health = await StreamSourceService.fetchServerHealth();
      stopwatch.stop();
      if (!mounted) return;
      setState(() {
        _serverHealth = health;
        _serverPing = stopwatch.elapsed;
        _healthCheckedAt = DateTime.now();
        _healthError = null;
      });
      if (_streamAdminToken.isNotEmpty) {
        try {
          final streamSummary = await StreamSourceService.fetchStreamHealthSummary(
            adminToken: _streamAdminToken,
          );
          final botStatus = await StreamSourceService.fetchBotStatus(
            adminToken: _streamAdminToken,
          );
          final channelSummary = await StreamSourceService.fetchChannelHealthAdmin(
            adminToken: _streamAdminToken,
          );
          if (!mounted) return;
          setState(() {
            _streamHealth = streamSummary;
            _channelHealth = channelSummary;
            _botStatus = botStatus;
            isBotOnline = botStatus['enabled'] == true;
            isMaintenanceMode = botStatus['maintenance_mode'] == true;
          });
        } catch (error) {
          if (!mounted) return;
          setState(() => _healthError = 'Server reachable; admin telemetry unavailable: $error');
        }
      }
    } catch (error) {
      if (!mounted) return;
      setState(() => _healthError = error.toString());
    } finally {
      _healthBusy = false;
      if (mounted) setState(() {});
    }
  }

  int _channelCountByHealth(String field) {
    final channels = _channelHealth?['channels'];
    if (channels is! List) return 0;
    var total = 0;
    for (final item in channels) {
      if (item is Map) {
        final value = item[field];
        if (value is num) total += value.toInt();
      }
    }
    return total;
  }

  List<Map<String, dynamic>> _problemChannels() {
    final channels = _channelHealth?['channels'];
    if (channels is! List) return const [];
    return channels.whereType<Map>().map((item) => Map<String, dynamic>.from(item))
        .where((item) {
          final unhealthy = item['unhealthy_count'] is num ? (item['unhealthy_count'] as num).toInt() : 0;
          final degraded = item['degraded_count'] is num ? (item['degraded_count'] as num).toInt() : 0;
          return unhealthy > 0 || degraded > 0;
        }).take(10).toList();
  }

  Future<void> _checkChannelsNow() async {
    if (_streamAdminToken.isEmpty || _channelCheckBusy) return;
    setState(() => _channelCheckBusy = true);
    try {
      await StreamSourceService.checkChannelHealthNow(adminToken: _streamAdminToken);
      await _refreshServerHealth();
      if (mounted) _showSnackBar('Channel health check completed.', Colors.green);
    } catch (error) {
      if (mounted) _showSnackBar('Channel health check failed: $error', Colors.red);
    } finally {
      if (mounted) setState(() => _channelCheckBusy = false);
    }
  }

  String _formatHealthCheckTime(Object? value) {
    if (value == null || value.toString().isEmpty) return 'Not checked yet';
    final parsed = DateTime.tryParse(value.toString());
    if (parsed == null) return value.toString();
    return parsed.toLocal().toString().split('.').first;
  }

  List<Map<String, dynamic>> _streamHealthRows() {
    final raw = _streamHealth?['sources'];
    if (raw is! List) return const [];
    final rows = raw.whereType<Map>()
        .map((item) => Map<String, dynamic>.from(item)).toList();
    rows.sort((left, right) {
      int rank(Map<String, dynamic> item) {
        final state = (item['reliability_label'] ?? item['health'] ?? 'pending').toString();
        if (state == 'probe_unhealthy' || state == 'probe_degraded' ||
            state == 'viewer_reports_weak') return 0;
        if (state == 'pending') return 1;
        return 2;
      }
      return rank(left).compareTo(rank(right));
    });
    return rows.take(12).toList();
  }

  Widget _buildStreamSourceHealthDetails() {
    final sources = _streamHealthRows();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text('Live Match Stream Sources',
            style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        _buildServerRow('Total enabled live sources',
            (_streamHealth?['live_source_count'] ?? '—').toString(), Colors.white70),
        _buildServerRow('Healthy',
            _streamHealth == null ? '—' : '$_healthySourceCount', Colors.greenAccent),
        _buildServerRow('Degraded / Unhealthy',
            _streamHealth == null ? '—' : '$_unhealthySourceCount', Colors.redAccent),
        const SizedBox(height: 8),
        if (_streamHealth == null)
          const Text('Connect admin API to load stream source monitoring.',
              style: TextStyle(color: Colors.white38, fontSize: 11))
        else if (sources.isEmpty)
          const Text('No enabled live match sources are currently reported.',
              style: TextStyle(color: Colors.white54, fontSize: 11))
        else ...sources.map((source) {
          final label = (source['label'] ?? source['source_id'] ?? 'Source').toString();
          final sourceId = (source['source_id'] ?? '').toString();
          final match = (source['match_id'] ?? '').toString();
          final state = (source['reliability_label'] ?? source['health'] ?? 'pending').toString();
          final failures = source['consecutive_failures'] ?? 0;
          final lastError = (source['last_error'] ?? '').toString();
          final checkedAt = _formatHealthCheckTime(source['checked_at']);
          final started = source['feedback_started'] ?? 0;
          final stalled = source['feedback_stalled'] ?? 0;
          final failed = source['feedback_failed'] ?? 0;
          final recovered = source['feedback_recovered'] ?? 0;
          final samples = source['feedback_sample_count'] ?? 0;
          final score = source['feedback_score'];
          final reliabilityScore = source['reliability_score'] ?? '—';
          final priorityAdvice = (source['priority_advice'] ?? 'collect_more_health_data').toString();
          final recoveredAverageMs = source['feedback_recovered_average_duration_ms'];
          final failureAverageMs = source['feedback_failure_average_duration_ms'];
          final historicalDomain = (source['historical_domain'] ?? '').toString();
          final historicalScore = source['historical_domain_score'];
          final historicalSamples = source['historical_domain_sample_count'] ?? 0;
          final historicalMatches = source['historical_domain_match_count'] ?? 0;
          final historicalUsed = source['historical_domain_used'] == true;
          final stateColor = state == 'healthy' ? Colors.greenAccent
              : state == 'probe_unhealthy' ? Colors.redAccent
              : state == 'probe_degraded' || state == 'viewer_reports_weak'
                  ? Colors.orangeAccent : Colors.white54;
          return Container(
            width: double.infinity,
            margin: const EdgeInsets.only(top: 7),
            padding: const EdgeInsets.all(9),
            decoration: BoxDecoration(
              color: const Color(0xFF10151e),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: stateColor.withOpacity(0.35)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(child: Text('$label • $match',
                        style: const TextStyle(color: Colors.white, fontSize: 11,
                            fontWeight: FontWeight.w600))),
                    Text(state, style: TextStyle(color: stateColor, fontSize: 10,
                        fontWeight: FontWeight.bold)),
                  ],
                ),
                if (sourceId.isNotEmpty)
                  Text('Source ID: $sourceId',
                      style: const TextStyle(color: Colors.white38, fontSize: 9)),
                const SizedBox(height: 4),
                Text('Probe failures: $failures • Last check: $checkedAt',
                    style: const TextStyle(color: Colors.white60, fontSize: 10)),
                if (lastError.isNotEmpty)
                  Text('Latest probe error: $lastError',
                      style: const TextStyle(color: Colors.redAccent, fontSize: 10)),
                const Divider(color: Colors.white10, height: 12),
                Text('Player reports (15 min): Started $started • Stalled $stalled • Failed $failed • Recovered $recovered',
                    style: const TextStyle(color: Colors.white70, fontSize: 9)),
                Text('Feedback samples: $samples'
                    '${score == null ? '' : ' • Feedback score: $score'}',
                    style: const TextStyle(color: Colors.white38, fontSize: 9)),
                Text('Avg playback before recovery: ${recoveredAverageMs ?? '—'} ms'
                    ' • Before failure/stall: ${failureAverageMs ?? '—'} ms',
                    style: const TextStyle(color: Colors.white38, fontSize: 9)),
                Text('Reliability score: $reliabilityScore / 100 • $priorityAdvice',
                    style: const TextStyle(color: Colors.amberAccent, fontSize: 9)),
                Text('12-hour domain history ($historicalDomain): '
                    '${historicalUsed ? 'score $historicalScore/100 • $historicalSamples reports across $historicalMatches other matches' : 'not enough independent history ($historicalSamples reports / $historicalMatches matches)'}',
                    style: const TextStyle(color: Colors.white38, fontSize: 9)),
              ],
            ),
          );
        }),
        if (_streamHealth != null)
          const Padding(
            padding: EdgeInsets.only(top: 7),
            child: Text(
              'Viewer reports are diagnostic hints only; they do not automatically disable a source or override server probe health.',
              style: TextStyle(color: Colors.white38, fontSize: 9),
            ),
          ),
      ],
    );
  }

  Widget _buildChannelHealthDetails() {
    final issues = _problemChannels();
    final channelItems = _channelHealth?['channels'];
    final channelTotal = channelItems is List ? channelItems.length : 0;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text('Country Channel Monitoring',
            style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        _buildServerRow('Channels monitored',
            _channelHealth == null ? '—' : '$channelTotal', Colors.white70),
        _buildServerRow('Healthy sources', _channelHealth == null ? '—' : '$_channelHealthyCount', Colors.greenAccent),
        _buildServerRow('Degraded sources', _channelHealth == null ? '—' : '$_channelDegradedCount', Colors.orangeAccent),
        _buildServerRow('Unhealthy sources', _channelHealth == null ? '—' : '$_channelUnhealthyCount', Colors.redAccent),
        const SizedBox(height: 6),
        if (_channelHealth == null)
          const Text('Connect admin API to load channel monitoring.',
              style: TextStyle(color: Colors.white38, fontSize: 11))
        else if (issues.isEmpty)
          const Text('No channel with degraded or unhealthy sources reported.',
              style: TextStyle(color: Colors.greenAccent, fontSize: 11))
        else
          ...issues.map((channel) {
            final name = (channel['name'] ?? channel['channel_id'] ?? 'Channel').toString();
            final country = (channel['country'] ?? '').toString();
            final bad = channel['unhealthy_count'] ?? 0;
            final degraded = channel['degraded_count'] ?? 0;
            return Padding(
              padding: const EdgeInsets.only(top: 7),
              child: Text('$name${country.isEmpty ? '' : ' • $country'}\nUnhealthy: $bad • Degraded: $degraded',
                  style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
            );
          }),
        const SizedBox(height: 10),
        SizedBox(
          width: double.infinity,
          child: OutlinedButton.icon(
            onPressed: _channelCheckBusy || _healthBusy || _streamAdminToken.isEmpty
                ? null : _checkChannelsNow,
            icon: Icon(_channelCheckBusy ? Icons.sync : Icons.health_and_safety, color: Colors.amber),
            label: Text(_channelCheckBusy ? 'Checking Channels...' : 'Run Channel Health Check Now',
                style: const TextStyle(color: Colors.amber)),
          ),
        ),
      ],
    );
  }

  Future<void> _connectServerHealth() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Admin session expired. Please sign in again.', Colors.orange);
      return;
    }
    await _refreshServerHealth();
  }

  // ==========================================
  // 🚀 ২. অ্যাকশন ফাংশন (বট কমান্ড ও নোটিফিকেশন)
  // ==========================================
  void _showSnackBar(String message, Color color) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(message, style: const TextStyle(fontWeight: FontWeight.bold)),
        backgroundColor: color,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
    );
  }

  Future<void> _setBotEnabled(bool enabled) async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect Server Health and enter the admin token first.', Colors.orange);
      return;
    }
    if (_botControlBusy) return;
    setState(() => _botControlBusy = true);
    try {
      await StreamSourceService.controlBot(
        adminToken: _streamAdminToken,
        action: enabled ? 'start' : 'stop',
      );
      await _refreshServerHealth();
      if (mounted) {
        _showSnackBar(enabled ? 'Automation Bot enabled on server.' : 'Automation Bot disabled on server.',
            enabled ? Colors.green : Colors.orange);
      }
    } catch (error) {
      if (mounted) _showSnackBar('Bot control failed: $error', Colors.red);
    } finally {
      if (mounted) setState(() => _botControlBusy = false);
    }
  }

  Future<void> _setMaintenanceMode(bool enabled) async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before changing Maintenance Mode.', Colors.orange);
      return;
    }
    if (_botControlBusy) return;
    setState(() => _botControlBusy = true);
    try {
      await StreamSourceService.controlBot(
        adminToken: _streamAdminToken,
        action: enabled ? 'maintenance_on' : 'maintenance_off',
      );
      await _refreshServerHealth();
      if (mounted) {
        _showSnackBar(
          enabled ? 'Maintenance Mode enabled on server.' : 'Maintenance Mode disabled on server.',
          enabled ? Colors.orange : Colors.green,
        );
      }
    } catch (error) {
      if (mounted) _showSnackBar('Maintenance Mode update failed: $error', Colors.red);
    } finally {
      if (mounted) setState(() => _botControlBusy = false);
    }
  }

  Future<void> _showServerActivityLog() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server first.', Colors.orange);
      return;
    }
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Server Activity & Error Log',
            style: TextStyle(color: Colors.amber)),
        content: SizedBox(
          width: double.maxFinite,
          child: FutureBuilder<Map<String, dynamic>>(
            future: StreamSourceService.fetchServerEvents(
              adminToken: _streamAdminToken,
              limit: 100,
            ),
            builder: (context, snapshot) {
              if (snapshot.connectionState != ConnectionState.done) {
                return const SizedBox(
                  height: 100,
                  child: Center(child: CircularProgressIndicator()),
                );
              }
              if (snapshot.hasError) {
                return Text('Could not load server log: ${snapshot.error}',
                    style: const TextStyle(color: Colors.redAccent));
              }
              final events = snapshot.data?['events'];
              if (events is! List || events.isEmpty) {
                return const Text('No server events recorded.',
                    style: TextStyle(color: Colors.white70));
              }
              return SizedBox(
                height: 420,
                child: ListView.separated(
                  shrinkWrap: true,
                  itemCount: events.length,
                  separatorBuilder: (_, __) =>
                      const Divider(color: Colors.white12),
                  itemBuilder: (context, index) {
                    final item = events[index];
                    if (item is! Map) return const SizedBox.shrink();
                    final level = (item['level'] ?? 'INFO').toString();
                    final color = level == 'ERROR' || level == 'CRITICAL'
                        ? Colors.redAccent
                        : level == 'WARNING' ? Colors.orangeAccent : Colors.greenAccent;
                    return ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(
                        '${item['event'] ?? 'Event'} • $level',
                        style: TextStyle(color: color, fontSize: 12,
                            fontWeight: FontWeight.bold),
                      ),
                      subtitle: Text(
                        '${item['created_at'] ?? ''}\\n${item['details'] ?? ''}',
                        style: const TextStyle(color: Colors.white70, fontSize: 10),
                      ),
                    );
                  },
                ),
              );
            },
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('Close'),
          ),
        ],
      ),
    );
  }

  Future<void> _showAnnouncementEditor() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before editing announcements.', Colors.orange);
      return;
    }
    final message = TextEditingController();
    final link = TextEditingController();
    bool enabled = true;
    bool busy = true;
    String? errorText;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (context, setDialogState) {
          Future<void> load() async {
            try {
              final data = await StreamSourceService.fetchAnnouncement();
              message.text = data['text'] as String;
              link.text = data['link_url'] as String;
              setDialogState(() {
                enabled = data['enabled'] == true;
                busy = false;
                errorText = null;
              });
            } catch (error) {
              setDialogState(() {
                busy = false;
                errorText = error.toString();
              });
            }
          }
          if (busy && message.text.isEmpty && errorText == null) {
            // Load once when the dialog first builds.
            load();
          }
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Home Screen Announcement',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    _streamField(message, 'Announcement text (max 240)', maxLines: 2),
                    _streamField(link, 'Optional HTTP/HTTPS link'),
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      title: const Text('Show announcement',
                          style: TextStyle(color: Colors.white)),
                      value: enabled,
                      activeColor: Colors.amber,
                      onChanged: busy ? null : (value) => setDialogState(() => enabled = value),
                    ),
                    if (errorText != null)
                      Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : () async {
                  setDialogState(() {
                    busy = true;
                    errorText = null;
                  });
                  await load();
                },
                child: const Text('Reload'),
              ),
              TextButton(
                onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
              ElevatedButton(
                onPressed: busy ? null : () async {
                  setDialogState(() {
                    busy = true;
                    errorText = null;
                  });
                  try {
                    await StreamSourceService.updateAnnouncement(
                      adminToken: _streamAdminToken,
                      text: message.text,
                      enabled: enabled,
                      linkUrl: link.text,
                    );
                    if (dialogContext.mounted) Navigator.pop(dialogContext);
                    if (mounted) _showSnackBar('Announcement updated on server.', Colors.green);
                  } catch (error) {
                    setDialogState(() {
                      busy = false;
                      errorText = error.toString();
                    });
                  }
                },
                style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
                child: Text(busy ? 'Loading...' : 'Save',
                    style: const TextStyle(color: Colors.black)),
              ),
            ],
          );
        },
      ),
    );
    message.dispose();
    link.dispose();
  }

  Future<void> _showMatchStatusAutomation() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before configuring match status automation.', Colors.orange);
      return;
    }
    bool busy = true;
    bool enabled = false;
    Map<String, dynamic> lastSync = {};
    bool providerEnabled = false;
    String? errorText;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          Future<void> load() async {
            try {
              final result = await StreamSourceService.fetchMatchStatusAutomation(
                adminToken: _streamAdminToken,
              );
              if (!dialogContext.mounted) return;
              setDialogState(() {
                enabled = result['enabled'] == true;
                lastSync = result['last_sync'] is Map
                    ? Map<String, dynamic>.from(result['last_sync'] as Map)
                    : <String, dynamic>{};
                providerEnabled = result['provider_enabled'] == true;
                busy = false;
                errorText = null;
              });
            } catch (error) {
              if (!dialogContext.mounted) return;
              setDialogState(() { busy = false; errorText = error.toString(); });
            }
          }
          if (busy && lastSync.isEmpty && errorText == null) load();
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Automatic Match Status',
                style: TextStyle(color: Colors.lightBlueAccent)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  if (errorText != null)
                    Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                  const Align(
                    alignment: Alignment.centerLeft,
                    child: Text(
                      'Uses the existing encrypted Trusted Live Score Provider. No separate provider endpoint or token is created.',
                      style: TextStyle(color: Colors.white70, fontSize: 12),
                    ),
                  ),
                  const SizedBox(height: 12),
                  _buildServerRow('Shared Live Score Provider',
                      providerEnabled ? 'Enabled' : 'Not enabled / configured',
                      providerEnabled ? Colors.greenAccent : Colors.orangeAccent),
                  _buildServerRow('Last attempt',
                      (lastSync['last_attempt_at'] ?? 'Not yet run').toString(),
                      Colors.white70),
                  _buildServerRow('Matches checked / changed',
                      '${lastSync['checked'] ?? 0} / ${lastSync['changed'] ?? 0}',
                      Colors.white70),
                  _buildServerRow('Rejected',
                      (lastSync['rejected'] ?? 0).toString(),
                      (lastSync['rejected'] ?? 0) == 0
                          ? Colors.greenAccent : Colors.orangeAccent),
                  if (lastSync['error'] != null)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: Text('Latest issue: ${lastSync['error']}',
                          style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
                    ),
                  const SizedBox(height: 8),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Enable automatic match status',
                        style: TextStyle(color: Colors.white)),
                    subtitle: const Text(
                      'Only exact-match trusted provider signals can change Upcoming → Live or Live → Finished.',
                      style: TextStyle(color: Colors.white54, fontSize: 11)),
                    value: enabled,
                    activeColor: Colors.lightBlueAccent,
                    onChanged: busy ? null : (value) =>
                        setDialogState(() => enabled = value),
                  ),
                  const Align(
                    alignment: Alignment.centerLeft,
                    child: Text(
                      'Finished status requires a provider-supplied timezone-aware finished_at. This switch does not approve or publish stream sources.',
                      style: TextStyle(color: Colors.white54, fontSize: 11),
                    ),
                  ),
                ]),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : () {
                  setDialogState(() { busy = true; errorText = null; });
                  load();
                },
                child: const Text('Refresh'),
              ),
              TextButton(
                onPressed: busy ? null : () => Navigator.pop(dialogContext),
                child: const Text('Cancel'),
              ),
              ElevatedButton(
                onPressed: busy ? null : () async {
                  setDialogState(() { busy = true; errorText = null; });
                  try {
                    final result = await StreamSourceService.updateMatchStatusAutomation(
                      adminToken: _streamAdminToken,
                      enabled: enabled,
                    );
                    if (!dialogContext.mounted) return;
                    Navigator.pop(dialogContext);
                    if (mounted) {
                      _showSnackBar(
                        result['enabled'] == true
                            ? 'Automatic Match Status enabled.'
                            : 'Automatic Match Status disabled.',
                        Colors.green,
                      );
                    }
                  } catch (error) {
                    if (!dialogContext.mounted) return;
                    setDialogState(() { busy = false; errorText = error.toString(); });
                  }
                },
                style: ElevatedButton.styleFrom(backgroundColor: Colors.lightBlueAccent),
                child: Text(busy ? 'Working...' : 'Save',
                    style: const TextStyle(color: Colors.black)),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _showLiveScoreProviderEditor() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before configuring the score provider.', Colors.orange);
      return;
    }
    final endpoint = TextEditingController();
    final token = TextEditingController();
    bool enabled = false;
    bool busy = true;
    bool loadStarted = false;
    bool tokenConfigured = false;
    bool encryptionReady = false;
    bool testingConnection = false;
    Map<String, dynamic> syncStatus = {};
    Map<String, dynamic> qualityStatus = {};
    String? testMessage;
    bool? testSucceeded;
    String? errorText;

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          Future<void> load() async {
            try {
              final config = await StreamSourceService.fetchLiveScoreProviderConfig(
                adminToken: _streamAdminToken,
              );
              endpoint.text = (config['endpoint_url'] ?? '').toString();
              setDialogState(() {
                enabled = config['enabled'] == true;
                tokenConfigured = config['token_configured'] == true;
                encryptionReady = config['encryption_ready'] == true;
                syncStatus = config['sync_status'] is Map
                    ? Map<String, dynamic>.from(config['sync_status'] as Map)
                    : <String, dynamic>{};
                qualityStatus = config['quality_status'] is Map
                    ? Map<String, dynamic>.from(config['quality_status'] as Map)
                    : <String, dynamic>{};
                busy = false;
              });
            } catch (error) {
              setDialogState(() { busy = false; errorText = error.toString(); });
            }
          }
          if (!loadStarted) {
            loadStarted = true;
            load();
          }
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Live Score Provider',
              style: TextStyle(color: Colors.amber)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  if (errorText != null)
                    Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                  TextField(
                    controller: endpoint,
                    enabled: !busy,
                    style: const TextStyle(color: Colors.white),
                    keyboardType: TextInputType.url,
                    decoration: const InputDecoration(
                      labelText: 'Provider HTTPS API endpoint',
                      hintText: 'https://api.provider.example/live-score',
                      labelStyle: TextStyle(color: Colors.white70),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: token,
                    enabled: !busy,
                    obscureText: true,
                    autocorrect: false,
                    enableSuggestions: false,
                    style: const TextStyle(color: Colors.white),
                    decoration: InputDecoration(
                      labelText: tokenConfigured
                          ? 'Access token (blank keeps saved token)'
                          : 'Provider access token',
                      labelStyle: const TextStyle(color: Colors.white70),
                    ),
                  ),
                  const SizedBox(height: 8),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Text(
                      'Saved token: ${tokenConfigured ? 'configured (hidden)' : 'not configured'}',
                      style: const TextStyle(color: Colors.white60, fontSize: 12),
                    ),
                  ),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Text(
                      'Server encryption: ${encryptionReady ? 'ready' : 'not configured'}',
                      style: TextStyle(
                        color: encryptionReady ? Colors.greenAccent : Colors.orangeAccent,
                        fontSize: 12,
                      ),
                    ),
                  ),
                  const SizedBox(height: 14),
                  const Divider(color: Colors.white24),
                  const Align(
                    alignment: Alignment.centerLeft,
                    child: Text('Provider Connection Health',
                      style: TextStyle(color: Colors.lightGreenAccent,
                        fontWeight: FontWeight.bold)),
                  ),
                  const SizedBox(height: 8),
                  _buildServerRow(
                    'Health',
                    (syncStatus['health'] ?? 'not_checked').toString().toUpperCase(),
                    syncStatus['health'] == 'healthy' ? Colors.greenAccent :
                      syncStatus['health'] == 'degraded' ? Colors.orangeAccent :
                      Colors.white60,
                  ),
                  _buildServerRow(
                    'Last attempt',
                    (syncStatus['last_attempt_at'] ?? 'Never').toString(),
                    Colors.white70,
                  ),
                  _buildServerRow(
                    'Last successful sync',
                    (syncStatus['last_success_at'] ?? 'Never').toString(),
                    Colors.lightGreenAccent,
                  ),
                  _buildServerRow(
                    'Matches checked / accepted',
                    '${syncStatus['matches_checked'] ?? 0} / ${syncStatus['accepted'] ?? 0}',
                    Colors.white70,
                  ),
                  _buildServerRow(
                    'Updated / rejected',
                    '${syncStatus['updated'] ?? 0} / ${syncStatus['rejected'] ?? 0}',
                    (syncStatus['rejected'] ?? 0) == 0
                        ? Colors.white70 : Colors.orangeAccent,
                  ),
                  const SizedBox(height: 6),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Text('Recent failures',
                      style: TextStyle(color: Colors.orangeAccent,
                        fontWeight: FontWeight.w600, fontSize: 12)),
                  ),
                  if (syncStatus['recent_failures'] is List &&
                      (syncStatus['recent_failures'] as List).isNotEmpty)
                    ...((syncStatus['recent_failures'] as List).reversed.take(5).map((item) {
                      final failure = item is Map ? item : <String, dynamic>{};
                      return Align(
                        alignment: Alignment.centerLeft,
                        child: Padding(
                          padding: const EdgeInsets.only(top: 4),
                          child: Text(
                            '${failure['at'] ?? ''} — ${failure['reason'] ?? 'provider_error'}',
                            style: const TextStyle(color: Colors.orangeAccent, fontSize: 11),
                          ),
                        ),
                      );
                    }))
                  else
                    const Align(
                      alignment: Alignment.centerLeft,
                      child: Text('No recorded failures.',
                        style: TextStyle(color: Colors.white54, fontSize: 11)),
                    ),
                  const Divider(color: Colors.white24),
                  const Align(
                    alignment: Alignment.centerLeft,
                    child: Text('Scorecard Accuracy Monitor',
                      style: TextStyle(color: Colors.lightBlueAccent,
                        fontWeight: FontWeight.bold)),
                  ),
                  _buildServerRow(
                    'Total mismatch alerts',
                    (qualityStatus['mismatch_count'] ?? 0).toString(),
                    (qualityStatus['mismatch_count'] ?? 0) == 0
                        ? Colors.greenAccent : Colors.orangeAccent,
                  ),
                  _buildServerRow(
                    'Last checked',
                    (qualityStatus['last_checked_at'] ?? 'No mismatch recorded').toString(),
                    Colors.white70,
                  ),
                  if (qualityStatus['recent_mismatches'] is List &&
                      (qualityStatus['recent_mismatches'] as List).isNotEmpty)
                    ...((qualityStatus['recent_mismatches'] as List).reversed.take(5).map((item) {
                      final mismatch = item is Map ? item : <String, dynamic>{};
                      final flags = mismatch['flags'] is List
                          ? (mismatch['flags'] as List).join(', ')
                          : 'scorecard_mismatch';
                      return Align(
                        alignment: Alignment.centerLeft,
                        child: Padding(
                          padding: const EdgeInsets.only(top: 5),
                          child: Text(
                            '${mismatch['match_title'] ?? mismatch['match_id'] ?? 'Match'} — $flags',
                            style: const TextStyle(color: Colors.orangeAccent, fontSize: 11),
                          ),
                        ),
                      );
                    }))
                  else
                    const Align(
                      alignment: Alignment.centerLeft,
                      child: Text('No scorecard mismatches recorded.',
                        style: TextStyle(color: Colors.white54, fontSize: 11)),
                    ),
                  const SizedBox(height: 8),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton.icon(
                      onPressed: busy || testingConnection ? null : () {
                        setDialogState(() => busy = true);
                        load();
                      },
                      icon: const Icon(Icons.refresh, size: 16),
                      label: const Text('Refresh status'),
                    ),
                  ),
                  const SizedBox(height: 6),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: busy || testingConnection ? null : () async {
                        setDialogState(() {
                          testingConnection = true;
                          testMessage = null;
                          testSucceeded = null;
                        });
                        try {
                          final result = await StreamSourceService.testLiveScoreProviderConnection(
                            adminToken: _streamAdminToken,
                            endpointUrl: endpoint.text,
                            accessToken: token.text,
                          );
                          if (!dialogContext.mounted) return;
                          setDialogState(() {
                            testSucceeded = result['success'] == true;
                            testMessage = '${result['message'] ?? 'Connection test finished.'}'
                                '${result['latency_ms'] == null ? '' : ' (${result['latency_ms']} ms)'}'
                                '${result['tested_match'] == null ? '' : ' — ${result['tested_match']}'}';
                            testingConnection = false;
                          });
                        } catch (error) {
                          if (!dialogContext.mounted) return;
                          setDialogState(() {
                            testSucceeded = false;
                            testMessage = error.toString();
                            testingConnection = false;
                          });
                        }
                      },
                      icon: testingConnection
                          ? const SizedBox(width: 16, height: 16,
                              child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.wifi_tethering, color: Colors.cyanAccent),
                      label: Text(testingConnection ? 'Testing connection...' : 'Test Provider Connection',
                        style: const TextStyle(color: Colors.cyanAccent)),
                    ),
                  ),
                  if (testMessage != null)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: Text(
                        testMessage!,
                        style: TextStyle(
                          color: testSucceeded == true ? Colors.greenAccent : Colors.orangeAccent,
                          fontSize: 12,
                        ),
                      ),
                    ),
                  const SizedBox(height: 8),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Enable automatic score polling',
                      style: TextStyle(color: Colors.white)),
                    subtitle: const Text('Only the configured HTTPS provider is polled.',
                      style: TextStyle(color: Colors.white54, fontSize: 11)),
                    value: enabled,
                    activeColor: Colors.amber,
                    onChanged: busy ? null : (value) =>
                      setDialogState(() => enabled = value),
                  ),
                  const Text(
                    'The access token is sent to the server once and stored encrypted. It is never returned to this screen or included in the APK.',
                    style: TextStyle(color: Colors.white54, fontSize: 11),
                  ),
                ]),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : () => Navigator.pop(dialogContext),
                child: const Text('Cancel'),
              ),
              ElevatedButton(
                onPressed: busy ? null : () async {
                  setDialogState(() { busy = true; errorText = null; });
                  try {
                    final result = await StreamSourceService.updateLiveScoreProviderConfig(
                      adminToken: _streamAdminToken,
                      endpointUrl: endpoint.text,
                      enabled: enabled,
                      accessToken: token.text,
                    );
                    if (dialogContext.mounted) Navigator.pop(dialogContext);
                    if (mounted) {
                      final active = result['enabled'] == true;
                      _showSnackBar(
                        active ? 'Live Score Provider saved and enabled.' :
                          'Live Score Provider settings saved (disabled).',
                        Colors.green,
                      );
                    }
                  } catch (error) {
                    setDialogState(() { busy = false; errorText = error.toString(); });
                  }
                },
                style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
                child: Text(busy ? 'Working...' : 'Save',
                  style: const TextStyle(color: Colors.black)),
              ),
            ],
          );
        },
      ),
    );
    endpoint.dispose();
    token.dispose();
  }

  Future<void> _showAppConfigEditor() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before editing app configuration.', Colors.orange);
      return;
    }
    final appName = TextEditingController(text: 'Cricket Guru');
    final homeMessage = TextEditingController();
    final maintenanceMessage = TextEditingController();
    bool maintenanceEnabled = false;
    bool busy = true;
    bool loadStarted = false;
    String? errorText;

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          Future<void> load() async {
            try {
              final data = await StreamSourceService.fetchAppConfig();
              appName.text = data['app_name'] as String;
              homeMessage.text = data['home_message'] as String;
              maintenanceMessage.text = data['maintenance_message'] as String;
              setDialogState(() {
                maintenanceEnabled = data['maintenance_enabled'] == true;
                busy = false;
                errorText = null;
              });
            } catch (error) {
              setDialogState(() { busy = false; errorText = error.toString(); });
            }
          }
          if (busy && !loadStarted && errorText == null) {
            loadStarted = true;
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (dialogContext.mounted) load();
            });
          }
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Remote App Configuration',
              style: TextStyle(color: Colors.amber)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  _streamField(appName, 'App name (max 40)'),
                  _streamField(homeMessage, 'Home Screen message (max 160)', maxLines: 2),
                  const Divider(color: Colors.white24),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Show maintenance notice',
                      style: TextStyle(color: Colors.white)),
                    subtitle: const Text('Displays a notice only; it does not block the app.',
                      style: TextStyle(color: Colors.white54, fontSize: 11)),
                    value: maintenanceEnabled,
                    activeColor: Colors.amber,
                    onChanged: busy ? null : (value) =>
                      setDialogState(() => maintenanceEnabled = value),
                  ),
                  _streamField(maintenanceMessage,
                    'Maintenance notice (required when enabled)', maxLines: 2),
                  if (errorText != null)
                    Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                ]),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : () {
                  setDialogState(() { busy = true; errorText = null; });
                  load();
                },
                child: const Text('Reload'),
              ),
              TextButton(
                onPressed: busy ? null : () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
              ElevatedButton(
                onPressed: busy ? null : () async {
                  setDialogState(() { busy = true; errorText = null; });
                  try {
                    await StreamSourceService.updateAppConfig(
                      adminToken: _streamAdminToken,
                      appName: appName.text,
                      homeMessage: homeMessage.text,
                      maintenanceEnabled: maintenanceEnabled,
                      maintenanceMessage: maintenanceMessage.text,
                    );
                    if (dialogContext.mounted) Navigator.pop(dialogContext);
                    if (mounted) _showSnackBar('Remote app configuration saved.', Colors.green);
                  } catch (error) {
                    setDialogState(() { busy = false; errorText = error.toString(); });
                  }
                },
                style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
                child: Text(busy ? 'Working...' : 'Save',
                  style: const TextStyle(color: Colors.black)),
              ),
            ],
          );
        },
      ),
    );
    appName.dispose();
    homeMessage.dispose();
    maintenanceMessage.dispose();
  }

  Future<void> _showPushNotificationComposer() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before sending notifications.', Colors.orange);
      return;
    }
    final title = TextEditingController();
    final body = TextEditingController();
    bool busy = false;
    String? resultText;
    String statusText = 'Checking Firebase delivery configuration...';
    bool? firebaseConfigured;
    int inboxCount = 0;
    Future<void> loadStatus(StateSetter setDialogState) async {
      setDialogState(() => statusText = 'Checking server notification status...');
      try {
        final status = await StreamSourceService.fetchNotificationStatus(
          adminToken: _streamAdminToken,
        );
        firebaseConfigured = status['configured'] == true;
        inboxCount = status['inbox_count'] is int ? status['inbox_count'] as int : 0;
        setDialogState(() => statusText = firebaseConfigured == true
            ? 'Firebase Admin credentials: Configured\\nPush topic: ${status['topic']}\\nSaved inbox messages: $inboxCount'
            : 'Firebase Admin credentials: Not configured\\nDelivery: In-app inbox only\\nSaved inbox messages: $inboxCount');
      } catch (error) {
        setDialogState(() => statusText = 'Could not check delivery status: $error');
      }
    }
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          if (statusText == 'Checking Firebase delivery configuration...') {
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (dialogContext.mounted) loadStatus(setDialogState);
            });
          }
          return AlertDialog(
          backgroundColor: const Color(0xFF1c222d),
          title: const Text('Send Push Notification',
              style: TextStyle(color: Colors.amber)),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                _streamField(title, 'Notification title (max 120)'),
                const SizedBox(height: 10),
                _streamField(body, 'Message (max 500)', maxLines: 4),
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: const Color(0xFF10151e),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: Colors.white12),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text('Delivery Status', style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 5),
                      Text(statusText, style: const TextStyle(color: Colors.white70, fontSize: 11)),
                      Align(
                        alignment: Alignment.centerRight,
                        child: TextButton(
                          onPressed: busy ? null : () => loadStatus(setDialogState),
                          child: const Text('Refresh status'),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 10),
                const Text(
                  'The message is saved to the in-app Notification Center. '
                  'Firebase push is sent only when server credentials and app topic '
                  'subscription are configured.',
                  style: TextStyle(color: Colors.white54, fontSize: 11),
                ),
                if (resultText != null) ...[
                  const SizedBox(height: 10),
                  Text(resultText!, style: const TextStyle(color: Colors.white70, fontSize: 11)),
                ],
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => Navigator.pop(dialogContext),
              child: const Text('Close'),
            ),
            ElevatedButton(
              onPressed: busy ? null : () async {
                if (title.text.trim().isEmpty || body.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Enter both title and message.');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Saving notification...'; });
                try {
                  final result = await StreamSourceService.sendPushNotification(
                    adminToken: _streamAdminToken,
                    title: title.text,
                    body: body.text,
                  );
                  final delivery = result['push_delivery']?.toString() ?? 'unknown';
                  final detail = delivery == 'sent_to_fcm'
                      ? 'Saved to inbox; Firebase accepted the push. ID: ${result['message_id'] ?? '—'}'
                      : delivery == 'inbox_only'
                          ? 'Saved to the in-app inbox. Firebase push is not configured.'
                          : 'Saved to inbox, but Firebase push failed: ${result['delivery_error'] ?? 'unknown error'}';
                  setDialogState(() => resultText =
                      result['ok'] == true ? detail : 'Notification was not saved.');
                } catch (error) {
                  setDialogState(() => resultText = 'Send failed: $error');
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: Text(busy ? 'Sending...' : 'Send'),
            ),
          ],
        );
        },
      ),
    );
    title.dispose();
    body.dispose();
  }

  Future<void> _showApiPerformance() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Admin token is required.', Colors.orangeAccent);
      return;
    }
    showDialog<void>(
      context: context,
      builder: (dialogContext) => FutureBuilder<Map<String, dynamic>>(
        future: StreamSourceService.fetchApiPerformance(
          adminToken: _streamAdminToken,
        ),
        builder: (context, snapshot) {
          final data = snapshot.data;
          final routes = data?['routes'] is List
              ? (data!['routes'] as List).whereType<Map>().toList()
              : <Map>[];
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('API Performance Monitor',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: 460,
              child: snapshot.connectionState == ConnectionState.waiting
                  ? const Center(child: CircularProgressIndicator())
                  : snapshot.hasError
                      ? Text('Monitor failed: ${snapshot.error}',
                          style: const TextStyle(color: Colors.redAccent))
                      : Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              'Tracked routes: ${data?['tracked_routes'] ?? 0} · In flight: ${data?['in_flight'] ?? 0}',
                              style: const TextStyle(color: Colors.white70),
                            ),
                            const SizedBox(height: 8),
                            Flexible(
                              child: ListView(
                                shrinkWrap: true,
                                children: routes.map((item) => ListTile(
                                  dense: true,
                                  title: Text(
                                    '${item['route'] ?? 'Unknown route'}',
                                    style: const TextStyle(color: Colors.white, fontSize: 12),
                                  ),
                                  subtitle: Text(
                                    'Requests: ${item['requests'] ?? 0} · Errors: ${item['server_errors'] ?? 0} · Active: ${item['in_flight'] ?? 0}',
                                    style: const TextStyle(color: Colors.white60, fontSize: 11),
                                  ),
                                  trailing: Text(
                                    '${item['average_duration_ms'] ?? 0} ms avg\n${item['max_duration_ms'] ?? 0} ms max',
                                    textAlign: TextAlign.right,
                                    style: const TextStyle(color: Colors.lightBlueAccent, fontSize: 11),
                                  ),
                                )).toList(),
                              ),
                            ),
                            const SizedBox(height: 8),
                            const Text(
                              'Process-local metrics reset when the server restarts. They are diagnostics, not distributed load-test results.',
                              style: TextStyle(color: Colors.white54, fontSize: 11),
                            ),
                          ],
                        ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _showProductionReadiness() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Admin token is required.', Colors.orangeAccent);
      return;
    }
    showDialog<void>(
      context: context,
      builder: (dialogContext) => FutureBuilder<Map<String, dynamic>>(
        future: StreamSourceService.fetchProductionReadiness(
          adminToken: _streamAdminToken,
        ),
        builder: (context, snapshot) {
          final data = snapshot.data;
          final checks = data?['checks'] is List
              ? (data!['checks'] as List).whereType<Map>().toList()
              : <Map>[];
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Production Readiness Audit',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: 420,
              child: snapshot.connectionState == ConnectionState.waiting
                  ? const Center(child: CircularProgressIndicator())
                  : snapshot.hasError
                      ? Text('Audit failed: ${snapshot.error}',
                          style: const TextStyle(color: Colors.redAccent))
                      : Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              '${data?['overall'] ?? 'unknown'} — ${data?['ready_checks'] ?? 0}/${data?['total_checks'] ?? 0} checks ready',
                              style: TextStyle(
                                color: data?['overall'] == 'ready'
                                    ? Colors.greenAccent : Colors.orangeAccent,
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                            const SizedBox(height: 12),
                            Flexible(
                              child: ListView(
                                shrinkWrap: true,
                                children: checks.map((item) => ListTile(
                                  dense: true,
                                  leading: Icon(
                                    item['status'] == 'ready'
                                        ? Icons.check_circle : Icons.warning_amber,
                                    color: item['status'] == 'ready'
                                        ? Colors.greenAccent : Colors.orangeAccent,
                                  ),
                                  title: Text('${item['name']}',
                                      style: const TextStyle(color: Colors.white)),
                                  subtitle: Text('${item['detail']}',
                                      style: const TextStyle(color: Colors.white70)),
                                )).toList(),
                              ),
                            ),
                          ],
                        ),
            ),
            actions: [
              TextButton(onPressed: () => Navigator.pop(dialogContext),
                  child: const Text('Close')),
            ],
          );
        },
      ),
    );
  }

  Future<void> _showDatabaseBackupManager() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Admin token is required.', Colors.orangeAccent);
      return;
    }
    List<Map<String, dynamic>> backups = [];
    List<Map<String, dynamic>> offsiteBackups = [];
    List<Map<String, dynamic>> backupAlerts = [];
    String? backupAlertsError;
    Map<String, dynamic> readiness = {};
    Map<String, dynamic> backupHealth = {};
    String? backupHealthError;
    String? readinessError;
    final Map<String, Map<String, dynamic>> drillResults = {};
    final Map<String, Map<String, dynamic>> localVerifyResults = {};
    final Map<String, List<Map<String, dynamic>>> backupAlertHistory = {};
    bool loading = true;
    bool busy = false;
    String? error;
    String? offsiteError;
    Future<void> initialLoad() async {
      try {
        backups = await StreamSourceService.fetchDatabaseBackups(
          adminToken: _streamAdminToken,
        );
      } catch (e) {
        error = e.toString();
      }
      try {
        offsiteBackups = await StreamSourceService.fetchOffsiteDatabaseBackups(
          adminToken: _streamAdminToken,
        );
      } catch (e) {
        offsiteError = e.toString();
      }
      try {
        readiness = await StreamSourceService.fetchProductionReadiness(
          adminToken: _streamAdminToken,
        );
      } catch (e) {
        readinessError = e.toString();
      }
      try {
        backupHealth = await StreamSourceService.fetchDatabaseBackupHealth(
          adminToken: _streamAdminToken,
        );
      } catch (e) {
        backupHealthError = e.toString();
      }
      try {
        backupAlerts = await StreamSourceService.fetchDatabaseBackupAlerts(
          adminToken: _streamAdminToken, status: 'all', limit: 30,
        );
      } catch (e) {
        backupAlertsError = e.toString();
      }
    }
    await initialLoad();
    loading = false;
    if (!mounted) return;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (context, setDialogState) {
          Future<void> load() async {
            setDialogState(() {
              loading = true;
              error = null;
              offsiteError = null;
            });
            try {
              final result = await StreamSourceService.fetchDatabaseBackups(
                adminToken: _streamAdminToken,
              );
              setDialogState(() => backups = result);
            } catch (e) {
              setDialogState(() => error = e.toString());
            }
            try {
              final result = await StreamSourceService.fetchOffsiteDatabaseBackups(
                adminToken: _streamAdminToken,
              );
              setDialogState(() => offsiteBackups = result);
            } catch (e) {
              setDialogState(() => offsiteError = e.toString());
            }
            try {
              final result = await StreamSourceService.fetchProductionReadiness(
                adminToken: _streamAdminToken,
              );
              setDialogState(() { readiness = result; readinessError = null; });
            } catch (e) {
              setDialogState(() => readinessError = e.toString());
            }
            try {
              final result = await StreamSourceService.fetchDatabaseBackupHealth(
                adminToken: _streamAdminToken,
              );
              setDialogState(() {
                backupHealth = result;
                backupHealthError = null;
              });
            } catch (e) {
              setDialogState(() => backupHealthError = e.toString());
            }
            try {
              final result = await StreamSourceService.fetchDatabaseBackupAlerts(
                adminToken: _streamAdminToken, status: 'all', limit: 30,
              );
              setDialogState(() {
                backupAlerts = result;
                backupAlertsError = null;
              });
            } catch (e) {
              setDialogState(() => backupAlertsError = e.toString());
            }
            setDialogState(() => loading = false);
          }
          Future<void> create() async {
            setDialogState(() => busy = true);
            try {
              final result = await StreamSourceService.createDatabaseBackup(
                adminToken: _streamAdminToken,
              );
              await load();
              if (mounted) _showSnackBar(
                'Backup verified: ${result['backup_id']}', Colors.greenAccent);
            } catch (e) {
              setDialogState(() => error = e.toString());
            } finally {
              setDialogState(() => busy = false);
            }
          }
          Future<void> updateBackupAlert(String id, String action) async {
            setDialogState(() => busy = true);
            try {
              await StreamSourceService.updateDatabaseBackupAlert(
                adminToken: _streamAdminToken, alertId: id, action: action,
              );
              await load();
              if (mounted) _showSnackBar(
                action == 'acknowledge' ? 'Backup alert acknowledged.' : 'Backup alert resolved.',
                Colors.greenAccent,
              );
            } catch (e) {
              setDialogState(() => backupAlertsError = e.toString());
            } finally {
              setDialogState(() => busy = false);
            }
          }
          Future<void> loadBackupAlertHistory(String id) async {
            try {
              final history = await StreamSourceService.fetchDatabaseBackupAlertHistory(
                adminToken: _streamAdminToken, alertId: id,
              );
              setDialogState(() => backupAlertHistory[id] = history);
            } catch (e) {
              setDialogState(() => backupAlertsError = e.toString());
            }
          }
          Future<void> verifyLocal(String id) async {
            setDialogState(() => busy = true);
            try {
              final result = await StreamSourceService.verifyLocalDatabaseBackup(
                adminToken: _streamAdminToken, backupId: id,
              );
              setDialogState(() => localVerifyResults[id] = result);
              if (mounted) _showSnackBar(
                result['status'] == 'verified'
                    ? 'Local backup verified: $id'
                    : 'Local backup verification failed: $id',
                result['status'] == 'verified' ? Colors.greenAccent : Colors.redAccent);
            } catch (e) {
              setDialogState(() => localVerifyResults[id] = {
                'status': 'failed', 'detail': e.toString(),
              });
            } finally {
              setDialogState(() => busy = false);
            }
          }
          Future<void> verifyOffsite(String id) async {
            setDialogState(() => busy = true);
            try {
              final result = await StreamSourceService.verifyOffsiteDatabaseBackup(
                adminToken: _streamAdminToken,
                backupId: id,
              );
              setDialogState(() => drillResults[id] = result);
              if (mounted) _showSnackBar(
                'Recovery Drill passed: $id', Colors.greenAccent);
            } catch (e) {
              setDialogState(() {
                drillResults[id] = {'status': 'failed', 'detail': e.toString()};
              });
            } finally {
              setDialogState(() => busy = false);
            }
          }
          Future<void> restore(String id) async {
            setDialogState(() => busy = true);
            Map<String, dynamic> preflight;
            try {
              preflight = await StreamSourceService.preflightDatabaseRestore(
                adminToken: _streamAdminToken, backupId: id,
              );
            } catch (e) {
              setDialogState(() { error = 'Restore preflight failed: $e'; busy = false; });
              return;
            }
            final checks = preflight['checks'] is List
                ? (preflight['checks'] as List).whereType<Map>().toList()
                : <Map>[];
            final report = checks.map((item) =>
              '${item['passed'] == true ? '✓' : '✗'} ${item['name']}: ${item['detail']}'
            ).join('\n');
            if (preflight['passed'] != true) {
              await showDialog<void>(
                context: context,
                builder: (ctx) => AlertDialog(
                  title: const Text('Restore preflight blocked'),
                  content: SingleChildScrollView(child: Text(report)),
                  actions: [TextButton(onPressed: () => Navigator.pop(ctx),
                    child: const Text('Close'))],
                ),
              );
              setDialogState(() => busy = false);
              return;
            }
            setDialogState(() => busy = false);
            final approved = await showDialog<bool>(
              context: context,
              builder: (confirmContext) => AlertDialog(
                title: const Text('Restore database?'),
                content: SingleChildScrollView(
                  child: Text('Preflight passed.\n\n$report\n\nRestore $id? A safety backup of the current database will be created first. This operation replaces live database contents.'),
                ),
                actions: [
                  TextButton(onPressed: () => Navigator.pop(confirmContext, false),
                    child: const Text('Cancel')),
                  ElevatedButton(onPressed: () => Navigator.pop(confirmContext, true),
                    child: const Text('Restore')),
                ],
              ),
            );
            if (approved != true) return;
            setDialogState(() => busy = true);
            try {
              final result = await StreamSourceService.restoreDatabaseBackup(
                adminToken: _streamAdminToken, backupId: id,
              );
              await load();
              if (mounted) _showSnackBar(
                'Restored. Safety copy: ${result['pre_restore_backup_id']}',
                Colors.greenAccent);
            } catch (e) {
              setDialogState(() => error = e.toString());
            } finally {
              setDialogState(() => busy = false);
            }
          }
          final localLatest = backups.isNotEmpty ? backups.first : null;
          final cloudLatest = offsiteBackups.isNotEmpty ? offsiteBackups.first : null;
          final checks = readiness['checks'] is List
              ? (readiness['checks'] as List).whereType<Map>().toList()
              : <Map>[];
          Map? check(String name) {
            for (final item in checks) {
              if (item['name'] == name) return item;
            }
            return null;
          }
          final cloudReady = check('encrypted_offsite_backup')?['status'] == 'ready';
          final versioningReady = check('offsite_bucket_versioning')?['status'] == 'ready';
          final retentionReady = check('offsite_bucket_retention')?['status'] == 'ready';
          final latestDrill = cloudLatest == null ? null : drillResults[cloudLatest['backup_id']];
          final latestDrillPassed = latestDrill?['status'] == 'verified';
          Widget healthLine(String label, String value, {Color color = Colors.white70}) =>
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Row(children: [
                Expanded(child: Text(label,
                  style: const TextStyle(color: Colors.white60, fontSize: 11))),
                Flexible(child: Text(value, textAlign: TextAlign.right,
                  style: TextStyle(color: color, fontSize: 11,
                    fontWeight: FontWeight.w600))),
              ]),
            );
          Widget sectionTitle(String title, int count) => Padding(
            padding: const EdgeInsets.only(top: 12, bottom: 6),
            child: Row(children: [
              Expanded(child: Text(title,
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold))),
              Text('$count', style: const TextStyle(color: Colors.white54)),
            ]),
          );
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Database Backup & Recovery',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: 440,
              height: MediaQuery.of(context).size.height * 0.68,
              child: Column(
                mainAxisSize: MainAxisSize.max,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text(
                    'Local snapshots can be restored with a safety copy. Cloud Recovery Drill verifies an encrypted backup without changing the live database.',
                    style: TextStyle(color: Colors.white70, fontSize: 12)),
                  const SizedBox(height: 8),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: const Color(0xFF252E3B),
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: Colors.white12),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        const Text('BACKUP HEALTH OVERVIEW',
                          style: TextStyle(color: Colors.white,
                            fontWeight: FontWeight.bold, fontSize: 12)),
                        const SizedBox(height: 6),
                        healthLine('Local backups', '${backups.length} available',
                          color: backups.isNotEmpty ? Colors.greenAccent : Colors.orangeAccent),
                        healthLine('Latest local backup',
                          localLatest == null ? 'Not available'
                            : (localLatest['modified_at'] ?? 'Timestamp unavailable').toString()),
                        healthLine('Cloud backups', offsiteError != null
                          ? 'Unavailable' : '${offsiteBackups.length} available',
                          color: cloudReady ? Colors.greenAccent : Colors.orangeAccent),
                        healthLine('Latest cloud backup',
                          cloudLatest == null ? 'Not available'
                            : (cloudLatest['modified_at'] ?? 'Timestamp unavailable').toString()),
                        healthLine('Daily schedule',
                          backupHealth['schedule'] == 'daily_utc' ? 'Every day (UTC)' : 'Unknown'),
                        healthLine('Next backup due (UTC)',
                          (backupHealth['next_backup_due_at'] ?? 'Unavailable').toString(),
                          color: backupHealth['backup_completed_today'] == true
                            ? Colors.greenAccent : Colors.orangeAccent),
                        healthLine('Automatic backup today',
                          backupHealth['backup_completed_today'] == true ? 'Completed' : 'Due / waiting for worker',
                          color: backupHealth['backup_completed_today'] == true
                            ? Colors.greenAccent : Colors.orangeAccent),
                        healthLine('Last successful automatic backup',
                          (backupHealth['last_successful_backup'] is Map
                            ? (backupHealth['last_successful_backup'] as Map)['created_at'] ??
                              (backupHealth['last_successful_backup'] as Map)['details'] ??
                              'Recorded'
                            : 'No success event recorded').toString()),
                        healthLine('Last backup failure',
                          (backupHealth['last_backup_failure'] is Map
                            ? (backupHealth['last_backup_failure'] as Map)['event'] ?? 'Failure recorded'
                            : 'No recent failure recorded').toString(),
                          color: backupHealth['last_backup_failure'] is Map
                            ? Colors.orangeAccent : Colors.greenAccent),
                        healthLine('Cloud integrity drill',
                          latestDrillPassed ? 'Latest cloud backup verified'
                            : 'Not verified in this session',
                          color: latestDrillPassed ? Colors.greenAccent : Colors.orangeAccent),
                        healthLine('Bucket versioning',
                          versioningReady ? 'Enabled' : 'Needs attention',
                          color: versioningReady ? Colors.greenAccent : Colors.orangeAccent),
                        healthLine('Retention policy',
                          retentionReady ? 'Ready' : 'Needs attention',
                          color: retentionReady ? Colors.greenAccent : Colors.orangeAccent),
                        if (backupHealthError != null)
                          Text('Backup schedule/history unavailable: $backupHealthError',
                            style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
                        if (backupHealth['recent_backup_events'] is List &&
                            (backupHealth['recent_backup_events'] as List).isNotEmpty) ...[
                          const Divider(color: Colors.white12, height: 16),
                          const Text('RECENT BACKUP EVENTS',
                            style: TextStyle(color: Colors.white,
                              fontWeight: FontWeight.bold, fontSize: 10)),
                          ...((backupHealth['recent_backup_events'] as List)
                            .whereType<Map>().take(5).map((event) => Padding(
                              padding: const EdgeInsets.only(top: 4),
                              child: Text(
                                '${event['created_at'] ?? ''} · ${event['event'] ?? ''} · ${event['level'] ?? ''}',
                                style: TextStyle(
                                  color: event['level'] == 'ERROR' ||
                                      event['level'] == 'WARNING'
                                    ? Colors.orangeAccent : Colors.white60,
                                  fontSize: 10,
                                ),
                              ),
                            ))),
                        ],
                        if (backupAlertsError != null)
                          Text('Backup alerts unavailable: $backupAlertsError',
                            style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
                        if (backupAlerts.isNotEmpty) ...[
                          const Divider(color: Colors.white12, height: 16),
                          const Text('BACKUP FAILURE ALERTS',
                            style: TextStyle(color: Colors.white,
                              fontWeight: FontWeight.bold, fontSize: 10)),
                          ...backupAlerts.take(8).map((alert) {
                            final alertId = (alert['alert_id'] ?? '').toString();
                            final status = (alert['status'] ?? 'open').toString();
                            return Padding(
                              padding: const EdgeInsets.only(top: 6),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  Text(
                                    '${alert['stage'] ?? 'backup'} · ${alert['error_type'] ?? 'Error'} · $status',
                                    style: TextStyle(
                                      color: status == 'resolved' ? Colors.greenAccent
                                        : status == 'open' ? Colors.orangeAccent : Colors.amberAccent,
                                      fontSize: 10, fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                  Text(
                                    '${alert['created_at'] ?? ''} · ${alert['backup_id'] ?? ''}',
                                    style: const TextStyle(color: Colors.white54, fontSize: 9),
                                  ),
                                  TextButton(
                                    onPressed: () => loadBackupAlertHistory(alertId),
                                    child: const Text('View audit history', style: TextStyle(fontSize: 10)),
                                  ),
                                  if (backupAlertHistory.containsKey(alertId))
                                    ...backupAlertHistory[alertId]!.map((entry) => Padding(
                                      padding: const EdgeInsets.only(left: 8, bottom: 2),
                                      child: Text(
                                        '${entry['created_at'] ?? ''} · ${entry['action'] ?? ''} · ${entry['actor'] ?? ''}',
                                        style: const TextStyle(color: Colors.white60, fontSize: 9),
                                      ),
                                    )),
                                  if (status != 'resolved')
                                    Wrap(
                                      alignment: WrapAlignment.end,
                                      spacing: 4,
                                      children: [
                                        if (status == 'open')
                                          TextButton(
                                            onPressed: busy ? null : () => updateBackupAlert(alertId, 'acknowledge'),
                                            child: const Text('Acknowledge', style: TextStyle(fontSize: 10)),
                                          ),
                                        TextButton(
                                          onPressed: busy ? null : () => updateBackupAlert(alertId, 'resolve'),
                                          child: const Text('Resolve', style: TextStyle(fontSize: 10)),
                                        ),
                                      ],
                                    ),
                                ],
                              ),
                            );
                          }),
                        ],
                        if (readinessError != null)
                          Text('Readiness check unavailable: $readinessError',
                            style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
                      ],
                    ),
                  ),
                  const SizedBox(height: 8),
                  if (loading) const LinearProgressIndicator(),
                  if (error != null) Text('Local backup: $error',
                    style: const TextStyle(color: Colors.redAccent, fontSize: 11)),
                  sectionTitle('LOCAL DATABASE BACKUPS', backups.length),
                  if (!loading && backups.isEmpty && error == null)
                    const Text('No local backups found.',
                      style: TextStyle(color: Colors.white54, fontSize: 12)),
                  if (backups.isNotEmpty)
                    Flexible(
                      child: ListView.builder(
                        shrinkWrap: true,
                        itemCount: backups.length,
                        itemBuilder: (context, index) {
                          final item = backups[index];
                          final id = (item['backup_id'] ?? '').toString();
                          final size = item['size_bytes'] ?? 0;
                          return ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text(id, style: const TextStyle(color: Colors.white, fontSize: 10)),
                            subtitle: Text(
                              '$size bytes'
                              '${localVerifyResults[id] == null ? '' : ' • ${localVerifyResults[id]!['status'] ?? 'failed'}'}',
                              style: TextStyle(
                                color: localVerifyResults[id]?['status'] == 'verified'
                                    ? Colors.greenAccent : Colors.white54,
                                fontSize: 10)),

                            trailing: Wrap(
                              spacing: 2,
                              children: [
                                TextButton(
                                  onPressed: busy || id.isEmpty ? null : () => verifyLocal(id),
                                  child: const Text('Verify'),
                                ),
                                TextButton(
                                  onPressed: busy || id.isEmpty ? null : () => restore(id),
                                  child: const Text('Restore'),
                                ),
                              ],
                            ),
                          );
                        },
                      ),
                    ),
                  sectionTitle('ENCRYPTED CLOUD BACKUPS', offsiteBackups.length),
                  if (offsiteError != null) Text(offsiteError!,
                    style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
                  if (!loading && offsiteBackups.isEmpty && offsiteError == null)
                    const Text('No cloud backups found or off-site storage is not configured.',
                      style: TextStyle(color: Colors.white54, fontSize: 12)),
                  if (offsiteBackups.isNotEmpty)
                    Flexible(
                      child: ListView.builder(
                        shrinkWrap: true,
                        itemCount: offsiteBackups.length,
                        itemBuilder: (context, index) {
                          final item = offsiteBackups[index];
                          final id = (item['backup_id'] ?? '').toString();
                          final size = item['encrypted_size_bytes'] ?? 0;
                          final result = drillResults[id];
                          final passed = result?['status'] == 'verified';
                          final failed = result?['status'] == 'failed';
                          return ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text(id, style: const TextStyle(color: Colors.white, fontSize: 10)),
                            subtitle: Text(
                              result == null ? '$size encrypted bytes'
                                : passed
                                  ? 'VERIFIED • SQLite integrity OK • Live DB unchanged'
                                  : failed ? 'Verification failed: ${result['detail']}' : '$size encrypted bytes',
                              style: TextStyle(
                                color: passed ? Colors.greenAccent
                                  : failed ? Colors.redAccent : Colors.white54,
                                fontSize: 10),
                            ),
                            trailing: TextButton(
                              onPressed: busy || id.isEmpty ? null : () => verifyOffsite(id),
                              child: const Text('Test'),
                            ),
                          );
                        },
                      ),
                    ),
                ],
              ),
            ),
            actions: [
              TextButton(onPressed: busy || loading ? null : load,
                child: const Text('Refresh')),
              ElevatedButton(
                onPressed: busy || loading ? null : create,
                child: Text(busy ? 'Working…' : 'Create Backup'),
              ),
              TextButton(onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close')),
            ],
          );
        },
      ),
    );
  }

  String _formatEventTime(Object? value) {
    if (value == null) return '—';
    final parsed = DateTime.tryParse(value.toString());
    if (parsed == null) return value.toString();
    return parsed.toLocal().toString();
  }

  Widget _buildWorkerActivity() {
    final status = _botStatus;
    final events = status?['recent_events'] is List
        ? status!['recent_events'] as List
        : const <dynamic>[];
    final cycleAt = status?['last_cycle_at'];
    final cycleCount = status?['cycle_count'] ?? 0;
    final interval = status?['worker_interval_seconds'] ?? 0;
    final duration = status?['last_cycle_duration_ms'];
    final age = status?['seconds_since_last_cycle'];
    final running = status?['worker_running'] == true;
    final workerHealth = status?['worker_health'] is Map
        ? status!['worker_health'] as Map
        : const <dynamic, dynamic>{};
    final phaseErrors = workerHealth['phase_errors'] is Map
        ? workerHealth['phase_errors'] as Map
        : const <dynamic, dynamic>{};
    final currentPhase = workerHealth['current_phase'] ?? status?['worker_phase'];
    final lastPhase = workerHealth['last_phase'] ?? status?['last_worker_phase'];
    final phaseDurations = workerHealth['phase_durations_ms'] is Map
        ? workerHealth['phase_durations_ms'] as Map
        : const <dynamic, dynamic>{};
    final cyclePhaseDuration = workerHealth['last_cycle_phase_duration_ms'];
    final cycleUnaccounted = workerHealth['last_cycle_unaccounted_ms'];
    final cycleTimingAnomaly = workerHealth['last_cycle_timing_anomaly'] == true;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF10151e),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('Background Worker Activity',
              style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
          const SizedBox(height: 8),
          _buildServerRow('Worker Process', status == null ? '—' : (running ? 'Running' : 'Stopped'),
              running ? Colors.greenAccent : Colors.redAccent),
          _buildServerRow('Worker Health',
              (status?['worker_health'] is Map ? status!['worker_health']['health'] : 'unknown').toString(),
              status?['worker_health'] is Map && status!['worker_health']['health'] == 'healthy'
                  ? Colors.greenAccent : Colors.orangeAccent),
          _buildServerRow('Heartbeat Age',
              status?['worker_health'] is Map
                  ? '${status!['worker_health']['heartbeat_age_seconds'] ?? '—'}s'
                  : '—', Colors.white70),
          _buildServerRow('Automatic Worker Restarts',
              status?['worker_health'] is Map
                  ? (status!['worker_health']['restart_count'] ?? 0).toString()
                  : '0', Colors.white70),
          _buildServerRow('Current Worker Phase',
              currentPhase?.toString() ?? 'Idle', Colors.cyanAccent),
          _buildServerRow('Last Completed Phase',
              lastPhase?.toString() ?? '—', Colors.white70),
          if (phaseDurations.isNotEmpty) ...[
            const SizedBox(height: 6),
            const Text('Recent Phase Durations',
                style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
            ...phaseDurations.entries.take(8).map((entry) =>
                _buildServerRow(entry.key.toString(),
                    '${entry.value}ms', Colors.white70)),
          ],
          _buildServerRow('Completed Cycles', cycleCount.toString(), Colors.white70),
          const SizedBox(height: 8),
          const Text('Worker Phase Errors',
              style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
          if (phaseErrors.isEmpty)
            const Text('No unresolved phase errors.',
                style: TextStyle(color: Colors.greenAccent, fontSize: 11))
          else
            ...phaseErrors.entries.take(8).map((entry) => Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: _buildServerRow(
                    entry.key.toString(),
                    entry.value.toString() == 'SlowPhaseWarning'
                        ? 'Slow phase warning'
                        : entry.value.toString(),
                    entry.value.toString() == 'SlowPhaseWarning'
                        ? Colors.orangeAccent
                        : Colors.redAccent,
                  ),
                )),
          _buildServerRow('Cycle Interval', '${interval}s', Colors.white70),
          _buildServerRow('Current / Last Cycle Started',
              _formatEventTime(status?['cycle_started_at']), Colors.white70),
          _buildServerRow('Last Cycle Duration', duration == null ? '—' : '${duration}ms', Colors.white70),
          _buildServerRow('Cycle Phase Time',
              cyclePhaseDuration == null ? '—' : '${cyclePhaseDuration}ms', Colors.white70),
          _buildServerRow('Unaccounted Cycle Time',
              cycleUnaccounted == null ? '—' : '${cycleUnaccounted}ms',
              cycleTimingAnomaly ? Colors.orangeAccent : Colors.white70),
          if (cycleTimingAnomaly)
            const Text('Worker cycle timing anomaly detected. Check recent server events.',
                style: TextStyle(color: Colors.orangeAccent, fontSize: 11)),
          _buildServerRow('Last Cycle Age', age == null ? '—' : '${age}s ago', Colors.white70),
          _buildServerRow('Pending Match Verification',
              (status?['finished_waiting_for_verification'] ?? '—').toString(), Colors.orangeAccent),
          if (cycleAt != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text('Last completed: ${_formatEventTime(cycleAt)}',
                  style: const TextStyle(color: Colors.white38, fontSize: 10)),
            ),
          if (status?['last_error'] != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text('Last worker error: ${status!['last_error']}',
                  style: const TextStyle(color: Colors.redAccent, fontSize: 11)),
            ),
          const SizedBox(height: 12),
          const Text('Latest Server Events',
              style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
          const SizedBox(height: 6),
          if (events.isEmpty)
            const Text('No server events recorded yet.',
                style: TextStyle(color: Colors.white54, fontSize: 11)),
          ...events.take(8).map((event) {
            if (event is! Map) return const SizedBox.shrink();
            final level = (event['level'] ?? 'INFO').toString();
            final color = level == 'ERROR' ? Colors.redAccent :
                level == 'WARNING' ? Colors.orangeAccent : Colors.white70;
            return Padding(
              padding: const EdgeInsets.only(bottom: 7),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${event['event'] ?? 'event'} • $level',
                      style: TextStyle(color: color, fontSize: 11, fontWeight: FontWeight.w600)),
                  Text('${event['details'] ?? ''} • ${_formatEventTime(event['created_at'])}',
                      style: const TextStyle(color: Colors.white38, fontSize: 10)),
                ],
              ),
            );
          }),
        ],
      ),
    );
  }



  Future<void> _confirmLogout() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Owner Logout', style: TextStyle(color: Colors.white)),
        content: const Text('এই Admin Session থেকে Logout করবেন?',
            style: TextStyle(color: Colors.white70)),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, false),
            child: const Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () => Navigator.pop(dialogContext, true),
            style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
            child: const Text('Logout', style: TextStyle(color: Colors.black)),
          ),
        ],
      ),
    );
    if (confirmed == true && mounted) Navigator.pop(context);
  }

  Future<void> _showAddMatchDialog() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Owner login is required.', Colors.orange);
      return;
    }
    final title = TextEditingController();
    String sport = 'Cricket';
    String status = 'upcoming';
    DateTime scheduledLocal = DateTime.now().add(const Duration(hours: 1));
    bool busy = false;
    bool brandingBusy = false;
    Map<String, dynamic>? brandingPreview;
    String? brandingPreviewTitle;
    String? brandingPreviewSport;
    int brandingRequestVersion = 0;
    final matchId = 'match-' + DateTime.now().millisecondsSinceEpoch.toString();
    String? errorText;
    final team1LogoUrl = TextEditingController();
    final team2LogoUrl = TextEditingController();
    final tournamentLogoUrl = TextEditingController();

    Future<void> saveManualLogo(String asset, String imageUrl, String imageData,
        StateSetter updateDialog, BuildContext dialogContext) async {
      try {
        await StreamSourceService.saveManualMatchBranding(
          adminToken: _streamAdminToken,
          matchId: matchId,
          asset: asset,
          imageUrl: imageUrl,
          imageData: imageData,
        );
        if (!dialogContext.mounted) return;
        updateDialog(() => errorText = null);
        _showSnackBar('ম্যানুয়াল লোগো সংরক্ষণ হয়েছে।', Colors.green);
      } catch (error) {
        if (!dialogContext.mounted) return;
        updateDialog(() => errorText = 'লোগো সংরক্ষণ হয়নি: $error');
      }
    }

    Widget manualLogoRow(String asset, String label, TextEditingController urlController,
        StateSetter updateDialog, BuildContext dialogContext) {
      return Padding(
        padding: const EdgeInsets.only(top: 9),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('$label — ম্যানুয়াল ছবি', style: const TextStyle(color: Colors.white70, fontSize: 12)),
          const SizedBox(height: 4),
          TextField(
            controller: urlController,
            style: const TextStyle(color: Colors.white, fontSize: 12),
            decoration: const InputDecoration(
              hintText: 'ছবির HTTPS লিংক (ঐচ্ছিক)',
              hintStyle: TextStyle(color: Colors.white38, fontSize: 11),
              isDense: true,
            ),
          ),
          const SizedBox(height: 5),
          Row(children: [
            Expanded(child: OutlinedButton.icon(
              onPressed: busy ? null : () async {
                final picked = await ImagePicker().pickImage(
                  source: ImageSource.gallery, imageQuality: 72, maxWidth: 640, maxHeight: 640,
                );
                if (picked == null || !dialogContext.mounted) return;
                final bytes = await picked.readAsBytes();
                if (bytes.length > 512 * 1024) {
                  updateDialog(() => errorText = 'ছবিটি 512 KB-এর বেশি। ছোট ছবি নির্বাচন করুন।');
                  return;
                }
                final ext = picked.name.toLowerCase();
                final mime = ext.endsWith('.png') ? 'png' : ext.endsWith('.webp') ? 'webp' : 'jpeg';
                await saveManualLogo(asset, '','data:image/$mime;base64,${base64Encode(bytes)}',
                    updateDialog, dialogContext);
              },
              icon: const Icon(Icons.photo_library, size: 16),
              label: const Text('গ্যালারি থেকে', style: TextStyle(fontSize: 11)),
            )),
            const SizedBox(width: 6),
            Expanded(child: OutlinedButton(
              onPressed: busy ? null : () {
                final url = urlController.text.trim();
                if (url.isEmpty) {
                  updateDialog(() => errorText = 'আগে ছবির HTTPS লিংক দিন।');
                  return;
                }
                saveManualLogo(asset, url, '', updateDialog, dialogContext);
              },
              child: const Text('URL সংরক্ষণ', style: TextStyle(fontSize: 11)),
            )),
          ]),
        ]),
      );
    }

    String formatSchedule() {
      final date = '${scheduledLocal.day.toString().padLeft(2, '0')}/'
          '${scheduledLocal.month.toString().padLeft(2, '0')}/${scheduledLocal.year}';
      final time = '${scheduledLocal.hour.toString().padLeft(2, '0')}:'
          '${scheduledLocal.minute.toString().padLeft(2, '0')}';
      return '$date • $time (device local time)';
    }

    void scheduleBrandingLookup(StateSetter updateDialog, BuildContext dialogContext) {
      final requestVersion = ++brandingRequestVersion;
      final enteredTitle = title.text.trim();
      final selectedSport = sport;
      if (enteredTitle.isEmpty) {
        updateDialog(() {
          brandingBusy = false;
          brandingPreview = null;
        });
        return;
      }
      updateDialog(() {
        brandingBusy = true;
        errorText = null;
      });
      Future.delayed(const Duration(milliseconds: 900), () async {
        if (!dialogContext.mounted || requestVersion != brandingRequestVersion) return;
        try {
          final result = await StreamSourceService.resolveMatchBranding(
            adminToken: _streamAdminToken,
            matchId: matchId,
            title: enteredTitle,
            sport: selectedSport,
          );
          if (!dialogContext.mounted || requestVersion != brandingRequestVersion) return;
          updateDialog(() {
            brandingPreview = result;
            brandingPreviewTitle = enteredTitle;
            brandingPreviewSport = selectedSport;
            brandingBusy = false;
          });
        } catch (_) {
          if (!dialogContext.mounted || requestVersion != brandingRequestVersion) return;
          updateDialog(() {
            brandingPreview = null;
            brandingBusy = false;
          });
        }
      });
    }

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) => AlertDialog(
          backgroundColor: const Color(0xFF1c222d),
          title: const Text('Add Match', style: TextStyle(color: Colors.white)),
          content: SizedBox(
            width: double.maxFinite,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _streamField(
                    title,
                    'Match title (e.g. Bangladesh vs India)',
                    onChanged: (_) => scheduleBrandingLookup(setDialogState, dialogContext),
                  ),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Row(
                      children: [
                        Icon(
                          brandingBusy ? Icons.sync : Icons.auto_awesome,
                          color: Colors.amber,
                          size: 15,
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            brandingBusy
                                ? 'AI দল ও টুর্নামেন্টের পতাকা/লোগো খুঁজছে...'
                                : brandingPreview != null
                                    ? 'লোগো স্বয়ংক্রিয়ভাবে যুক্ত হয়েছে'
                                    : 'নাম লিখলেই AI নিজে লোগো খুঁজবে',
                            style: const TextStyle(color: Colors.white54, fontSize: 11),
                          ),
                        ),
                      ],
                    ),
                  ),
                  if (brandingPreview != null) ...[
                    const SizedBox(height: 5),
                    Builder(builder: (_) {
                      final teams = brandingPreview!['teams'] is List
                          ? brandingPreview!['teams'] as List : const [];
                      final tournament = brandingPreview!['tournament'] is Map
                          ? Map<String, dynamic>.from(brandingPreview!['tournament'] as Map)
                          : <String, dynamic>{};
                      final names = teams.whereType<Map>()
                          .map((item) => (item['name'] ?? '').toString())
                          .where((name) => name.isNotEmpty).join(' • ');
                      final competition = (tournament['name'] ?? '').toString();
                      final text = [names, competition].where((v) => v.isNotEmpty).join('  |  ');
                      return Align(
                        alignment: Alignment.centerLeft,
                        child: Text(text,
                          style: const TextStyle(color: Colors.greenAccent, fontSize: 10),
                          maxLines: 2, overflow: TextOverflow.ellipsis),
                      );
                    }),
                  ],
                  const SizedBox(height: 8),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFF10151e),
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: Colors.white12),
                    ),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      const Text('ম্যানুয়ালি লোগো/পতাকা যোগ করুন',
                        style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold, fontSize: 12)),
                      const Text('স্বয়ংক্রিয় ছবির বদলে নিজের ছবি বা HTTPS লিংক দিতে পারবেন।',
                        style: TextStyle(color: Colors.white54, fontSize: 10)),
                      manualLogoRow('team1', 'প্রথম দল', team1LogoUrl, setDialogState, dialogContext),
                      manualLogoRow('team2', 'দ্বিতীয় দল', team2LogoUrl, setDialogState, dialogContext),
                      manualLogoRow('tournament', 'টুর্নামেন্ট', tournamentLogoUrl, setDialogState, dialogContext),
                    ]),
                  ),
                  const SizedBox(height: 8),
                  DropdownButtonFormField<String>(
                    value: sport,
                    dropdownColor: const Color(0xFF1c222d),
                    decoration: const InputDecoration(
                      labelText: 'Sport',
                      labelStyle: TextStyle(color: Colors.white70),
                    ),
                    items: const [
                      DropdownMenuItem(value: 'Cricket', child: Text('Cricket')),
                      DropdownMenuItem(value: 'Football', child: Text('Football')),
                    ],
                    onChanged: busy ? null : (value) {
                      if (value != null) {
                        setDialogState(() => sport = value);
                        scheduleBrandingLookup(setDialogState, dialogContext);
                      }
                    },
                  ),
                  const SizedBox(height: 8),
                  DropdownButtonFormField<String>(
                    value: status,
                    dropdownColor: const Color(0xFF1c222d),
                    decoration: const InputDecoration(
                      labelText: 'Match status',
                      labelStyle: TextStyle(color: Colors.white70),
                    ),
                    items: const [
                      DropdownMenuItem(value: 'upcoming', child: Text('Upcoming')),
                      DropdownMenuItem(value: 'live', child: Text('Live')),
                      DropdownMenuItem(value: 'finished', child: Text('Finished')),
                    ],
                    onChanged: busy ? null : (value) {
                      if (value != null) setDialogState(() => status = value);
                    },
                  ),
                  const SizedBox(height: 12),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Text('Match date and time',
                        style: TextStyle(color: Colors.white70, fontSize: 13)),
                  ),
                  const SizedBox(height: 6),
                  OutlinedButton.icon(
                    onPressed: busy ? null : () async {
                      final pickedDate = await showDatePicker(
                        context: dialogContext,
                        initialDate: scheduledLocal,
                        firstDate: DateTime(2020),
                        lastDate: DateTime(2100),
                      );
                      if (pickedDate == null || !dialogContext.mounted) return;
                      final pickedTime = await showTimePicker(
                        context: dialogContext,
                        initialTime: TimeOfDay.fromDateTime(scheduledLocal),
                      );
                      if (pickedTime == null) return;
                      setDialogState(() {
                        scheduledLocal = DateTime(
                          pickedDate.year, pickedDate.month, pickedDate.day,
                          pickedTime.hour, pickedTime.minute,
                        );
                      });
                    },
                    icon: const Icon(Icons.calendar_month, color: Colors.amber),
                    label: Text(formatSchedule(),
                        style: const TextStyle(color: Colors.white)),
                  ),
                  const SizedBox(height: 6),
                  const Text(
                    'Match ID এবং সঠিক সময় স্বয়ংক্রিয়ভাবে তৈরি হবে। সময় আপনার ফোনের স্থানীয় সময় অনুযায়ী নেওয়া হবে।',
                    style: TextStyle(color: Colors.white54, fontSize: 11),
                  ),
                  if (errorText != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text(errorText!,
                          style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                    ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => Navigator.pop(dialogContext),
              child: const Text('Cancel'),
            ),
            ElevatedButton(
              onPressed: busy ? null : () async {
                final matchTitle = title.text.trim();
                if (matchTitle.isEmpty) {
                  setDialogState(() => errorText = 'Match title দিতে হবে।');
                  return;
                }
                final kickoffUtc = scheduledLocal.toUtc().toIso8601String();
                setDialogState(() { busy = true; errorText = null; });
                try {
                  await StreamSourceService.upsertMatch(
                    adminToken: _streamAdminToken,
                    id: matchId,
                    title: matchTitle,
                    sport: sport,
                    status: status,
                    scheduledAt: kickoffUtc,
                  );
                  _lastCreatedMatchId = matchId;
                  if (dialogContext.mounted) Navigator.pop(dialogContext);
                  if (mounted) _showSnackBar('Match saved. Stream যোগ করতে Match ID স্বয়ংক্রিয়ভাবে বসানো হবে: ' + matchId, Colors.green);
                  await _refreshServerHealth();
                } catch (error) {
                  setDialogState(() {
                    busy = false;
                    errorText = 'Match save failed: $error';
                  });
                }
              },
              style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
              child: Text(busy ? 'Saving...' : 'Save Match',
                  style: const TextStyle(color: Colors.black)),
            ),
          ],
        ),
      ),
    );
    title.dispose();
    team1LogoUrl.dispose();
    team2LogoUrl.dispose();
    tournamentLogoUrl.dispose();
  }

  Future<void> _manageMatchStreams() async {
    List<Map<String, dynamic>> availableMatches = [];
    String? matchLoadError;
    try {
      availableMatches = await StreamSourceService.fetchMatches(limit: 100);
    } catch (error) {
      matchLoadError = error.toString();
    }
    final matchId = TextEditingController(text: _lastCreatedMatchId);
    String? selectedMatchId = availableMatches.any(
      (item) => (item['id'] ?? '').toString() == _lastCreatedMatchId,
    ) ? _lastCreatedMatchId : null;
    final label = TextEditingController(text: 'Live Stream');
    final url = TextEditingController();
    final quality240 = TextEditingController();
    final quality360 = TextEditingController();
    final quality480 = TextEditingController();
    final quality720 = TextEditingController();
    final quality1080 = TextEditingController();
    final priority = TextEditingController(text: '100');
    final disableSourceId = TextEditingController();
    final priorityProposalId = TextEditingController();
    bool approved = true;
    String sourceType = 'live';
    String resultText = '';
    bool busy = false;
    bool showAdvancedTools = false;
    List<Map<String, dynamic>> managedSources = [];

    List<Map<String, String>> parseMatchPlaylist(String playlist, Uri? baseUri) {
      if (!playlist.trimLeft().startsWith('#EXTM3U')) {
        throw const FormatException('এটি সঠিক M3U Playlist নয়।');
      }
      final parsed = <Map<String, String>>[];
      String pendingLabel = '';
      for (final line in playlist.split(RegExp(r'\r?\n'))) {
        final value = line.trim();
        if (value.isEmpty) continue;
        if (value.startsWith('#EXTINF')) {
          final comma = value.lastIndexOf(',');
          pendingLabel = comma >= 0 && comma < value.length - 1
              ? value.substring(comma + 1).trim() : '';
          continue;
        }
        if (value.startsWith('#')) continue;
        final feedUri = baseUri == null ? Uri.tryParse(value) : baseUri.resolve(value);
        if (feedUri == null || !{'http', 'https'}.contains(feedUri.scheme.toLowerCase()) ||
            feedUri.host.isEmpty) continue;
        parsed.add({'url': feedUri.toString(), 'label': pendingLabel});
        pendingLabel = '';
      }
      if (parsed.isEmpty) {
        throw const FormatException('Playlist-এ কোনো ব্যবহারযোগ্য HTTP/HTTPS Feed পাওয়া যায়নি।');
      }
      return parsed;
    }

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) => AlertDialog(
          backgroundColor: const Color(0xFF1c222d),
          title: const Text('সহজ Live Stream Manager', style: TextStyle(color: Colors.white)),
          content: SizedBox(
            width: double.maxFinite,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (availableMatches.isNotEmpty)
                    DropdownButtonFormField<String>(
                      value: selectedMatchId,
                      isExpanded: true,
                      dropdownColor: const Color(0xFF1c222d),
                      decoration: const InputDecoration(
                        labelText: 'যে ম্যাচে লাইভ চালাবেন সেটি বেছে নিন',
                        labelStyle: TextStyle(color: Colors.white70),
                        enabledBorder: UnderlineInputBorder(
                          borderSide: BorderSide(color: Colors.white24),
                        ),
                      ),
                      style: const TextStyle(color: Colors.white, fontSize: 13),
                      items: availableMatches.map((item) {
                        final id = (item['id'] ?? '').toString();
                        final title = (item['title'] ?? id).toString();
                        final status = (item['status'] ?? '').toString();
                        return DropdownMenuItem<String>(
                          value: id,
                          child: Text(
                            '$title • ${status == 'live' ? 'চলছে' : status == 'upcoming' ? 'আসন্ন' : 'শেষ'}',
                            overflow: TextOverflow.ellipsis,
                          ),
                        );
                      }).toList(),
                      onChanged: busy ? null : (value) {
                        setDialogState(() {
                          selectedMatchId = value;
                          matchId.text = value ?? '';
                          managedSources = [];
                          resultText = 'ম্যাচ নির্বাচন হয়েছে। “লিংকগুলো দেখুন” চাপুন।';
                        });
                      },
                    )
                  else ...[
                    _streamField(matchId, 'ম্যাচ ID'),
                    if (matchLoadError != null)
                      Align(
                        alignment: Alignment.centerLeft,
                        child: Text('ম্যাচের তালিকা পাওয়া যায়নি: $matchLoadError',
                            style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
                      ),
                  ],
                  const Divider(color: Colors.white24),
                  _streamField(label, 'Stream-এর নাম (ঐচ্ছিক)'),
                  _streamField(url, 'প্রোভাইডারের Feed URL দিন (প্রতি লাইনে একটি)', maxLines: 5),
                  const Align(
                    alignment: Alignment.centerLeft,
                    child: Text(
                      'শুধু সরাসরি লাইভ লিংক দিন। M3U playlist হলে Channel Directory → Import M3U ব্যবহার করুন। Quality link না দিলেও চলবে।',
                      style: TextStyle(color: Colors.white54, fontSize: 11),
                    ),
                  ),
                  Theme(
                    data: Theme.of(dialogContext).copyWith(dividerColor: Colors.transparent),
                    child: ExpansionTile(
                      tilePadding: EdgeInsets.zero,
                      title: const Text('অতিরিক্ত সেটিংস (ঐচ্ছিক)',
                          style: TextStyle(color: Colors.white70, fontSize: 13)),
                      children: [
                        _streamField(quality240, '240p লিংক'),
                        _streamField(quality360, '360p লিংক'),
                        _streamField(quality480, '480p লিংক'),
                        _streamField(quality720, '720p লিংক'),
                        _streamField(quality1080, '1080p লিংক'),
                        _streamField(priority, 'চালানোর অগ্রাধিকার (ডিফল্ট 100)', keyboard: TextInputType.number),
                      ],
                    ),
                  ),
                  CheckboxListTile(
                    value: approved,
                    onChanged: (value) => setDialogState(() => approved = value ?? false),
                    title: const Text('স্বাস্থ্য পরীক্ষা পাস করলে দর্শকদের দেখান', style: TextStyle(color: Colors.white70, fontSize: 13)), 
                    activeColor: Colors.green,
                    contentPadding: EdgeInsets.zero,
                  ),
                  if (resultText.isNotEmpty)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: Text(resultText, style: const TextStyle(color: Colors.amber, fontSize: 12)),
                    ),
                  ...managedSources.map((source) {
                    final sourceIdValue = (source['source_id'] ?? '').toString();
                    final enabled = source['enabled'] == true;
                    final sourceName = (source['label'] ?? 'লাইভ লিংক').toString();
                    final health = (source['health'] ?? 'যাচাই হয়নি').toString();
                    return Card(
                      color: const Color(0xFF10151e),
                      child: ListTile(
                        dense: true,
                        title: Text(sourceName, style: const TextStyle(color: Colors.white, fontSize: 13)),
                        subtitle: Text('$health • ${enabled ? 'চালু' : 'বন্ধ'}',
                            style: const TextStyle(color: Colors.white60, fontSize: 11)),
                        trailing: Switch(
                          value: enabled,
                          activeColor: Colors.greenAccent,
                          onChanged: busy || sourceIdValue.isEmpty ? null : (value) async {
                            setDialogState(() => busy = true);
                            try {
                              await StreamSourceService.controlSource(
                                matchId: matchId.text.trim(),
                                sourceId: sourceIdValue,
                                adminToken: _streamAdminToken,
                                enabled: value,
                              );
                              setDialogState(() {
                                source['enabled'] = value;
                                resultText = value ? 'লাইভ লিংক চালু হয়েছে।' : 'লাইভ লিংক বন্ধ হয়েছে।';
                              });
                            } catch (error) {
                              setDialogState(() => resultText = 'পরিবর্তন করা যায়নি: $error');
                            } finally {
                              setDialogState(() => busy = false);
                            }
                          },
                        ),
                      ),
                    );
                  }),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => setDialogState(
                  () => showAdvancedTools = !showAdvancedTools),
              child: Text(showAdvancedTools ? 'Hide advanced tools' : 'Advanced tools'),
            ),
            if (showAdvancedTools) ...[
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Building a priority proposal from qualified sources...'; });
                try {
                  final report = await StreamSourceService.createPriorityProposal(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                  );
                  final proposalId = (report['proposal_id'] ?? '').toString();
                  priorityProposalId.text = proposalId;
                  final items = report['items'] as List? ?? const [];
                  final lines = items.map((item) {
                    if (item is! Map) return '';
                    final history = item['historical_domain_used'] == true
                        ? ' • 90d host ${item['historical_domain_score']}/100 (${item['historical_domain_match_count']} matches)'
                        : ' • 90d host history: insufficient';
                    return '${item['label']} • score ${item['reliability_score']}/100$history • ${item['previous_priority']} → ${item['proposed_priority']}';
                  }).join('\n');
                  setDialogState(() => resultText =
                      'Pending Admin Approval • Proposal: $proposalId\n'
                      'Expires: ${report['expires_at']}\n'
                      'No priorities have changed. Review the order, then explicitly approve.\n\n$lines');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Generate Priority Proposal'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Loading latest priority proposal...'; });
                try {
                  final report = await StreamSourceService.fetchPriorityProposals(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                  );
                  final proposals = report['proposals'] as List? ?? const [];
                  final pending = proposals.where((item) =>
                      item is Map && item['status'] == 'pending').toList();
                  if (pending.isEmpty) {
                    setDialogState(() => resultText = 'No pending priority proposal exists.');
                  } else {
                    final proposal = pending.first as Map;
                    priorityProposalId.text = (proposal['proposal_id'] ?? '').toString();
                    final items = proposal['items'] as List? ?? const [];
                    final lines = items.map((item) {
                      if (item is! Map) return '';
                      final history = item['historical_domain_used'] == true
                          ? ' • host history ${item['historical_domain_score']}/100'
                          : ' • host history insufficient';
                      return '${item['label']}$history • ${item['previous_priority']} → ${item['proposed_priority']}';
                    }).join('\n');
                    setDialogState(() => resultText =
                        'Pending proposal: ${priorityProposalId.text}\nExpires: ${proposal['expires_at']}\n$lines');
                  }
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Load Pending Proposal'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty ||
                    priorityProposalId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID এবং Proposal ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Rechecking proposal snapshot and applying approved priorities...'; });
                try {
                  final report = await StreamSourceService.decidePriorityProposal(
                    matchId: matchId.text.trim(),
                    proposalId: priorityProposalId.text.trim(),
                    adminToken: _streamAdminToken,
                    approve: true,
                    note: 'Approved in Main Admin Panel',
                  );
                  if (report['status'] == 'expired') {
                    setDialogState(() => resultText =
                        'Proposal expired. Generate a fresh proposal; no priorities were changed.');
                  } else {
                    setDialogState(() => resultText =
                        'Approved. Priorities updated for ${report['updated_sources']} sources. Load Sources to confirm the new order.');
                    _showSnackBar('Priority proposal approved and applied.', Colors.green);
                  }
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Approve & Apply Proposal'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty ||
                    priorityProposalId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID এবং Proposal ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Rejecting proposal...'; });
                try {
                  await StreamSourceService.decidePriorityProposal(
                    matchId: matchId.text.trim(),
                    proposalId: priorityProposalId.text.trim(),
                    adminToken: _streamAdminToken,
                    approve: false,
                    note: 'Rejected in Main Admin Panel',
                  );
                  setDialogState(() => resultText = 'Proposal rejected. No source priority was changed.');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Reject Proposal'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Analyzing failover candidates for this exact match...'; });
                try {
                  final report = await StreamSourceService.fetchMatchStreamRecommendations(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                  );
                  final items = report['recommendations'] as List? ?? const [];
                  final lines = items.take(20).map((item) {
                    if (item is! Map) return '';
                    final eligible = item['viewer_eligible'] == true ? 'VIEWER-ELIGIBLE' : 'NOT CURRENTLY ELIGIBLE';
                    final recoveryScore = item['recovery_prediction_score'] == null
                        ? 'insufficient evidence'
                        : '${item['recovery_prediction_score']}/100';
                    return '${item['label'] ?? item['source_id']} • ${item['health']} • reliability ${item['reliability_score']}/100 • priority ${item['priority']} • $eligible'
                        '\n  Recovery prediction: $recoveryScore (${item['recovery_prediction_confidence']})'
                        '\n  Decision: ${item['recovery_prediction_decision']}'
                        '\n  ${item['failover_advice']}';
                  }).join('\n\n');
                  setDialogState(() => resultText = items.isEmpty
                      ? 'No enabled sources registered for this match.'
                      : 'Match: ${report['match_id']} • Eligible: ${report['viewer_eligible_count']}/${report['candidate_count']}\nAdvisory order only; stored priority is unchanged.\n\n$lines');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Analyze Failover Order'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() {
                  busy = true;
                  resultText = 'Running isolated dry-run failure scenarios...';
                });
                try {
                  const scenarios = [
                    'network_timeout',
                    'http_5xx',
                    'buffering_timeout',
                    'decoder_error',
                  ];
                  final reports = <Map<String, dynamic>>[];
                  for (final scenario in scenarios) {
                    final report = await StreamSourceService.simulateMatchStreamFailure(
                      matchId: matchId.text.trim(),
                      adminToken: _streamAdminToken,
                      scenario: scenario,
                    );
                    reports.add(report);
                  }
                  final lines = reports.map((report) {
                    final selected = report['selected_backup_label'] ??
                        report['selected_backup_source_id'] ?? 'No eligible backup';
                    return '${report['scenario']} → ${report['decision']}'
                        '\n  Failed source: ${report['simulated_failed_source_id'] ?? 'none'}'
                        '\n  Backup: $selected'
                        '\n  Eligible backups: ${report['eligible_backup_count']}';
                  }).join('\n\n');
                  setDialogState(() => resultText =
                      'DRY RUN ONLY • No stream was opened or modified.\n'
                      'Match: ${matchId.text.trim()}\n\n$lines\n\n'
                      'All simulations are exact-match scoped; source health, priority, approval and playback feedback were not changed.');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Run Failure Simulation (4 Scenarios)'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Building exact-match recovery report...'; });
                try {
                  final report = await StreamSourceService.fetchMatchRecoveryQualityReport(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                    hours: 12,
                  );
                  final summary = report['summary'] as Map;
                  final sources = report['sources'] as List;
                  final hourly = report['hourly'] as List? ?? const [];
                  final lines = sources.take(20).map((item) {
                    if (item is! Map) return '';
                    final score = item['quality_score'] == null
                        ? 'quality score unavailable'
                        : 'quality ${item['quality_score']}/100';
                    return '${item['label'] ?? item['source_id']} • ${item['health']} • $score • ${item['confidence']} confidence'
                        '\n  Failure rate ${item['failure_rate_percent'] ?? '—'}%'
                        ' • Viewer eligible: ${item['viewer_eligible'] == true ? 'Yes' : 'No'}'
                        '\n  Buffer ${item['runtime_buffering'] ?? 0}'
                        ' • Switch ${item['runtime_switch_started'] ?? 0}'
                        ' • Success ${item['runtime_switch_success'] ?? 0}'
                        ' • Failed ${item['runtime_switch_failed'] ?? 0}'
                        '\n  Feedback: started ${item['feedback_started'] ?? 0}'
                        ' / stalled ${item['feedback_stalled'] ?? 0}'
                        ' / failed ${item['feedback_failed'] ?? 0}'
                        ' / recovered ${item['feedback_recovered'] ?? 0}'
                        '\n  Avg switch setup ${item['average_switch_setup_ms'] ?? '—'} ms'
                        ' • Avg recovery ${item['average_recovery_duration_ms'] ?? '—'} ms';
                  }).where((line) => line.isNotEmpty).join('\n\n');
                  final hourlyLines = hourly.reversed.take(12).map((item) {
                    if (item is! Map) return '';
                    return '${item['hour']} • Buffer ${item['buffering'] ?? 0}'
                        ' • Switch ${item['switch_started'] ?? 0}'
                        ' • Success ${item['switch_success'] ?? 0}'
                        ' • Failed ${item['switch_failed'] ?? 0}'
                        ' • Quality fallback ${item['quality_fallbacks'] ?? 0}';
                  }).where((line) => line.isNotEmpty).join('\n');
                  setDialogState(() => resultText =
                      'MATCH RECOVERY QUALITY REPORT\n'
                      'Match: ${report['match_id']} • Window: ${report['window_hours']}h'
                      '\nSources ranked: ${summary['ranked_source_count']}/${summary['source_count']}'
                      '\n\nBUFFERING: ${summary['buffering_starts'] ?? 0}'
                      ' • Switch attempts: ${summary['source_switch_started'] ?? 0}'
                      ' • Success: ${summary['source_switch_success'] ?? 0}'
                      ' • Failed: ${summary['source_switch_failed'] ?? 0}'
                      '\nSwitch success rate: ${summary['source_switch_success_rate_percent'] == null ? 'N/A' : '${summary['source_switch_success_rate_percent']}%'}'
                      '\nQuality fallbacks: ${summary['quality_fallbacks'] ?? 0}'
                      ' • Retries: ${summary['retries_scheduled'] ?? 0}'
                      ' • Exhausted: ${summary['retry_exhausted'] ?? 0}'
                      '\nNetwork recovered: ${summary['network_recovered'] ?? 0}'
                      ' • Avg switch setup: ${summary['average_switch_setup_ms'] ?? '—'} ms'
                      '\n\nPER-SOURCE DETAILS\n$lines'
                      '\n\nHOURLY ACTIVITY\n$hourlyLines'
                      '\n\nExact-match only. Quality scores are advisory; no source priority or health state was changed.');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Generate Match Recovery Quality Report'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Comparing source quality for this exact match...'; });
                try {
                  final report = await StreamSourceService.fetchMatchQualityComparison(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                    hours: 12,
                  );
                  final items = report['sources'] as List? ?? const [];
                  final lines = items.take(20).map((item) {
                    if (item is! Map) return '';
                    final score = item['quality_score'] == null
                        ? 'not enough feedback'
                        : 'quality ${item['quality_score']}/100';
                    final eligibility = item['viewer_eligible'] == true
                        ? 'viewer-eligible'
                        : 'not viewer-eligible';
                    return '${item['label'] ?? item['source_id']} • $score • ${item['confidence']} confidence • ${item['health']} • $eligibility'
                        '\n  Started ${item['feedback_started']} • Stalled ${item['feedback_stalled']} • Failed ${item['feedback_failed']} • Recovered ${item['feedback_recovered']}'
                        '\n  Failure rate ${item['failure_rate_percent'] ?? '—'}% • Avg recovery ${item['average_recovery_duration_ms'] ?? '—'} ms • Avg failure ${item['average_failure_duration_ms'] ?? '—'} ms';
                  }).join('\n\n');
                  setDialogState(() => resultText = items.isEmpty
                      ? 'No sources registered for this exact match.'
                      : 'Match: ${report['match_id']} • Window: ${report['window_hours']}h • Ranked: ${report['ranked_source_count']}/${report['source_count']}'
                        '\nExact-match comparison only. Quality score is advisory; stored priorities were not changed. Low-confidence sources are not ranked.\n\n$lines');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Compare Match Source Quality'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Loading Player runtime timeline...'; });
                try {
                  final report = await StreamSourceService.fetchRuntimeTimeline(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                    limit: 100,
                  );
                  final events = report['events'] as List? ?? const [];
                  final lines = events.reversed.take(60).map((item) {
                    if (item is! Map) return '';
                    final duration = item['duration_ms'] == null
                        ? '' : ' • ${item['duration_ms']} ms';
                    final detail = (item['detail_code'] ?? '').toString();
                    return '${item['created_at']} • ${item['event']}'
                        ' • Source ${item['source_id']}$duration'
                        '${detail.isEmpty ? '' : ' • $detail'}';
                  }).where((line) => line.isNotEmpty).join('\\n');
                  setDialogState(() => resultText = events.isEmpty
                      ? 'No Player runtime events recorded for this match yet.'
                      : 'PLAYER RUNTIME TIMELINE • Exact match: ${report['match_id']}\\n'
                        'Newest 60 of ${events.length} returned events\\n\\n$lines\\n\\n'
                        'Best-effort diagnostics; events do not change source health or priority.');
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('View Player Runtime Timeline'),
            ),
            ],
            TextButton(
              onPressed: busy || managedSources.isEmpty ? null : () async {
                setDialogState(() { busy = true; resultText = 'সব লাইভ লিংক চালু করা হচ্ছে...'; });
                var changed = 0;
                try {
                  for (final source in managedSources) {
                    final id = (source['source_id'] ?? '').toString();
                    if (id.isEmpty || source['enabled'] == true) continue;
                    await StreamSourceService.controlSource(
                      matchId: matchId.text.trim(),
                      sourceId: id,
                      adminToken: _streamAdminToken,
                      enabled: true,
                    );
                    source['enabled'] = true;
                    changed++;
                  }
                  setDialogState(() => resultText = '$changedটি লিংক চালু করা হয়েছে। সচল লিংক Health Check পাস করলে Viewer-এ যাবে।');
                } catch (error) {
                  setDialogState(() => resultText = '$changedটি চালু হয়েছে; বাকি লিংকে সমস্যা: $error');
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('সব লাইভ লিংক চালু করুন'),
            ),
            TextButton(
              onPressed: busy || managedSources.isEmpty ? null : () async {
                setDialogState(() { busy = true; resultText = 'লাইভ সম্প্রচার বন্ধ করা হচ্ছে...'; });
                var changed = 0;
                try {
                  for (final source in managedSources) {
                    final id = (source['source_id'] ?? '').toString();
                    if (id.isEmpty || source['enabled'] != true) continue;
                    await StreamSourceService.controlSource(
                      matchId: matchId.text.trim(),
                      sourceId: id,
                      adminToken: _streamAdminToken,
                      enabled: false,
                    );
                    source['enabled'] = false;
                    changed++;
                  }
                  setDialogState(() => resultText = '$changedটি লিংক বন্ধ। এই ম্যাচের লাইভ আর Viewer-এ পাঠানো হবে না।');
                } catch (error) {
                  setDialogState(() => resultText = '$changedটি বন্ধ হয়েছে; বাকি লিংকে সমস্যা: $error');
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('এই ম্যাচের লাইভ বন্ধ করুন',
                  style: TextStyle(color: Colors.redAccent)),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Loading source list...'; });
                try {
                  final data = await StreamSourceService.adminRequest(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                  );
                  final items = (data['sources'] as List? ?? const []);
                  setDialogState(() {
                    managedSources = items.whereType<Map>()
                        .map((item) => Map<String, dynamic>.from(item)).toList();
                    resultText = managedSources.isEmpty
                        ? 'এই ম্যাচে এখনো কোনো লাইভ লিংক যোগ করা হয়নি।'
                        : '${managedSources.length}টি লিংক পাওয়া গেছে। এখান থেকেই চালু/বন্ধ করুন।';
                  });
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('লিংকগুলো দেখুন'),
            ),
            if (showAdvancedTools) ...[
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty ||
                    disableSourceId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID ও Source ID দিন।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Enabling source...'; });
                try {
                  await StreamSourceService.controlSource(
                    matchId: matchId.text.trim(),
                    sourceId: disableSourceId.text.trim(),
                    adminToken: _streamAdminToken,
                    enabled: true,
                  );
                  setDialogState(() => resultText = 'Source enabled. It must pass a server health probe before viewers receive it.');
                  _showSnackBar('Stream source enabled.', Colors.green);
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Enable Source'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID দিন।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Checking up to 20 enabled sources for this match...'; });
                try {
                  final report = await StreamSourceService.checkMatchStreamsNow(
                    matchId: matchId.text.trim(),
                    adminToken: _streamAdminToken,
                  );
                  final checked = report['checked'] ?? 0;
                  final healthy = report['healthy'] ?? 0;
                  final degraded = report['degraded'] ?? 0;
                  final unhealthy = report['unhealthy'] ?? 0;
                  setDialogState(() => resultText =
                      'Recheck complete: $checked checked • $healthy healthy • $degraded degraded • $unhealthy unhealthy.\nLoad Sources to view updated health history.');
                  _showSnackBar('Match stream health recheck completed.', Colors.green);
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Recheck This Match'),
            ),
            TextButton(
              onPressed: busy ? null : () async {
                if (matchId.text.trim().isEmpty ||
                    disableSourceId.text.trim().isEmpty) {
                  setDialogState(() => resultText = 'Match ID এবং Source ID দিতে হবে।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Disabling source...'; });
                try {
                  await StreamSourceService.controlSource(
                    matchId: matchId.text.trim(),
                    sourceId: disableSourceId.text.trim(),
                    adminToken: _streamAdminToken,
                    enabled: false,
                  );
                  setDialogState(() => resultText = 'Source disabled; it will no longer be sent to viewers.');
                  _showSnackBar('Stream source disabled.', Colors.orange);
                } catch (error) {
                  setDialogState(() => resultText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: const Text('Disable Source'),
            ),
            ],
            ElevatedButton(
              onPressed: busy ? null : () async {
                final p = int.tryParse(priority.text.trim()) ?? 100;
                final rawEntries = url.text.split(RegExp(r'\r?\n'))
                    .map((value) => value.trim()).where((value) => value.isNotEmpty).toList();
                if (matchId.text.trim().isEmpty || rawEntries.isEmpty) {
                  setDialogState(() => resultText = 'ম্যাচ নির্বাচন করুন এবং অন্তত একটি Feed URL দিন।');
                  return;
                }
                setDialogState(() { busy = true; resultText = 'Feed URL যাচাই ও প্রস্তুত করা হচ্ছে...'; });
                var feeds = <Map<String, String>>[];
                try {
                  if (url.text.trimLeft().startsWith('#EXTM3U')) {
                    feeds.addAll(parseMatchPlaylist(url.text.trim(), null));
                  } else for (final raw in rawEntries) {
                    final uri = Uri.tryParse(raw);
                    if (uri == null || !{'http', 'https'}.contains(uri.scheme.toLowerCase()) || uri.host.isEmpty) {
                      setDialogState(() => resultText = 'একটি Feed URL সঠিক নয়: $raw');
                      return;
                    }
                    final looksLikePlaylist = uri.path.toLowerCase().endsWith('.m3u');
                    if (!looksLikePlaylist) {
                      feeds.add({'url': uri.toString(), 'label': ''});
                      continue;
                    }
                    final client = HttpClient()..connectionTimeout = const Duration(seconds: 8);
                    try {
                      final request = await client.getUrl(uri).timeout(const Duration(seconds: 10));
                      request.headers.set(HttpHeaders.acceptHeader, 'application/vnd.apple.mpegurl, audio/x-mpegurl, */*');
                      final response = await request.close().timeout(const Duration(seconds: 15));
                      if (response.statusCode < 200 || response.statusCode >= 300) {
                        throw Exception('Playlist লোড হয়নি (HTTP ${response.statusCode})');
                      }
                      final playlist = await response.transform(utf8.decoder).join();
                      if (!playlist.trimLeft().startsWith('#EXTM3U')) {
                        throw const FormatException('এই URL-এ M3U Playlist পাওয়া যায়নি।');
                      }
                      feeds.addAll(parseMatchPlaylist(playlist, uri));
                    } finally {
                      client.close(force: true);
                    }
                  }
                  final seenUrls = <String>{};
                  feeds = feeds.where((feed) => seenUrls.add(feed['url']!)).toList();
                  if (feeds.isEmpty) throw const FormatException('কোনো ব্যবহারযোগ্য Feed URL পাওয়া যায়নি।');
                } catch (error) {
                  setDialogState(() => resultText = 'Feed URL যোগ করা যায়নি: $error');
                  return;
                }
                setDialogState(() => resultText = 'মোট ${feeds.length}টি Feed সংরক্ষণ হচ্ছে...');
                var saved = 0;
                try {
                  for (var i = 0; i < feeds.length; i++) {
                    final generatedSourceId = 'source-${DateTime.now().millisecondsSinceEpoch}-${i + 1}';
                    final playlistLabel = feeds[i]['label']?.trim() ?? '';
                    final baseLabel = label.text.trim();
                    final sourceLabel = playlistLabel.isNotEmpty
                        ? playlistLabel
                        : baseLabel.isEmpty
                            ? (i == 0 ? 'প্রধান Live' : 'Backup ${i}')
                            : (feeds.length == 1 ? baseLabel : '$baseLabel ${i == 0 ? 'প্রধান' : 'Backup ${i}'}');
                    await StreamSourceService.adminRequest(
                      matchId: matchId.text.trim(),
                      adminToken: _streamAdminToken,
                      sourceId: generatedSourceId,
                      label: sourceLabel,
                      url: feeds[i]['url']!,
                      priority: p + i,
                      approved: approved,
                      sourceType: sourceType,
                      qualityUrls: {
                        if (feeds.length == 1 && quality240.text.trim().isNotEmpty) '240p': quality240.text.trim(),
                        if (feeds.length == 1 && quality360.text.trim().isNotEmpty) '360p': quality360.text.trim(),
                        if (feeds.length == 1 && quality480.text.trim().isNotEmpty) '480p': quality480.text.trim(),
                        if (feeds.length == 1 && quality720.text.trim().isNotEmpty) '720p': quality720.text.trim(),
                        if (feeds.length == 1 && quality1080.text.trim().isNotEmpty) '1080p': quality1080.text.trim(),
                      },
                    );
                    saved++;
                  }
                  setDialogState(() => resultText = '$savedটি Feed সংরক্ষিত হয়েছে। সার্ভার যাচাইয়ের পর সচল লিংক দর্শকদের কাছে যাবে।');
                  _showSnackBar('$savedটি লাইভ Feed সংরক্ষিত হয়েছে।', Colors.green);
                } catch (error) {
                  setDialogState(() => resultText = '$savedটি সংরক্ষিত হয়েছে; পরের Feed-এ সমস্যা: $error');
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
              child: const Text('লাইভ লিংক যোগ করুন', style: TextStyle(color: Colors.black)),
            ),
          ],
        ),
      ),
    );
    matchId.dispose();
    label.dispose();
    url.dispose();
    quality240.dispose();
    quality360.dispose();
    quality480.dispose();
    quality720.dispose();
    quality1080.dispose();
    priority.dispose();
    disableSourceId.dispose();
  }

  Future<void> _showDailyReportDashboard() async {
    final token = TextEditingController(text: _streamAdminToken);
    final utc = DateTime.now().toUtc();
    final prev = DateTime.utc(utc.year, utc.month, utc.day).subtract(const Duration(days: 1));
    String reportDate = '${prev.year.toString().padLeft(4, '0')}-${prev.month.toString().padLeft(2, '0')}-${prev.day.toString().padLeft(2, '0')}';
    bool busy = false;
    String? message;
    Map<String, dynamic>? status;

    Future<void> refresh(StateSetter setStateDialog) async {
      if (token.text.trim().isEmpty) { setStateDialog(() => message = 'Admin API Token is required.'); return; }
      setStateDialog(() { busy = true; message = 'Loading report status...'; });
      try {
        final data = await StreamSourceService.fetchDailyTelegramReports(adminToken: token.text.trim(), limit: 30);
        _streamAdminToken = token.text.trim();
        setStateDialog(() { status = data; message = 'Delivery status refreshed.'; });
      } catch (error) { setStateDialog(() => message = error.toString()); }
      finally { setStateDialog(() => busy = false); }
    }

    Future<void> submit(StateSetter setStateDialog, bool resend) async {
      if (token.text.trim().isEmpty) { setStateDialog(() => message = 'Admin API Token is required.'); return; }
      setStateDialog(() { busy = true; message = 'Submitting report request...'; });
      try {
        final result = await StreamSourceService.requestDailyTelegramReport(
          adminToken: token.text.trim(), reportDate: reportDate, resend: resend);
        _streamAdminToken = token.text.trim();
        final delivery = result['delivery'] is Map ? result['delivery'] as Map : const <dynamic, dynamic>{};
        setStateDialog(() => message = 'Report $reportDate: ${result['queued'] == true ? 'queued' : 'already queued/sent'}. Sent now: ${delivery['telegram_daily_reports_sent'] ?? 0}.');
        final data = await StreamSourceService.fetchDailyTelegramReports(adminToken: token.text.trim(), limit: 30);
        setStateDialog(() => status = data);
      } catch (error) { setStateDialog(() => message = error.toString()); }
      finally { setStateDialog(() => busy = false); }
    }

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setStateDialog) {
          final reports = status?['reports'] is List ? status!['reports'] as List : const <dynamic>[];
          final health = (status?['delivery_health'] ?? 'not_loaded').toString();
          final color = health == 'ok' ? Colors.greenAccent : health == 'needs_attention' ? Colors.redAccent : Colors.orangeAccent;
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Daily Recovery Report Dashboard', style: TextStyle(color: Colors.white)),
            content: SizedBox(width: double.maxFinite, child: SingleChildScrollView(
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                _streamField(token, 'Admin API Token', obscure: true),
                Row(children: [
                  Expanded(child: Text('Delivery: ${health.toUpperCase()}', style: TextStyle(color: color, fontWeight: FontWeight.bold))),
                  IconButton(onPressed: busy ? null : () => refresh(setStateDialog), icon: const Icon(Icons.refresh, color: Colors.cyanAccent)),
                ]),
                if (status != null) ...[
                  Text('Total: ${status!['total_reports'] ?? 0} • Sent: ${status!['sent_reports'] ?? 0} • Pending: ${status!['pending_reports'] ?? 0}',
                    style: const TextStyle(color: Colors.white70, fontSize: 12)),
                  Text('Needs attention: ${status!['reports_needing_attention'] ?? 0}',
                    style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                  Text('Telegram configured: ${status!['telegram_configured'] == true ? 'Yes' : 'No'} • Enabled: ${status!['telegram_enabled'] == true ? 'Yes' : 'No'}',
                    style: const TextStyle(color: Colors.white60, fontSize: 11)),
                  const SizedBox(height: 10),
                  const Text('Recent report history', style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                  ...reports.map((item) {
                    if (item is! Map) return const SizedBox.shrink();
                    final state = (item['status'] ?? 'unknown').toString();
                    final stateColor = state == 'sent' ? Colors.greenAccent : state == 'needs_attention' ? Colors.redAccent : Colors.orangeAccent;
                    return Padding(padding: const EdgeInsets.symmetric(vertical: 5), child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text('${item['report_date'] ?? '-'} • ${state.toUpperCase()}',
                          style: TextStyle(color: stateColor, fontWeight: FontWeight.bold, fontSize: 11)),
                        Text('Attempts: ${item['attempts'] ?? 0} • Next retry: ${item['next_attempt_at'] ?? '—'}',
                          style: const TextStyle(color: Colors.white60, fontSize: 10)),
                        if ((item['last_error'] ?? '').toString().isNotEmpty)
                          Text('Last error: ${item['last_error']}', style: const TextStyle(color: Colors.redAccent, fontSize: 10)),
                      ]));
                  }),
                ],
                const SizedBox(height: 12),
                const Text('Manual report request', style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                Row(children: [
                  Expanded(child: Text(reportDate, style: const TextStyle(color: Colors.white))),
                  TextButton.icon(
                    onPressed: busy ? null : () async {
                      final today = DateTime.now();
                      final picked = await showDatePicker(
                        context: dialogContext,
                        initialDate: DateTime.now().subtract(const Duration(days: 1)),
                        firstDate: DateTime(today.year, today.month, today.day).subtract(const Duration(days: 90)),
                        lastDate: DateTime(today.year, today.month, today.day).subtract(const Duration(days: 1)),
                        builder: (context, child) => Theme(data: ThemeData.dark(), child: child!),
                      );
                      if (picked != null) {
                        setStateDialog(() => reportDate = '${picked.year.toString().padLeft(4, '0')}-${picked.month.toString().padLeft(2, '0')}-${picked.day.toString().padLeft(2, '0')}');
                      }
                    },
                    icon: const Icon(Icons.calendar_month, color: Colors.cyanAccent),
                    label: const Text('Choose date', style: TextStyle(color: Colors.cyanAccent)),
                  ),
                ]),
                if (message != null) Text(message!, style: const TextStyle(color: Colors.white70, fontSize: 11)),
              ]),
            )),
            actions: [
              TextButton(onPressed: busy ? null : () => Navigator.pop(dialogContext), child: const Text('Close')),
              TextButton(onPressed: busy ? null : () => submit(setStateDialog, true),
                child: const Text('Resend selected', style: TextStyle(color: Colors.orangeAccent))),
              ElevatedButton(onPressed: busy ? null : () => submit(setStateDialog, false),
                child: Text(busy ? 'Working...' : 'Request Report')),
            ],
          );
        },
      ),
    );
    token.dispose();
  }

  Future<void> _showWorkerAlertDeliveryDashboard() async {
    final token = TextEditingController(text: _streamAdminToken);
    bool busy = false;
    String? message;
    Map<String, dynamic>? status;

    Future<void> refresh(StateSetter setDialogState) async {
      if (token.text.trim().isEmpty) {
        setDialogState(() => message = 'Admin API Token is required.');
        return;
      }
      setDialogState(() { busy = true; message = 'Loading worker alert delivery history...'; });
      try {
        final data = await StreamSourceService.fetchWorkerSlowPhaseAlerts(
          adminToken: token.text.trim(),
          limit: 50,
        );
        _streamAdminToken = token.text.trim();
        setDialogState(() { status = data; message = 'Delivery history refreshed.'; });
      } catch (error) {
        setDialogState(() => message = error.toString());
      } finally {
        setDialogState(() => busy = false);
      }
    }

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          final alerts = status?['alerts'] is List
              ? status!['alerts'] as List
              : const <dynamic>[];
          final health = (status?['delivery_health'] ?? 'not_loaded').toString();
          final healthColor = health == 'ok'
              ? Colors.greenAccent
              : health == 'needs_attention'
                  ? Colors.redAccent
                  : Colors.orangeAccent;
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Worker Alert Delivery History',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _streamField(token, 'Admin API Token', obscure: true),
                    const SizedBox(height: 10),
                    Row(children: [
                      Expanded(child: Text('Delivery: ${health.toUpperCase()}',
                          style: TextStyle(color: healthColor, fontWeight: FontWeight.bold))),
                      IconButton(
                        onPressed: busy ? null : () => refresh(setDialogState),
                        icon: const Icon(Icons.refresh, color: Colors.cyanAccent),
                      ),
                    ]),
                    if (status != null) ...[
                      Text('Recent: ${status!['total_alerts'] ?? 0} • Sent: ${status!['sent_alerts'] ?? 0} • Pending: ${status!['pending_alerts'] ?? 0}',
                          style: const TextStyle(color: Colors.white70, fontSize: 12)),
                      Text('Needs attention: ${status!['alerts_needing_attention'] ?? 0}',
                          style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                      Text('Telegram configured: ${status!['telegram_configured'] == true ? 'Yes' : 'No'} • Enabled: ${status!['telegram_enabled'] == true ? 'Yes' : 'No'}',
                          style: const TextStyle(color: Colors.white60, fontSize: 11)),
                      const SizedBox(height: 10),
                      const Text('Recent Worker Phase Alerts',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      if (alerts.isEmpty)
                        const Padding(
                          padding: EdgeInsets.symmetric(vertical: 8),
                          child: Text('No worker phase alerts found in the retained history.',
                              style: TextStyle(color: Colors.white54, fontSize: 11)),
                        ),
                      ...alerts.map((item) {
                        if (item is! Map) return const SizedBox.shrink();
                        final state = (item['status'] ?? 'unknown').toString();
                        final stateColor = state == 'sent'
                            ? Colors.greenAccent
                            : state == 'needs_attention'
                                ? Colors.redAccent
                                : Colors.orangeAccent;
                        return Padding(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text('${item['title'] ?? 'Worker Alert'} • ${item['phase'] ?? 'Unknown phase'} • ${state.toUpperCase()}',
                                  style: TextStyle(color: stateColor, fontWeight: FontWeight.bold, fontSize: 11)),
                              Text('Attempts: ${item['attempts'] ?? 0} • Created: ${_formatEventTime(item['created_at'])}',
                                  style: const TextStyle(color: Colors.white60, fontSize: 10)),
                              Text('Next retry: ${_formatEventTime(item['next_attempt_at'])} • Sent: ${_formatEventTime(item['sent_at'])}',
                                  style: const TextStyle(color: Colors.white60, fontSize: 10)),
                              if ((item['last_error'] ?? '').toString().isNotEmpty)
                                Text('Last delivery error: ${item['last_error']}',
                                    style: const TextStyle(color: Colors.redAccent, fontSize: 10)),
                              if ((item['message'] ?? '').toString().isNotEmpty)
                                Text(item['message'].toString(),
                                    style: const TextStyle(color: Colors.white54, fontSize: 10)),
                              const Divider(color: Colors.white12),
                            ],
                          ),
                        );
                      }),
                      Text('History retention: ${status!['retention_hours'] ?? 12} hours',
                          style: const TextStyle(color: Colors.white38, fontSize: 10)),
                    ],
                    if (message != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 8),
                        child: Text(message!,
                            style: const TextStyle(color: Colors.white54, fontSize: 10)),
                      ),
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
              ElevatedButton(
                onPressed: busy ? null : () => refresh(setDialogState),
                child: Text(busy ? 'Loading...' : 'Refresh History'),
              ),
            ],
          );
        },
      ),
    );
    token.dispose();
  }

  Future<void> _showTelegramSettings() async {
    final token = TextEditingController(text: _streamAdminToken);
    bool busy = false;
    String statusText = 'Load server Telegram configuration to begin.';
    bool configured = false;
    bool enabled = false;

    Future<void> refresh(StateSetter setDialogState) async {
      if (token.text.trim().isEmpty) {
        setDialogState(() => statusText = 'Admin API Token is required.');
        return;
      }
      setDialogState(() { busy = true; statusText = 'Checking server Telegram configuration...'; });
      try {
        final result = await StreamSourceService.fetchTelegramStatus(
          adminToken: token.text.trim(),
        );
        configured = result['configured'] == true;
        enabled = result['enabled'] == true;
        _streamAdminToken = token.text.trim();
        setDialogState(() => statusText =
            'Configured: ${configured ? 'Yes' : 'No'}'
            '\nEnabled: ${enabled ? 'Yes' : 'No'}'
            '\nBot token present: ${result['token_present'] == true ? 'Yes' : 'No'}'
            '\nChat ID present: ${result['chat_id_present'] == true ? 'Yes' : 'No'}'
            '\nAdmin commands enabled: ${result['commands_enabled'] == true ? 'Yes' : 'No'}'
            '\nAllowlisted Admin count: ${result['allowed_users_count'] ?? 0}'
            '\n\nSecrets are kept on the server and are never displayed here.');
      } catch (error) {
        setDialogState(() => statusText = error.toString());
      } finally {
        setDialogState(() => busy = false);
      }
    }

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) => AlertDialog(
          backgroundColor: const Color(0xFF1c222d),
          title: const Text('Telegram Bot Integration',
              style: TextStyle(color: Colors.white)),
          content: SizedBox(
            width: double.maxFinite,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _streamField(token, 'Admin API Token', obscure: true),
                  const SizedBox(height: 12),
                  Text(statusText,
                      style: const TextStyle(color: Colors.white70, fontSize: 12)),
                  const SizedBox(height: 12),
                  const Text(
                    'Server environment variables required:\n'
                    'CRICKET_GURU_TELEGRAM_BOT_TOKEN\n'
                    'CRICKET_GURU_TELEGRAM_CHAT_ID\n'
                    'CRICKET_GURU_TELEGRAM_ALLOWED_USER_IDS\n'
                    'CRICKET_GURU_TELEGRAM_ENABLED=1',
                    style: TextStyle(color: Colors.cyanAccent, fontSize: 11),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    'Do not paste the Bot Token into the app or commit it to GitHub. '
                    'Set it privately in the server environment.',
                    style: TextStyle(color: Colors.orangeAccent, fontSize: 11),
                  ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => refresh(setDialogState),
              child: const Text('Check Configuration'),
            ),
            ElevatedButton(
              onPressed: busy ? null : () async {
                if (token.text.trim().isEmpty) {
                  setDialogState(() => statusText = 'Admin API Token is required.');
                  return;
                }
                setDialogState(() { busy = true; statusText = 'Sending Telegram test message...'; });
                try {
                  final result = await StreamSourceService.sendTelegramTest(
                    adminToken: token.text.trim(),
                  );
                  setDialogState(() => statusText =
                      result['sent'] == true
                          ? 'Test message sent successfully. Message ID: ${result['message_id'] ?? '—'}'
                          : 'Telegram test message was not confirmed.');
                } catch (error) {
                  setDialogState(() => statusText = error.toString());
                } finally {
                  setDialogState(() => busy = false);
                }
              },
              child: Text(busy ? 'Please wait...' : 'Send Test Message'),
            ),
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('Close'),
            ),
          ],
        ),
      ),
    );
    token.dispose();
  }

  Future<void> _showReliabilityAlerts() async {
    final token = TextEditingController(text: _streamAdminToken);
    bool busy = false;
    String? message;
    List<Map<String, dynamic>> alerts = [];

    Future<void> loadAlerts(StateSetter setDialogState, {bool runCheck = false}) async {
      if (token.text.trim().isEmpty) {
        setDialogState(() => message = 'Admin API Token is required.');
        return;
      }
      setDialogState(() { busy = true; message = runCheck
          ? 'Checking live Source reliability...' : 'Loading open alerts...'; });
      try {
        if (runCheck) {
          final result = await StreamSourceService.checkReliabilityAlertsNow(
            adminToken: token.text.trim(),
          );
          message = 'Checked ${result['checked_sources'] ?? 0} sources • '
              '${result['alerts_created_or_updated'] ?? 0} alert(s) active/updated • '
              '${result['alerts_resolved'] ?? 0} resolved.';
        }
        final result = await StreamSourceService.fetchReliabilityAlerts(
          adminToken: token.text.trim(),
          status: 'open',
          limit: 100,
        );
        alerts = (result['alerts'] as List? ?? const [])
            .whereType<Map>()
            .map((item) => Map<String, dynamic>.from(item))
            .toList();
        _streamAdminToken = token.text.trim();
        if (message == null || !runCheck) {
          message = alerts.isEmpty ? 'No open reliability alerts.' : '${alerts.length} open alert(s).';
        }
      } catch (error) {
        message = error.toString();
      } finally {
        setDialogState(() => busy = false);
      }
    }

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) => AlertDialog(
          backgroundColor: const Color(0xFF1c222d),
          title: const Text('Source Reliability Alerts',
              style: TextStyle(color: Colors.white)),
          content: SizedBox(
            width: double.maxFinite,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _streamField(token, 'Admin API Token', obscure: true),
                  const SizedBox(height: 10),
                  if (message != null)
                    Text(message!, style: const TextStyle(color: Colors.white70, fontSize: 11)),
                  const SizedBox(height: 8),
                  if (alerts.isEmpty)
                    const Text('No open alerts loaded. Run a check or refresh the list.',
                        style: TextStyle(color: Colors.white54, fontSize: 11)),
                  ...alerts.map((alert) {
                    final severity = (alert['severity'] ?? 'warning').toString();
                    final color = severity == 'critical' ? Colors.redAccent : Colors.orangeAccent;
                    final details = alert['details'] is Map
                        ? alert['details'] as Map : const <dynamic, dynamic>{};
                    final recommendations = alert['recommendations'] is List
                        ? alert['recommendations'] as List : const <dynamic>[];
                    final recommendationText = recommendations.isEmpty
                        ? 'No currently verified same-match backup recommendation.'
                        : recommendations.take(3).map((item) => item is Map
                            ? '${item['label'] ?? item['source_id']} (healthy)'
                            : '').where((item) => item.isNotEmpty).join(', ');
                    return Container(
                      margin: const EdgeInsets.only(bottom: 10),
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: const Color(0xFF10151e),
                        borderRadius: BorderRadius.circular(8),
                        border: Border.all(color: color.withOpacity(0.45)),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text('${severity.toUpperCase()} • ${alert['title'] ?? alert['alert_type']}',
                              style: TextStyle(color: color, fontWeight: FontWeight.bold, fontSize: 12)),
                          const SizedBox(height: 4),
                          Text('Match ${alert['match_id']} • Source ${alert['source_id']}',
                              style: const TextStyle(color: Colors.white70, fontSize: 10)),
                          const SizedBox(height: 4),
                          Text((details['message'] ?? '').toString(),
                              style: const TextStyle(color: Colors.white70, fontSize: 11)),
                          const SizedBox(height: 5),
                          Text('Suggested same-match backups: $recommendationText',
                              style: const TextStyle(color: Colors.cyanAccent, fontSize: 10)),
                          Align(
                            alignment: Alignment.centerRight,
                            child: TextButton(
                              onPressed: busy ? null : () async {
                                setDialogState(() { busy = true; message = 'Acknowledging alert...'; });
                                try {
                                  await StreamSourceService.acknowledgeReliabilityAlert(
                                    alertId: alert['alert_id'].toString(),
                                    adminToken: token.text.trim(),
                                  );
                                  alerts.removeWhere((item) => item['alert_id'] == alert['alert_id']);
                                  setDialogState(() => message = 'Alert acknowledged.');
                                } catch (error) {
                                  setDialogState(() => message = error.toString());
                                } finally {
                                  setDialogState(() => busy = false);
                                }
                              },
                              child: const Text('Acknowledge'),
                            ),
                          ),
                        ],
                      ),
                    );
                  }),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => loadAlerts(setDialogState),
              child: const Text('Refresh Alerts'),
            ),
            ElevatedButton(
              onPressed: busy ? null : () => loadAlerts(setDialogState, runCheck: true),
              child: Text(busy ? 'Please wait...' : 'Check Now'),
            ),
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('Close'),
            ),
          ],
        ),
      ),
    );
    token.dispose();
  }

  Future<void> _showRecoveryPerformance() async {
    final token = TextEditingController(text: _streamAdminToken);
    int hours = 12;
    bool busy = false;
    String? errorText;
    Map<String, dynamic>? report;

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          final player = report?['player'] is Map
              ? report!['player'] as Map : const <dynamic, dynamic>{};
          final feedback = report?['playback_feedback'] is Map
              ? report!['playback_feedback'] as Map : const <dynamic, dynamic>{};
          final sources = report?['sources'] is List
              ? report!['sources'] as List : const <dynamic>[];
          final hourly = report?['hourly'] is List
              ? report!['hourly'] as List : const <dynamic>[];

          Widget metric(String label, Object? value, Color color) => Expanded(
            child: Container(
              padding: const EdgeInsets.all(9),
              decoration: BoxDecoration(
                color: const Color(0xFF10151e),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${value ?? '-'}',
                    style: TextStyle(color: color, fontSize: 19, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 3),
                  Text(label, style: const TextStyle(color: Colors.white60, fontSize: 10)),
                ],
              ),
            ),
          );

          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Player Recovery Performance',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _streamField(token, 'Admin API Token', obscure: true),
                    DropdownButtonFormField<int>(
                      value: hours,
                      dropdownColor: const Color(0xFF10151e),
                      style: const TextStyle(color: Colors.white),
                      decoration: const InputDecoration(
                        labelText: 'Report window',
                        labelStyle: TextStyle(color: Colors.white70),
                      ),
                      items: const [1, 3, 6, 12]
                          .map((value) => DropdownMenuItem(
                                value: value, child: Text('$value hours')))
                          .toList(),
                      onChanged: busy ? null : (value) =>
                          setDialogState(() => hours = value ?? 12),
                    ),
                    const SizedBox(height: 12),
                    if (errorText != null)
                      Text(errorText!, style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                    if (report != null) ...[
                      Row(children: [
                        metric('Buffering', player['buffering_starts'], Colors.orangeAccent),
                        const SizedBox(width: 6),
                        metric('Switch starts', player['source_switch_started'], Colors.white),
                      ]),
                      const SizedBox(height: 6),
                      Row(children: [
                        metric('Switch success', player['source_switch_success'], Colors.greenAccent),
                        const SizedBox(width: 6),
                        metric('Switch failed', player['source_switch_failed'], Colors.redAccent),
                      ]),
                      const SizedBox(height: 6),
                      Row(children: [
                        metric('Success rate', player['source_switch_success_rate_percent'] == null
                            ? 'N/A' : '${player['source_switch_success_rate_percent']}%',
                            Colors.lightGreenAccent),
                        const SizedBox(width: 6),
                        metric('Quality fallback', player['quality_fallbacks'], Colors.cyanAccent),
                      ]),
                      const SizedBox(height: 6),
                      Row(children: [
                        metric('Retries', player['retries_scheduled'], Colors.amber),
                        const SizedBox(width: 6),
                        metric('Retry exhausted', player['retry_exhausted'], Colors.redAccent),
                      ]),
                      const SizedBox(height: 10),
                      Text('Playback feedback • Started ${feedback['started'] ?? 0} • Stalled ${feedback['stalled'] ?? 0} • Failed ${feedback['failed'] ?? 0} • Recovered ${feedback['recovered'] ?? 0}',
                          style: const TextStyle(color: Colors.white70, fontSize: 11)),
                      const SizedBox(height: 10),
                      Text('Average switch setup duration: ${player['average_switch_duration_ms'] == null ? 'Not available' : '${player['average_switch_duration_ms']} ms'}',
                          style: const TextStyle(color: Colors.white70, fontSize: 11)),
                      const SizedBox(height: 14),
                      const Text('Sources with most runtime events',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 6),
                      if (sources.isEmpty)
                        const Text('No Player runtime events recorded.',
                            style: TextStyle(color: Colors.white60, fontSize: 11)),
                      ...sources.take(12).map((item) {
                        if (item is! Map) return const SizedBox.shrink();
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 7),
                          child: Text(
                            '${item['label'] ?? item['source_id']} • Match ${item['match_id']}\n'
                            'Buffering ${item['buffering'] ?? 0} • Switch ${item['switch_started'] ?? 0}'
                            ' • Success ${item['switch_success'] ?? 0} • Failed ${item['switch_failed'] ?? 0}',
                            style: const TextStyle(color: Colors.white70, fontSize: 10)),
                        );
                      }),
                      const SizedBox(height: 10),
                      const Text('Hourly recovery activity',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 5),
                      ...hourly.reversed.take(12).map((item) {
                        if (item is! Map) return const SizedBox.shrink();
                        return Text(
                          '${item['hour']} • Buffer ${item['buffering'] ?? 0}'
                          ' • Switch ${item['switch_started'] ?? 0}'
                          ' • OK ${item['switch_success'] ?? 0}'
                          ' • Failed ${item['switch_failed'] ?? 0}',
                          style: const TextStyle(color: Colors.white60, fontSize: 10));
                      }),
                      const SizedBox(height: 10),
                      Text((report?['note'] ?? '').toString(),
                          style: const TextStyle(color: Colors.white38, fontSize: 10)),
                    ],
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
              ElevatedButton(
                onPressed: busy ? null : () async {
                  if (token.text.trim().isEmpty) {
                    setDialogState(() => errorText = 'Admin API token is required.');
                    return;
                  }
                  setDialogState(() { busy = true; errorText = null; });
                  try {
                    final data = await StreamSourceService.fetchRecoveryPerformance(
                      adminToken: token.text.trim(), hours: hours);
                      setDialogState(() => report = data);
                  } catch (error) {
                    setDialogState(() => errorText = error.toString());
                  } finally {
                    setDialogState(() => busy = false);
                  }
                },
                child: Text(busy ? 'Loading...' : 'Load Performance'),
              ),
            ],
          );
        },
      ),
    );
    token.dispose();
  }

  Future<void> _showAppStability() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before viewing app stability.', Colors.orange);
      return;
    }
    int hours = 24;
    bool busy = false;
    String? errorText;
    Map<String, dynamic>? report;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          final types = report?['by_type'] is List
              ? report!['by_type'] as List : const <dynamic>[];
          final versions = report?['by_version'] is List
              ? report!['by_version'] as List : const <dynamic>[];
          final errors = report?['recent_errors'] is List
              ? report!['recent_errors'] as List : const <dynamic>[];
          Future<void> load() async {
            setDialogState(() { busy = true; errorText = null; });
            try {
              final data = await StreamSourceService.fetchAppHealthSummary(
                adminToken: _streamAdminToken, hours: hours,
              );
              setDialogState(() { report = data; busy = false; });
            } catch (error) {
              setDialogState(() { errorText = error.toString(); busy = false; });
            }
          }
          if (report == null && !busy && errorText == null) {
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (dialogContext.mounted) load();
            });
          }
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('App Stability Monitoring',
              style: TextStyle(color: Colors.amber)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  DropdownButtonFormField<int>(
                    value: hours,
                    dropdownColor: const Color(0xFF252d3a),
                    decoration: const InputDecoration(
                      labelText: 'Reporting period',
                      labelStyle: TextStyle(color: Colors.white70),
                    ),
                    style: const TextStyle(color: Colors.white),
                    items: const [
                      DropdownMenuItem(value: 1, child: Text('Last 1 hour')),
                      DropdownMenuItem(value: 24, child: Text('Last 24 hours')),
                      DropdownMenuItem(value: 168, child: Text('Last 7 days')),
                      DropdownMenuItem(value: 720, child: Text('Last 30 days')),
                    ],
                    onChanged: busy ? null : (value) {
                      if (value == null) return;
                      setDialogState(() { hours = value; report = null; });
                      load();
                    },
                  ),
                  const SizedBox(height: 12),
                  if (report != null) ...[
                    Text('Total health events: ${report!['total_events']}',
                      style: const TextStyle(color: Colors.amber,
                        fontSize: 20, fontWeight: FontWeight.bold)),
                    const SizedBox(height: 10),
                    const Text('Event summary',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    for (final item in types)
                      if (item is Map)
                        ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text('${item['event_type']}',
                            style: const TextStyle(color: Colors.white70)),
                          trailing: Text('${item['count']}',
                            style: const TextStyle(color: Colors.amber)),
                        ),
                    const Divider(color: Colors.white24),
                    const Text('App versions',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    for (final item in versions)
                      if (item is Map)
                        ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text('${item['app_version'].toString().isEmpty ? 'Unknown' : item['app_version']}',
                            style: const TextStyle(color: Colors.white70)),
                          trailing: Text('${item['count']}',
                            style: const TextStyle(color: Colors.amber)),
                        ),
                    const Divider(color: Colors.white24),
                    const Text('Recent fatal signals',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    if (errors.isEmpty)
                      const Text('No fatal error signals recorded.',
                        style: TextStyle(color: Colors.greenAccent))
                    else
                      for (final item in errors)
                        if (item is Map)
                          ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text('${item['error_code']}',
                              style: const TextStyle(color: Colors.redAccent)),
                            subtitle: Text('${item['event_type']} • ${item['app_version']}',
                              style: const TextStyle(color: Colors.white54)),
                          ),
                    const Text('Only safe error categories and app versions are stored. Full stack traces stay in Firebase Crashlytics.',
                      style: TextStyle(color: Colors.white54, fontSize: 11)),
                  ] else if (busy)
                    const Center(child: Padding(
                      padding: EdgeInsets.all(20),
                      child: CircularProgressIndicator(color: Colors.amber)))
                  else if (errorText != null)
                    Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                ]),
              ),
            ),
            actions: [
              TextButton(onPressed: busy ? null : load,
                child: const Text('Refresh')),
              TextButton(onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close')),
            ],
          );
        },
      ),
    );
  }

  Future<void> _showWebSearchDiscoveryStatus() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Owner login required to inspect web discovery.', Colors.orange);
      return;
    }
    try {
      final status = await StreamSourceService.fetchWebSearchDiscoveryStatus(
        adminToken: _streamAdminToken,
      );
      if (!mounted) return;
      final configured = status['configured'] == true;
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          backgroundColor: const Color(0xFF1c222d),
          title: const Text('Internet-wide Match Discovery',
              style: TextStyle(color: Colors.amber)),
          content: SizedBox(
            width: double.maxFinite,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(children: [
                  Icon(configured ? Icons.check_circle : Icons.warning_amber,
                      color: configured ? Colors.greenAccent : Colors.orangeAccent),
                  const SizedBox(width: 8),
                  Expanded(child: Text(
                    configured ? 'Search provider configured' : 'Search provider not configured',
                    style: TextStyle(
                      color: configured ? Colors.greenAccent : Colors.orangeAccent,
                      fontWeight: FontWeight.bold,
                    ),
                  )),
                ]),
                const SizedBox(height: 10),
                Text('Provider: ${status['provider'] ?? 'Brave Search API'}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Last status: ${status['last_status'] ?? 'not configured'}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Last attempt: ${status['last_attempt_at'] ?? '—'}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Last success: ${status['last_success_at'] ?? '—'}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Matches checked: ${status['matches_checked'] ?? 0}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Results seen: ${status['results_seen'] ?? 0}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Pending candidates submitted: ${status['submitted'] ?? 0}',
                    style: const TextStyle(color: Colors.white70)),
                Text('Daily search queries: ${status['daily_query_count'] ?? 0} / ${status['daily_query_limit'] ?? 120}',
                    style: const TextStyle(color: Colors.white70)),
                if ((status['last_error_code'] ?? '').toString().isNotEmpty)
                  Text('Last issue: ${status['last_error_code']}',
                      style: const TextStyle(color: Colors.orangeAccent)),
                if (!configured) ...[
                  const SizedBox(height: 10),
                  const Text(
                    'সার্ভার host-এর private environment/secret manager-এ CRICKET_GURU_BRAVE_SEARCH_API_KEY সেট করতে হবে। API key কখনো APK বা GitHub source-এ রাখবেন না।',
                    style: TextStyle(color: Colors.white54, fontSize: 12),
                  ),
                ],
                const SizedBox(height: 10),
                const Text(
                  'Search results শুধু Pending review queue-তে যাবে। Owner review ছাড়া কোনো candidate player-এ প্রকাশ বা চালু হবে না।',
                  style: TextStyle(color: Colors.white70, fontSize: 12),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close')),
          ],
        ),
      );
    } catch (error) {
      _showSnackBar('Web discovery status failed: $error', Colors.redAccent);
    }
  }

  Future<void> _showSecurityDashboard() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Owner login required for Security Dashboard.', Colors.orange);
      return;
    }
    bool busy = false;
    Map<String, dynamic>? status;
    String? errorText;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          Future<void> load() async {
            setDialogState(() { busy = true; errorText = null; });
            try {
              final result = await StreamSourceService.fetchSecurityStatus(
                adminToken: _streamAdminToken,
              );
              setDialogState(() { status = result; busy = false; });
            } catch (error) {
              setDialogState(() { errorText = error.toString(); busy = false; });
            }
          }

          Future<void> changeLock(bool locked) async {
            final confirmed = await showDialog<bool>(
              context: dialogContext,
              builder: (confirmContext) => AlertDialog(
                backgroundColor: const Color(0xFF1c222d),
                title: Text(locked ? 'Activate Emergency Lock?' : 'Deactivate Emergency Lock?',
                    style: const TextStyle(color: Colors.white)),
                content: Text(
                  locked
                      ? 'এটি privileged server operations সাময়িকভাবে বন্ধ করবে। Owner security recovery access থাকবে।'
                      : 'এতে privileged operations আবার চালু হবে। আপনি কি নিশ্চিত?',
                  style: const TextStyle(color: Colors.white70),
                ),
                actions: [
                  TextButton(onPressed: () => Navigator.pop(confirmContext, false),
                      child: const Text('Cancel')),
                  ElevatedButton(
                    onPressed: () => Navigator.pop(confirmContext, true),
                    style: ElevatedButton.styleFrom(
                      backgroundColor: locked ? Colors.redAccent : Colors.green,
                    ),
                    child: Text(locked ? 'Activate Lock' : 'Unlock'),
                  ),
                ],
              ),
            );
            if (confirmed != true) return;
            setDialogState(() { busy = true; errorText = null; });
            try {
              await StreamSourceService.setEmergencyLock(
                adminToken: _streamAdminToken,
                locked: locked,
              );
              final refreshed = await StreamSourceService.fetchSecurityStatus(
                adminToken: _streamAdminToken,
              );
              setDialogState(() { status = refreshed; busy = false; });
            } catch (error) {
              setDialogState(() { errorText = error.toString(); busy = false; });
            }
          }

          if (status == null && !busy && errorText == null) {
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (dialogContext.mounted) load();
            });
          }
          final locked = status?['emergency_lock'] == true;
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Security & Emergency Lock',
                style: TextStyle(color: Colors.amber)),
            content: SizedBox(
              width: double.maxFinite,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (busy) const LinearProgressIndicator(color: Colors.amber),
                  if (status != null) ...[
                    Row(children: [
                      Icon(locked ? Icons.lock : Icons.lock_open,
                          color: locked ? Colors.redAccent : Colors.greenAccent),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          locked ? 'Emergency Lock ACTIVE' : 'Emergency Lock INACTIVE',
                          style: TextStyle(
                            color: locked ? Colors.redAccent : Colors.greenAccent,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                    ]),
                    const SizedBox(height: 8),
                    const Text(
                      'Emergency Lock Owner-authenticated recovery access রেখে privileged operations বন্ধ করে।',
                      style: TextStyle(color: Colors.white70, fontSize: 12),
                    ),
                  ],
                  if (errorText != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                    ),
                ],
              ),
            ),
            actions: [
              TextButton(onPressed: busy ? null : load, child: const Text('Refresh')),
              if (status != null)
                ElevatedButton(
                  onPressed: busy ? null : () => changeLock(!locked),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: locked ? Colors.green : Colors.redAccent,
                  ),
                  child: Text(locked ? 'Deactivate Lock' : 'Activate Lock'),
                ),
              TextButton(onPressed: () => Navigator.pop(dialogContext),
                  child: const Text('Close')),
            ],
          );
        },
      ),
    );
  }

  Future<void> _showViewerAnalytics() async {
    if (_streamAdminToken.isEmpty) {
      _showSnackBar('Connect to the server before viewing analytics.', Colors.orange);
      return;
    }
    int hours = 24;
    bool busy = false;
    String? errorText;
    Map<String, dynamic>? report;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          final events = report?['by_event'] is List
              ? report!['by_event'] as List : const <dynamic>[];
          final matches = report?['top_matches'] is List
              ? report!['top_matches'] as List : const <dynamic>[];
          final activeMatches = report?['active_by_match'] is List
              ? report!['active_by_match'] as List : const <dynamic>[];
          final hourly = report?['hourly'] is List
              ? report!['hourly'] as List : const <dynamic>[];
          Future<void> load() async {
            setDialogState(() { busy = true; errorText = null; });
            try {
              final data = await StreamSourceService.fetchViewerAnalytics(
                adminToken: _streamAdminToken, hours: hours,
              );
              setDialogState(() { report = data; busy = false; });
            } catch (error) {
              setDialogState(() { errorText = error.toString(); busy = false; });
            }
          }
          Widget metric(String label, Object? value) => Expanded(
            child: Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: const Color(0xFF10151e),
                borderRadius: BorderRadius.circular(9),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('$value', style: const TextStyle(
                  color: Colors.amber, fontSize: 22, fontWeight: FontWeight.bold)),
                const SizedBox(height: 3),
                Text(label, style: const TextStyle(color: Colors.white60, fontSize: 11)),
              ]),
            ),
          );
          if (report == null && !busy && errorText == null) {
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (dialogContext.mounted) load();
            });
          }
          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Viewer Analytics', style: TextStyle(color: Colors.amber)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  DropdownButtonFormField<int>(
                    value: hours,
                    dropdownColor: const Color(0xFF252d3a),
                    decoration: const InputDecoration(
                      labelText: 'Reporting period',
                      labelStyle: TextStyle(color: Colors.white70),
                    ),
                    style: const TextStyle(color: Colors.white),
                    items: const [
                      DropdownMenuItem(value: 1, child: Text('Last 1 hour')),
                      DropdownMenuItem(value: 24, child: Text('Last 24 hours')),
                      DropdownMenuItem(value: 168, child: Text('Last 7 days')),
                      DropdownMenuItem(value: 720, child: Text('Last 30 days')),
                    ],
                    onChanged: busy ? null : (value) {
                      if (value == null) return;
                      setDialogState(() { hours = value; report = null; });
                      load();
                    },
                  ),
                  const SizedBox(height: 12),
                  if (report != null) ...[
                    Row(children: [
                      metric('Active viewers now', report!['active_viewers'] ?? 0),
                      const SizedBox(width: 8),
                      metric('Total events', report!['total_events']),
                    ]),
                    const SizedBox(height: 8),
                    Row(children: [
                      metric('Match opens', events.where((e) =>
                        e is Map && e['event_name'] == 'match_open')
                        .fold<int>(0, (sum, e) => sum + ((e['count'] as int?) ?? 0))),
                    ]),
                    const SizedBox(height: 12),
                    const Text('Event breakdown',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    for (final item in events)
                      if (item is Map)
                        ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text('${item['event_name']}',
                            style: const TextStyle(color: Colors.white70)),
                          trailing: Text('${item['count']}',
                            style: const TextStyle(color: Colors.amber)),
                        ),
                    const Divider(color: Colors.white24),
                    const Text('Most opened matches',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    if (matches.isEmpty)
                      const Text('No match activity yet.',
                        style: TextStyle(color: Colors.white54))
                    else
                      for (final item in matches)
                        if (item is Map)
                          ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text('${item['title'] ?? item['match_id']}',
                              style: const TextStyle(color: Colors.white70)),
                            trailing: Text('${item['count']}',
                              style: const TextStyle(color: Colors.amber)),
                          ),
                    const Divider(color: Colors.white24),
                    const Text('Currently watching by match',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    if (activeMatches.isEmpty)
                      const Text('No active match sessions in the last 90 seconds.',
                        style: TextStyle(color: Colors.white54))
                    else
                      for (final item in activeMatches)
                        if (item is Map)
                          ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text('${item['title'] ?? item['match_id']}',
                              style: const TextStyle(color: Colors.white70)),
                            trailing: Text('${item['count']}',
                              style: const TextStyle(color: Colors.greenAccent)),
                          ),
                    const Divider(color: Colors.white24),
                    Text('Hourly activity: ${hourly.length} time buckets',
                      style: const TextStyle(color: Colors.white70)),
                    const SizedBox(height: 6),
                    Text('Privacy: no account, device ID, IP address or stream URL is stored.',
                      style: const TextStyle(color: Colors.greenAccent, fontSize: 11)),
                  ] else if (busy)
                    const Center(child: Padding(
                      padding: EdgeInsets.all(20),
                      child: CircularProgressIndicator(color: Colors.amber)))
                  else if (errorText != null)
                    Text(errorText!, style: const TextStyle(color: Colors.redAccent)),
                ]),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : load,
                child: const Text('Refresh'),
              ),
              TextButton(
                onPressed: () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _showStreamFailureAnalytics() async {
    final token = TextEditingController(text: _streamAdminToken);
    int hours = 12;
    bool busy = false;
    String? errorText;
    Map<String, dynamic>? report;

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          final totals = report?['totals'] is Map
              ? report!['totals'] as Map
              : const <dynamic, dynamic>{};
          final errors = report?['failed_by_error_code'] is List
              ? report!['failed_by_error_code'] as List
              : const <dynamic>[];
          final sources = report?['sources'] is List
              ? report!['sources'] as List
              : const <dynamic>[];
          final hourly = report?['hourly'] is List
              ? report!['hourly'] as List
              : const <dynamic>[];

          Widget metric(String label, Object? value, Color color) => Expanded(
                child: Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: const Color(0xFF10151e),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('${value ?? 0}',
                          style: TextStyle(color: color, fontSize: 20, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 3),
                      Text(label, style: const TextStyle(color: Colors.white60, fontSize: 10)),
                    ],
                  ),
                ),
              );

          return AlertDialog(
            backgroundColor: const Color(0xFF1c222d),
            title: const Text('Stream Failure Analytics',
                style: TextStyle(color: Colors.white)),
            content: SizedBox(
              width: double.maxFinite,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _streamField(token, 'Admin API Token', obscure: true),
                    DropdownButtonFormField<int>(
                      value: hours,
                      dropdownColor: const Color(0xFF10151e),
                      style: const TextStyle(color: Colors.white),
                      decoration: const InputDecoration(
                        labelText: 'Report window',
                        labelStyle: TextStyle(color: Colors.white70),
                      ),
                      items: const [1, 3, 6, 12]
                          .map((value) => DropdownMenuItem(
                                value: value,
                                child: Text('$value hours'),
                              ))
                          .toList(),
                      onChanged: busy
                          ? null
                          : (value) => setDialogState(() => hours = value ?? 12),
                    ),
                    const SizedBox(height: 12),
                    if (errorText != null)
                      Text(errorText!, style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                    if (report != null) ...[
                      Row(
                        children: [
                          metric('Events', totals['total_events'], Colors.white),
                          const SizedBox(width: 6),
                          metric('Failed', totals['failed'], Colors.redAccent),
                        ],
                      ),
                      const SizedBox(height: 6),
                      Row(
                        children: [
                          metric('Stalled', totals['stalled'], Colors.orangeAccent),
                          const SizedBox(width: 6),
                          metric('Recovered', totals['recovered'], Colors.greenAccent),
                        ],
                      ),
                      const SizedBox(height: 14),
                      const Text('Failure by error type',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 6),
                      if (errors.isEmpty)
                        const Text('No classified failures in this period.',
                            style: TextStyle(color: Colors.white60, fontSize: 12)),
                      ...errors.map((item) {
                        if (item is! Map) return const SizedBox.shrink();
                        return _buildServerRow(
                          (item['error_code'] ?? 'unknown').toString(),
                          (item['count'] ?? 0).toString(),
                          Colors.orangeAccent,
                        );
                      }),
                      const SizedBox(height: 14),
                      const Text('Most affected sources',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 6),
                      if (sources.isEmpty)
                        const Text('No source feedback recorded.',
                            style: TextStyle(color: Colors.white60, fontSize: 12)),
                      ...sources.take(10).map((item) {
                        if (item is! Map) return const SizedBox.shrink();
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text('${item['label'] ?? item['source_id'] ?? 'Source'}',
                                  style: const TextStyle(color: Colors.white, fontSize: 12)),
                              Text(
                                'Match: ${item['match_id'] ?? '-'} • Failed: ${item['failed'] ?? 0} • Stalled: ${item['stalled'] ?? 0} • Recovered: ${item['recovered'] ?? 0}',
                                style: const TextStyle(color: Colors.white60, fontSize: 10),
                              ),
                            ],
                          ),
                        );
                      }),
                      const SizedBox(height: 10),
                      const Text('Hourly activity',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 5),
                      ...hourly.reversed.take(8).map((item) {
                        if (item is! Map) return const SizedBox.shrink();
                        return Text(
                          '${item['hour'] ?? ''}  •  Failed ${item['failed'] ?? 0}  •  Stalled ${item['stalled'] ?? 0}  •  Recovered ${item['recovered'] ?? 0}',
                          style: const TextStyle(color: Colors.white60, fontSize: 10),
                        );
                      }),
                      const SizedBox(height: 10),
                      const Text(
                        'Viewer reports are diagnostic only; they do not automatically disable sources.',
                        style: TextStyle(color: Colors.white38, fontSize: 10),
                      ),
                    ],
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: busy ? null : () => Navigator.pop(dialogContext),
                child: const Text('Close'),
              ),
              ElevatedButton(
                onPressed: busy
                    ? null
                    : () async {
                        if (token.text.trim().isEmpty) {
                          setDialogState(() => errorText = 'Admin API token is required.');
                          return;
                        }
                        setDialogState(() {
                          busy = true;
                          errorText = null;
                        });
                        try {
                          final data = await StreamSourceService.fetchFailureAnalytics(
                            adminToken: token.text.trim(),
                            hours: hours,
                          );
                                  setDialogState(() => report = data);
                        } catch (error) {
                          setDialogState(() => errorText = error.toString());
                        } finally {
                          setDialogState(() => busy = false);
                        }
                      },
                style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
                child: Text(busy ? 'Loading...' : 'Load Report',
                    style: const TextStyle(color: Colors.black)),
              ),
            ],
          );
        },
      ),
    );
    token.dispose();
  }

  Widget _streamField(TextEditingController controller, String hint,
      {bool obscure = false, TextInputType keyboard = TextInputType.text,
      int maxLines = 1, ValueChanged<String>? onChanged}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 9),
      child: TextField(
        controller: controller,
        obscureText: obscure,
        keyboardType: keyboard,
        maxLines: maxLines,
        onChanged: onChanged,
        style: const TextStyle(color: Colors.white, fontSize: 13),
        decoration: InputDecoration(
          hintText: hint,
          hintStyle: const TextStyle(color: Colors.white54, fontSize: 12),
          filled: true,
          fillColor: const Color(0xFF10151e),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
          contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 11),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back, color: Colors.white),
          onPressed: () => Navigator.pop(context),
        ),
        title: const Row(
          children: [
            Icon(Icons.admin_panel_settings, color: Colors.amber, size: 24),
            SizedBox(width: 8),
            Text(
              'Admin Dashboard',
              style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold, letterSpacing: 1),
            ),
          ],
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh, color: Colors.white),
            onPressed: _healthBusy ? null : _refreshServerHealth,
            tooltip: 'Refresh',
          ),
          IconButton(
            icon: const Icon(Icons.logout, color: Colors.amber),
            onPressed: _confirmLogout,
            tooltip: 'Owner Logout',
          ),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            
            // ==========================================
            // 🌟 ১. লাইভ স্ট্যাটস কার্ড
            // ==========================================
            const Text(
              'System Overview',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                _buildStatCard(
                  'API Status',
                  (_serverHealth?['status'] ?? 'Not connected').toString().toUpperCase(),
                  Icons.cloud_done,
                  _serverHealth?['status'] == 'ok' ? Colors.greenAccent : Colors.orangeAccent,
                ),
                const SizedBox(width: 12),
                _buildStatCard('Server Uptime', _serverUptime, Icons.timer, Colors.blueAccent),
              ],
            ),

            const SizedBox(height: 24),

            // ==========================================
            // 🌟 ২. সার্ভার হেলথ
            // ==========================================
            const Text(
              'Server Health Monitor',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                children: [
                  _buildServerRow('Healthy Live Sources', _streamHealth == null ? '—' : '$_healthySourceCount', Colors.greenAccent),
                  const Divider(color: Colors.white10, height: 20),
                  _buildServerRow('Unhealthy / Degraded Sources', _streamHealth == null ? '—' : '$_unhealthySourceCount', Colors.redAccent),
                  const Divider(color: Colors.white10, height: 20),
                  _buildStreamSourceHealthDetails(),
                  const Divider(color: Colors.white10, height: 20),
                  _buildChannelHealthDetails(),
                  const Divider(color: Colors.white10, height: 20),
                  _buildServerRow('Measured API Response', _serverPing == null ? '—' : '${_serverPing!.inMilliseconds}ms', Colors.amber),
                  const Divider(color: Colors.white10, height: 20),
                  _buildServerRow('Automation Bot', _serverHealth == null ? '—' : (_serverHealth!['bot_enabled'] == true ? 'Enabled' : 'Disabled'), Colors.blueAccent),
                  if (_healthCheckedAt != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 10),
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text('Last checked: ${_healthCheckedAt!.toLocal()}',
                            style: const TextStyle(color: Colors.white38, fontSize: 10)),
                      ),
                    ),
                  if (_healthError != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(_healthError!, style: const TextStyle(color: Colors.redAccent, fontSize: 11)),
                      ),
                    ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _healthBusy ? null : _connectServerHealth,
                      icon: Icon(_healthBusy ? Icons.sync : Icons.cloud_sync, color: Colors.black),
                      label: Text(_healthBusy ? 'Checking...' : (_streamAdminToken.isEmpty ? 'Connect / Check Server' : 'Refresh Server Health'),
                          style: const TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 24),

            // ==========================================
            // 🌟 ৩. Server Automation Bot
            // ==========================================
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                const Text(
                  'Server Automation Bot',
                  style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
                ),
                Switch(
                  value: isBotOnline,
                  activeColor: Colors.green,
                  onChanged: (_botControlBusy || _botStatus == null)
                      ? null
                      : _setBotEnabled,
                ),
              ],
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: isBotOnline ? Colors.blueAccent.withOpacity(0.5) : Colors.grey.withOpacity(0.3)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(Icons.smart_toy, color: isBotOnline ? Colors.blueAccent : Colors.grey),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Text(
                          _botStatus == null
                              ? 'Connect to load actual worker status'
                              : (isBotOnline ? 'Automation is enabled' : 'Automation is disabled'),
                          style: TextStyle(color: isBotOnline ? Colors.white : Colors.grey, fontSize: 13),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  _buildServerRow('Match Records', (_botStatus?['matches'] ?? '—').toString(), Colors.white70),
                  _buildServerRow('Maintenance Mode',
                      _botStatus == null ? '—' : (isMaintenanceMode ? 'Enabled' : 'Disabled'),
                      isMaintenanceMode ? Colors.orangeAccent : Colors.white70),
                  const SizedBox(height: 12),
                  _buildWorkerActivity(),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _streamAdminToken.isEmpty ? null : _showServerActivityLog,
                      icon: const Icon(Icons.receipt_long, color: Colors.amber),
                      label: const Text('View Full Server Activity Log',
                          style: TextStyle(color: Colors.amber)),
                    ),
                  ),
                  if (_botStatus == null)
                    const Text('Bot telemetry requires a valid Admin API Token and a running server.',
                        style: TextStyle(color: Colors.white38, fontSize: 10)),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showWorkerAlertDeliveryDashboard,
                      icon: const Icon(Icons.outbox, color: Colors.cyanAccent),
                      label: const Text('Worker Alert Delivery History',
                          style: TextStyle(color: Colors.cyanAccent)),
                    ),
                  ),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _healthBusy ? null : _connectServerHealth,
                      icon: const Icon(Icons.refresh, color: Colors.amber),
                      label: const Text('Refresh Worker Status',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 20),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.deepPurpleAccent.withOpacity(0.45)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Row(children: [
                    Icon(Icons.auto_awesome, color: Colors.deepPurpleAccent),
                    SizedBox(width: 8),
                    Text('AI Assistant & Owner Approval',
                        style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                  ]),
                  const SizedBox(height: 8),
                  const Text(
                    'AI পরামর্শ, অনুমোদনের অপেক্ষায় থাকা কাজ, এবং Owner confirmation পরিচালনা করুন।',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(builder: (_) => AdminAiAssistantScreen(adminToken: _streamAdminToken)),
                      ),
                      icon: const Icon(Icons.admin_panel_settings, color: Colors.black),
                      label: const Text('Open AI & Approval Dashboard',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(
                          builder: (_) => AiZeroCostControlScreen(ownerToken: _streamAdminToken),
                        ),
                      ),
                      icon: const Icon(Icons.savings, color: Colors.greenAccent),
                      label: const Text('Zero-Cost AI & Developer Access',
                          style: TextStyle(color: Colors.greenAccent, fontWeight: FontWeight.bold)),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 20),
            const Text(
              'Global Sports Source Discovery',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 10),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.deepPurpleAccent.withOpacity(0.4)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'বিভিন্ন দেশের পাবলিক M3U/M3U8 Playlist ও JSON Sports API Feed যোগ, Pause এবং Delete করুন।',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(builder: (_) => DiscoveryFeedManagerScreen(adminToken: _streamAdminToken)),
                      ),
                      icon: const Icon(Icons.travel_explore, color: Colors.black),
                      label: const Text('Manage Global Sports Feeds',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showWebSearchDiscoveryStatus,
                      icon: const Icon(Icons.travel_explore, color: Colors.cyanAccent),
                      label: const Text('Internet-wide Search Status',
                          style: TextStyle(color: Colors.cyanAccent, fontWeight: FontWeight.bold)),
                      style: OutlinedButton.styleFrom(
                        side: const BorderSide(color: Colors.cyanAccent),
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(builder: (_) => DiscoveryReviewScreen(adminToken: _streamAdminToken)),
                      ),
                      icon: const Icon(Icons.fact_check, color: Colors.amber),
                      label: const Text('Review Discovered Sources',
                          style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                      style: OutlinedButton.styleFrom(
                        side: const BorderSide(color: Colors.amber),
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 24),
            const Text(
              'Match Management',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: ElevatedButton.icon(
                    onPressed: _showAddMatchDialog,
                    icon: const Icon(Icons.add, color: Colors.black),
                    label: const Text('Add Match',
                        style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                    style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _manageMatchStreams,
                    icon: const Icon(Icons.link, color: Colors.amber),
                    label: const Text('লাইভ লিংক যোগ করুন',
                        style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                    style: OutlinedButton.styleFrom(side: const BorderSide(color: Colors.amber)),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 24),
            const Text(
              'ম্যাচের লাইভ স্ট্রিম পরিচালনা',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'ম্যাচে লাইভ চালাতে এখানে M3U8 / HLS / Direct Stream Link যোগ করুন। নতুন ম্যাচের ID নিজে থেকেই বসবে; বিকল্প লিংকও আলাদাভাবে যোগ করা যাবে।',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _manageMatchStreams,
                      icon: const Icon(Icons.playlist_add, color: Colors.black),
                      label: const Text('লাইভ লিংক যোগ / পরিচালনা করুন',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 7),
                  const Text(
                    'Admin token শুধু এই সেশনে মেমোরিতে থাকে; অ্যাপের কোডে সংরক্ষণ করা হয় না।',
                    style: TextStyle(color: Colors.white38, fontSize: 10),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 20),
            SizedBox(
              width: double.infinity,
              child: ElevatedButton.icon(
                onPressed: _showDailyReportDashboard,
                icon: const Icon(Icons.summarize, color: Colors.black),
                label: const Text('Daily Recovery Report Dashboard',
                    style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.deepPurpleAccent,
                  padding: const EdgeInsets.symmetric(vertical: 13),
                ),
              ),
            ),
            SizedBox(
              width: double.infinity,
              child: ElevatedButton.icon(
                onPressed: _showAppStability,
                icon: const Icon(Icons.health_and_safety, color: Colors.black),
                label: const Text('App Stability Monitoring',
                  style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.lightGreenAccent,
                  padding: const EdgeInsets.symmetric(vertical: 13),
                ),
              ),
            ),
            const SizedBox(height: 10),
            SizedBox(
              width: double.infinity,
              child: ElevatedButton.icon(
                onPressed: _showSecurityDashboard,
                icon: const Icon(Icons.security, color: Colors.white),
                label: const Text('Security & Emergency Lock',
                  style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.redAccent,
                  padding: const EdgeInsets.symmetric(vertical: 13),
                ),
              ),
            ),
            const SizedBox(height: 10),
            SizedBox(
              width: double.infinity,
              child: ElevatedButton.icon(
                onPressed: _showViewerAnalytics,
                icon: const Icon(Icons.people_alt, color: Colors.black),
                label: const Text('Viewer Analytics',
                  style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.cyanAccent,
                  padding: const EdgeInsets.symmetric(vertical: 13),
                ),
              ),
            ),
            const SizedBox(height: 20),
            const Text(
              'Stream Failure & Recovery Analytics',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 10),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'ম্যাচভিত্তিক Source Failure, Buffering, Recovery এবং Error Code-এর সার্ভার রিপোর্ট দেখুন।',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _showStreamFailureAnalytics,
                      icon: const Icon(Icons.analytics, color: Colors.black),
                      label: const Text('View Stream Analytics',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _showTelegramSettings,
                      icon: const Icon(Icons.send, color: Colors.black),
                      label: const Text('Telegram Bot Setup & Test',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.lightBlueAccent,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _showReliabilityAlerts,
                      icon: const Icon(Icons.notification_important, color: Colors.black),
                      label: const Text('Source Reliability Alerts & Recommendations',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.orangeAccent,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _showRecoveryPerformance,
                      icon: const Icon(Icons.monitor_heart, color: Colors.black),
                      label: const Text('Player Recovery Performance',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.cyanAccent,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 20),
            const Text(
              'Country Channel Directory',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 10),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'দেশ, ক্যাটাগরি, চ্যানেল, লোগো, M3U Import এবং Server Directory পরিচালনা করুন।',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(
                           builder: (_) => ChannelManagerScreen(
                             adminMode: true,
                             adminToken: _streamAdminToken,
                           ),
                         ),
                      ),
                      icon: const Icon(Icons.public, color: Colors.black),
                      label: const Text('Manage Country Channels',
                          style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                ],
              ),
            ),

            // ==========================================
            // 🌟 ৪. অ্যাপ সেটিংস
            // ==========================================
            const Text(
              'App Settings',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Row(
                        children: [
                          Icon(Icons.build, color: Colors.orangeAccent),
                          SizedBox(width: 10),
                          Text('Maintenance Mode', style: TextStyle(color: Colors.white, fontSize: 14)),
                        ],
                      ),
                      Switch(
                        value: isMaintenanceMode,
                        activeColor: Colors.orangeAccent,
                        onChanged: (_botControlBusy || _botStatus == null)
                            ? null
                            : _setMaintenanceMode,
                      ),
                    ],
                  ),
                  const Divider(color: Colors.white10, height: 20),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showLiveScoreProviderEditor,
                      icon: const Icon(Icons.scoreboard, color: Colors.lightGreenAccent),
                      label: const Text('Live Score Provider Configuration',
                        style: TextStyle(color: Colors.lightGreenAccent)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showMatchStatusAutomation,
                      icon: const Icon(Icons.sync_alt, color: Colors.lightBlueAccent),
                      label: const Text('Automatic Match Status Control',
                          style: TextStyle(color: Colors.lightBlueAccent)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showAppConfigEditor,
                      icon: const Icon(Icons.tune, color: Colors.amber),
                      label: const Text('Remote App Configuration',
                        style: TextStyle(color: Colors.amber)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showApiPerformance,
                      icon: const Icon(Icons.speed, color: Colors.cyanAccent),
                      label: const Text('API Performance Monitor',
                          style: TextStyle(color: Colors.cyanAccent)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showProductionReadiness,
                      icon: const Icon(Icons.fact_check, color: Colors.lightBlueAccent),
                      label: const Text('Production Readiness Audit',
                          style: TextStyle(color: Colors.lightBlueAccent)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showDatabaseBackupManager,
                      icon: const Icon(Icons.backup, color: Colors.amber),
                      label: const Text('Database Backup & Recovery',
                          style: TextStyle(color: Colors.amber)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _showAnnouncementEditor,
                      icon: const Icon(Icons.campaign, color: Colors.amber),
                      label: const Text('Manage Home Announcement',
                          style: TextStyle(color: Colors.amber)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _showPushNotificationComposer,
                      icon: const Icon(Icons.notifications_active, color: Colors.white),
                      label: const Text('Send Push Notification'),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.purpleAccent,
                        padding: const EdgeInsets.symmetric(vertical: 12),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                      ),
                    ),
                  ),
                ],
              ),
            ),
            
            const SizedBox(height: 30),
          ],
        ),
      ),
    );
  }

  // ==========================================
  // 🛠️ UI হেল্পার মেথডস
  // ==========================================
  
  Widget _buildStatCard(String title, String value, IconData icon, Color color) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: const Color(0xFF1c222d),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: color.withOpacity(0.3)),
          boxShadow: [BoxShadow(color: color.withOpacity(0.1), blurRadius: 10, spreadRadius: 1)],
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(icon, color: color, size: 28),
            const SizedBox(height: 12),
            Text(value, style: const TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.bold)),
            const SizedBox(height: 4),
            Text(title, style: const TextStyle(color: Colors.white54, fontSize: 12)),
          ],
        ),
      ),
    );
  }

  Widget _buildServerRow(String title, String value, Color color) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Text(title, style: const TextStyle(color: Colors.white70, fontSize: 13)),
        Text(value, style: TextStyle(color: color, fontSize: 14, fontWeight: FontWeight.bold)),
      ],
    );
  }


}
