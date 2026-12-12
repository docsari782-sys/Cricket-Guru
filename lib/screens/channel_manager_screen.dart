import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/match_model.dart';
import '../services/channel_service.dart';
import 'player_screen.dart';
import 'xtream_manager_screen.dart';

class ChannelManagerScreen extends StatefulWidget {
  final bool adminMode;
  final String adminToken;

  const ChannelManagerScreen({
    super.key,
    this.adminMode = false,
    this.adminToken = '',
  });

  @override
  State<ChannelManagerScreen> createState() => _ChannelManagerScreenState();
}

class _ChannelManagerScreenState extends State<ChannelManagerScreen> {
  static const _favoritesKey = 'cricket_guru_tv_channel_favorites_v1';
  final List<Map<String, String>> _channels = [];
  final Set<String> _favorites = {};
  final Set<String> _selectedChannelIds = {};
  bool _selectionMode = false;
  final Map<String, Map<String, dynamic>> _healthByChannel = {};
  bool _checkingHealth = false;
  bool _loading = true;
  bool _remoteAvailable = false;
  bool _favoritesOnly = false;
  String _search = '';
  String _country = 'All Countries';
  String _category = 'All Categories';
  String get _adminToken => widget.adminToken;
  String? _loadError;

  final _nameController = TextEditingController();
  final _countryController = TextEditingController(text: 'International');
  final _categoryController = TextEditingController(text: 'Sports');
  final _logoController = TextEditingController();
  final _urlController = TextEditingController();
  final _backupUrlsController = TextEditingController();
  final _userAgentController = TextEditingController();
  final _refererController = TextEditingController();
  final _originController = TextEditingController();
  final _acceptController = TextEditingController();
  String _selectedStreamType = 'auto';
  final _sourceHeadersController = TextEditingController();
  final _idController = TextEditingController();
  final _playlistController = TextEditingController();
  final _searchController = TextEditingController();

  @override
  void initState() {
    super.initState();
    _loadChannels();
  }

  @override
  void dispose() {
    for (final controller in [
      _nameController, _countryController, _categoryController,
      _logoController, _urlController, _backupUrlsController, _userAgentController,
      _refererController, _originController, _acceptController, _sourceHeadersController, _idController,
      _playlistController, _searchController,
    ]) {
      controller.dispose();
    }
    super.dispose();
  }

  String _channelId(Map<String, String> channel) =>
      channel['id'] ?? channel['url'] ?? channel['name'] ?? '';

  String _makeChannelId(String name) {
    final slug = name.toLowerCase().trim()
        .replaceAll(RegExp(r'[^a-z0-9]+'), '-')
        .replaceAll(RegExp(r'^-+|-+$'), '');
    final base = slug.isEmpty ? 'channel' : slug;
    final existing = _channels.map((item) => item['id']).toSet();
    var candidate = 'channel-' + base;
    var suffix = 2;
    while (existing.contains(candidate)) {
      candidate = 'channel-' + base + '-' + suffix.toString();
      suffix++;
    }
    return candidate;
  }

  Map<String, String> _normalize(Map item) => {
    'id': (item['channel_id'] ?? item['id'] ?? 'local-${(item['name'] ?? 'channel').toString().toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}').toString(),
    'name': (item['name'] ?? '').toString(),
    'country': (item['country'] ?? 'International').toString(),
    'category': (item['category'] ?? 'Other').toString(),
    'logo': (item['logo_url'] ?? item['logo'] ?? '').toString(),
    'url': (item['stream_url'] ?? item['url'] ?? '').toString(),
    'stream_type': (item['stream_type'] ?? 'auto').toString(),
    'backup_urls': item['backup_urls'] is List ? (item['backup_urls'] as List).whereType<String>().join('\n') : (item['backup_urls'] ?? '').toString(),
    'user_agent': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['User-Agent'] ?? item['user_agent'] ?? '').toString(),
    'referer': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Referer'] ?? item['referer'] ?? '').toString(),
    'origin': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Origin'] ?? item['origin'] ?? '').toString(),
    'accept': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Accept'] ?? item['accept'] ?? '').toString(),
    'source_headers': item['source_headers'] is Map ? jsonEncode(item['source_headers']) : (item['source_headers'] ?? '{}').toString(),
  };

  Future<void> _loadChannels() async {
    final prefs = await SharedPreferences.getInstance();
    _favorites.addAll(prefs.getStringList(_favoritesKey) ?? const []);
    if (!ChannelService.isConfigured) {
      if (mounted) setState(() {
        _loading = false;
        _loadError = 'Channel service is not configured. The channel directory is unavailable.';
      });
      return;
    }
    try {
      final List<Map<String, dynamic>> remote;
      if (widget.adminMode) {
        final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
        remote = (data['channels'] as List? ?? const [])
            .whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
      } else {
        remote = await ChannelService.fetchChannels();
      }
      if (!mounted) return;
      setState(() {
        _channels..clear()..addAll(remote.map(_normalize));
        _remoteAvailable = true;
        _loadError = null;
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loadError = error.toString().replaceFirst('Exception: ', '');
        _remoteAvailable = false;
        _loading = false;
      });
    }
  }

  Future<void> _refreshRemote() async {
    if (!ChannelService.isConfigured) {
      _message('Server connection is unavailable.');
      return;
    }
    setState(() { _loading = true; _loadError = null; });
    try {
      final List<Map<String, dynamic>> remote;
      if (widget.adminMode) {
        final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
        remote = (data['channels'] as List? ?? const [])
            .whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
      } else {
        remote = await ChannelService.fetchChannels();
      }
      if (!mounted) return;
      setState(() {
        _channels..clear()..addAll(remote.map(_normalize));
        _remoteAvailable = true;
        _loadError = null;
      });
      _message('${remote.length} channels synced from server.');
    } catch (error) {
      if (mounted) setState(() => _loadError = error.toString());
      _message('Server sync failed: $error');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _loadChannelHealth({bool showMessage = false}) async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) return;
    try {
      final report = await ChannelService.adminRequest(
        token: _adminToken,
        action: 'healthList',
      );
      final rows = (report['channels'] as List? ?? const []).whereType<Map>();
      if (!mounted) return;
      setState(() {
        _healthByChannel
          ..clear()
          ..addEntries(rows.map((row) => MapEntry(
            (row['channel_id'] ?? '').toString(),
            Map<String, dynamic>.from(row),
          )));
      });
      if (showMessage) _message('Stream health information updated.');
    } catch (error) {
      if (showMessage) _message('Unable to load stream health: $error');
    }
  }

  Future<void> _showChannelHealth(Map<String, String> channel) async {
    final id = _channelId(channel);
    if (!_healthByChannel.containsKey(id)) {
      await _loadChannelHealth();
    }
    final report = _healthByChannel[id] ?? const <String, dynamic>{};
    final sources = (report['sources'] as List? ?? const []).whereType<Map>().toList();
    final allEvents = (report['recent_events'] as List? ?? const []);
    final events = allEvents.whereType<Map>()
        .where((event) => event['channel_id'] == id).take(30).toList();
    if (!mounted) return;
    showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: Text('${channel['name'] ?? 'Channel'} • Source Health',
            style: const TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (sources.isEmpty)
                  const Text('No health check data yet.', style: TextStyle(color: Colors.white70)),
                for (final raw in sources) ...[
                  Builder(builder: (_) {
                    final source = Map<String, dynamic>.from(raw);
                    final state = (source['health'] ?? 'pending').toString();
                    final failures = (source['consecutive_failures'] as num?)?.toInt() ?? 0;
                    final checked = (source['checked_at'] ?? 'Not checked').toString();
                    final reason = (source['last_error'] ?? '').toString();
                    final url = (source['stream_url'] ?? '').toString();
                    final color = state == 'healthy' ? Colors.greenAccent :
                        state == 'unhealthy' ? Colors.redAccent :
                        state == 'degraded' ? Colors.orangeAccent : Colors.white54;
                    return Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text('${source['source_type'] ?? 'source'} • ${state.toUpperCase()}',
                              style: TextStyle(color: color, fontWeight: FontWeight.bold)),
                          SelectableText(url, style: const TextStyle(color: Colors.white70, fontSize: 11)),
                          Text('Failures: $failures • Last checked: $checked',
                              style: const TextStyle(color: Colors.white54, fontSize: 11)),
                          if (reason.isNotEmpty)
                            Text('Last failure: $reason',
                                style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
                          const Divider(color: Colors.white12),
                        ],
                      ),
                    );
                  }),
                ],
                const Text('Recent source changes / recoveries',
                    style: TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold)),
                const SizedBox(height: 6),
                if (events.isEmpty)
                  const Text('No status transitions recorded yet.',
                      style: TextStyle(color: Colors.white54, fontSize: 11)),
                for (final raw in events) ...[
                  Builder(builder: (_) {
                    final event = Map<String, dynamic>.from(raw);
                    return Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text('${event['event']} • ${event['health']}',
                            style: const TextStyle(color: Colors.white, fontSize: 12)),
                        Text('${event['created_at']}',
                            style: const TextStyle(color: Colors.white54, fontSize: 10)),
                        if ((event['reason'] ?? '').toString().isNotEmpty)
                          Text('Reason: ${event['reason']}',
                              style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
                        Text((event['stream_url'] ?? '').toString(),
                            maxLines: 2, overflow: TextOverflow.ellipsis,
                            style: const TextStyle(color: Colors.white38, fontSize: 10)),
                      ]),
                    );
                  }),
                ],
              ],
            ),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () async {
              Navigator.pop(dialogContext);
              await _loadChannelHealth(showMessage: true);
            },
            child: const Text('Refresh'),
          ),
          TextButton(onPressed: () => Navigator.pop(dialogContext),
              child: const Text('Close')),
        ],
      ),
    );
  }

  Future<void> _runChannelHealthCheck() async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('Admin session or server connection is unavailable. Please sign in again.');
      return;
    }
    setState(() => _checkingHealth = true);
    try {
      final result = await ChannelService.adminRequest(
        token: _adminToken,
        action: 'healthCheck',
      );
      await _loadChannelHealth();
      if (mounted) {
        _message('Checked ${result['checked'] ?? 0} feeds • Healthy ${result['healthy'] ?? 0} • Degraded ${result['degraded'] ?? 0} • Unhealthy ${result['unhealthy'] ?? 0}');
      }
    } catch (error) {
      _message('Unable to check streams: $error');
    } finally {
      if (mounted) setState(() => _checkingHealth = false);
    }
  }

  Future<void> _saveFavorites() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setStringList(_favoritesKey, _favorites.toList());
  }

  Map<String, Map<String, String>> _parseSourceHeaders(String raw) {
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return const {};
      return {
        for (final entry in decoded.entries)
          if (entry.key is String && entry.value is Map)
            entry.key as String: Map<String, String>.from(entry.value as Map),
      };
    } catch (_) {
      return const {};
    }
  }

  void _message(String value) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(value)));
  }

  Future<void> _showChannelForm({int? editIndex}) async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('Admin session or server connection is unavailable. Please sign in again.');
      return;
    }
    final old = editIndex == null ? null : _channels[editIndex];
    _idController.text = old?['id'] ?? '';
    _nameController.text = old?['name'] ?? '';
    _countryController.text = old?['country'] ?? 'International';
    _categoryController.text = old?['category'] ?? 'Sports';
    _logoController.text = old?['logo'] ?? '';
    _urlController.text = old?['url'] ?? '';
    _backupUrlsController.text = old?['backup_urls'] ?? '';
    _userAgentController.text = old?['user_agent'] ?? '';
    _refererController.text = old?['referer'] ?? '';
    _originController.text = old?['origin'] ?? '';
    _acceptController.text = old?['accept'] ?? '';
    _selectedStreamType = old?['stream_type'] ?? _detectStreamType(old?['url'] ?? '');
    if (!{'auto', 'hls', 'dash', 'mp4'}.contains(_selectedStreamType)) _selectedStreamType = 'auto';
    _sourceHeadersController.text = old?['source_headers'] ?? '{}';

    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(old == null ? 'নতুন চ্যানেল যোগ করুন' : 'চ্যানেল সম্পাদনা',
            style: const TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              _field(_nameController, 'চ্যানেলের নাম *'),
              _field(_countryController, 'দেশ'),
              _field(_categoryController, 'ক্যাটাগরি'),
              _field(_urlController, 'Network Stream URL (HTTP/S, RTSP, RTMP, SRT, UDP/RTP) *'),
              DropdownButtonFormField<String>(
                value: _selectedStreamType,
                dropdownColor: const Color(0xFF1c222d),
                decoration: const InputDecoration(
                  labelText: 'ভিডিও ফরম্যাট',
                  labelStyle: TextStyle(color: Colors.white60),
                ),
                items: const [
                  DropdownMenuItem(value: 'auto', child: Text('Auto detect')),
                  DropdownMenuItem(value: 'hls', child: Text('HLS / M3U8')),
                  DropdownMenuItem(value: 'dash', child: Text('DASH / MPD')),
                  DropdownMenuItem(value: 'mp4', child: Text('MP4')),
                ],
                onChanged: (value) {
                  if (value != null) _selectedStreamType = value;
                },
              ),
              const SizedBox(height: 10),
              const Align(
                alignment: Alignment.centerLeft,
                child: Padding(
                  padding: EdgeInsets.only(top: 2, bottom: 8),
                  child: Text(
                    'সরাসরি Network Stream URL পেস্ট করুন। HTTP/S, HLS, DASH, MP4, RTSP, RTMP, SRT, UDP/RTP সমর্থিত ইঞ্জিন অনুযায়ী চালানো হবে।',
                    style: TextStyle(color: Colors.white54, fontSize: 11),
                  ),
                ),
              ),
              const Align(
                alignment: Alignment.centerLeft,
                child: Padding(
                  padding: EdgeInsets.only(top: 2, bottom: 8),
                  child: Text(
                    'এখানে একটি চ্যানেলের সরাসরি প্লে-লিংক দিন।',
                    style: TextStyle(color: Colors.white54, fontSize: 11),
                  ),
                ),
              ),
              _field(_logoController, 'চ্যানেলের লোগো লিংক (ঐচ্ছিক)'),
              Theme(
                data: Theme.of(dialogContext).copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  title: const Text('Backup ও Connection Settings (ঐচ্ছিক)',
                      style: TextStyle(color: Colors.white70, fontSize: 13)),
                  children: [
                    _field(_backupUrlsController, 'Backup ভিডিও লিংক (প্রতি লাইনে একটি)'),
                    const Align(
                      alignment: Alignment.centerLeft,
                      child: Padding(
                        padding: EdgeInsets.only(bottom: 8),
                        child: Text('প্রধান লিংক কাজ না করলে Player Backup লিংক চেষ্টা করবে।',
                            style: TextStyle(color: Colors.white54, fontSize: 11)),
                      ),
                    ),
                    _field(_userAgentController, 'User-Agent (Provider চাইলে)'),
                    _field(_refererController, 'Referer (Provider চাইলে)'),
                    _field(_originController, 'Origin (Provider চাইলে)'),
                    _field(_acceptController, 'Accept Header (ঐচ্ছিক)'),
                    const Align(
                      alignment: Alignment.centerLeft,
                      child: Padding(
                        padding: EdgeInsets.only(bottom: 8),
                        child: Text(
                          'Provider-এর নির্দেশনা থাকলেই এই তথ্য দিন। সাধারণ M3U8 লিংকের জন্য খালি রাখুন।',
                          style: TextStyle(color: Colors.white54, fontSize: 11),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const Text('সংরক্ষণ করলে চ্যানেল Viewer App-এ দেখা যাবে।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('বাতিল')),
          ElevatedButton(
            onPressed: () {
              if (_nameController.text.trim().isEmpty ||
                  _urlController.text.trim().isEmpty) return;
              Navigator.pop(dialogContext, true);
            },
            child: const Text('Save'),
          ),
        ],
      ),
    );

    if (result != true) return;
    final channel = <String, String>{
      'id': old?['id'] ?? _makeChannelId(_nameController.text),
      'name': _nameController.text.trim(),
      'country': _countryController.text.trim().isEmpty ? 'International' : _countryController.text.trim(),
      'category': _categoryController.text.trim().isEmpty ? 'Other' : _categoryController.text.trim(),
      'logo': _logoController.text.trim(),
      'url': _urlController.text.trim(),
      'backup_urls': _backupUrlsController.text.split(RegExp(r'\r?\n')).map((value) => value.trim()).where((value) => value.isNotEmpty).take(9).join('\n'),
      'user_agent': _userAgentController.text.trim(),
      'referer': _refererController.text.trim(),
      'origin': _originController.text.trim(),
      'accept': _acceptController.text.trim(),
      'source_headers': _sourceHeadersController.text.trim().isEmpty ? '{}' : _sourceHeadersController.text.trim(),
      'stream_type': _selectedStreamType == 'auto' ? _detectStreamType(_urlController.text.trim()) : _selectedStreamType,
    };
    if (!_isSupportedStreamUrl(channel['url'] ?? '')) {
      _message('Enter a valid supported Network Stream URL. Embedded credentials are not accepted.');
      return;
    }
    final invalidBackup = (channel['backup_urls'] ?? '').split('\n')
        .where((value) => value.trim().isNotEmpty)
        .any((value) => !_isSupportedStreamUrl(value));
    if (invalidBackup) {
      _message('Every backup must use a supported Network Stream protocol.');
      return;
    }
    Map<String, dynamic> sourceHeaders;
    try {
      final decodedHeaders = jsonDecode(channel['source_headers'] ?? '{}');
      if (decodedHeaders is! Map) throw const FormatException('Expected a JSON object');
      sourceHeaders = Map<String, dynamic>.from(decodedHeaders);
    } catch (error) {
      _message('Per-source headers JSON is invalid: $error');
      return;
    }
    try {
      await ChannelService.adminRequest(
        token: _adminToken,
        action: 'save',
        channel: {
          'channel_id': channel['id'], 'name': channel['name'],
          'country': channel['country'], 'category': channel['category'],
          'logo_url': channel['logo'], 'stream_url': channel['url'],
          'backup_urls': (channel['backup_urls'] ?? '').split('\n').where((value) => value.isNotEmpty).toList(),
          'http_headers': {
            if ((channel['user_agent'] ?? '').isNotEmpty) 'User-Agent': channel['user_agent'],
            if ((channel['referer'] ?? '').isNotEmpty) 'Referer': channel['referer'],
            if ((channel['origin'] ?? '').isNotEmpty) 'Origin': channel['origin'],
            if ((channel['accept'] ?? '').isNotEmpty) 'Accept': channel['accept'],
          },
          'source_headers': sourceHeaders,
          'stream_type': channel['stream_type'],
          'enabled': true,
        },
      );
      final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
      final items = (data['channels'] as List? ?? const []);
      if (!mounted) return;
      setState(() => _channels..clear()..addAll(items.whereType<Map>().map(_normalize)));
      _message('Channel saved. It will appear in the Viewer app.');
    } catch (error) {
      _message('Unable to save channel: $error');
    }
  }

  bool _isSupportedStreamUrl(String rawUrl) {
    final uri = Uri.tryParse(rawUrl.trim());
    return uri != null &&
        uri.hasAuthority &&
        uri.host.isNotEmpty &&
        uri.userInfo.isEmpty &&
        const {'http', 'https', 'rtsp', 'rtmp', 'rtmps', 'srt', 'udp', 'rtp'}
            .contains(uri.scheme.toLowerCase());
  }

  String _detectStreamType(String rawUrl) {
    final path = Uri.tryParse(rawUrl)?.path.toLowerCase() ?? rawUrl.toLowerCase();
    if (path.endsWith('.mpd')) return 'dash';
    if (path.endsWith('.m3u8')) return 'hls';
    if (path.endsWith('.mp4') || path.endsWith('.m4v')) return 'mp4';
    // .m3u is a playlist container, not a player stream type. Import it
    // through the M3U importer; individual channel URLs are detected separately.
    return 'auto';
  }

  Widget _field(TextEditingController controller, String label) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: TextField(
        controller: controller,
        style: const TextStyle(color: Colors.white),
        decoration: InputDecoration(
          labelText: label,
          labelStyle: const TextStyle(color: Colors.white60),
          enabledBorder: const OutlineInputBorder(borderSide: BorderSide(color: Colors.white24)),
          focusedBorder: const OutlineInputBorder(borderSide: BorderSide(color: Color(0xFFff6b00))),
        ),
      ),
    );
  }

  Future<void> _importM3u() async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('An Admin account and server connection are required to import M3U.');
      return;
    }
    _playlistController.clear();
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Import M3U playlist', style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'Paste a playlist URL or M3U text. Imported channels will appear in the directory.',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: _playlistController,
                maxLines: 5,
                minLines: 3,
                autocorrect: false,
                style: const TextStyle(color: Colors.white, fontSize: 12),
                decoration: const InputDecoration(
                  hintText: 'https://example.com/get.php?...\nor a playlist beginning with #EXTM3U',
                  hintStyle: TextStyle(color: Colors.white38),
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              const Text(
                'To watch: import the playlist, then tap a channel in the directory.',
                style: TextStyle(color: Colors.orangeAccent, fontSize: 11),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Load playlist')),
        ],
      ),
    );
    if (result != true) return;

    var playlistText = _playlistController.text.trim();
    Uri? playlistUri;
    if (playlistText.startsWith('https://') || playlistText.startsWith('http://')) {
      playlistUri = Uri.tryParse(playlistText);
      if (playlistUri == null || !{'http', 'https'}.contains(playlistUri.scheme.toLowerCase()) || playlistUri.host.isEmpty) {
        _message('The M3U playlist URL is invalid.');
        return;
      }
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
      try {
        final request = await client.getUrl(playlistUri).timeout(const Duration(seconds: 12));
        request.headers.set(HttpHeaders.acceptHeader, 'application/vnd.apple.mpegurl, audio/x-mpegurl, */*');
        final response = await request.close().timeout(const Duration(seconds: 25));
        if (response.statusCode < 200 || response.statusCode >= 300) {
          _message('Playlist request failed (HTTP ${response.statusCode}).');
          return;
        }
        playlistText = await response.transform(utf8.decoder).join();
      } catch (error) {
        _message('Unable to load playlist: $error');
        return;
      } finally {
        client.close(force: true);
      }
    }
    if (!playlistText.trimLeft().startsWith('#EXTM3U')) {
      _message('This is not an M3U playlist. Enter a valid provider playlist URL.');
      return;
    }

    final imported = <Map<String, String>>[];
    final usedIds = _channels.map((item) => item['id'] ?? '').where((id) => id.isNotEmpty).toSet();
    final existingUrls = _channels.map((item) => item['url'] ?? '').where((url) => url.isNotEmpty).toSet();
    String? name;
    String category = 'Other';
    String logo = '';
    String country = 'International';
    String attribute(String key, String line) =>
        RegExp('$key="([^"]*)"', caseSensitive: false).firstMatch(line)?.group(1) ?? '';

    for (final rawLine in playlistText.split(RegExp(r'\r?\n'))) {
      final line = rawLine.trim();
      if (line.isEmpty) continue;
      if (line.startsWith('#EXTINF')) {
        final comma = line.lastIndexOf(',');
        name = attribute('tvg-name', line);
        if (name.isEmpty) name = comma >= 0 ? line.substring(comma + 1).trim() : '';
        if (name.isEmpty) name = 'Unnamed Channel';
        category = attribute('group-title', line).isNotEmpty ? attribute('group-title', line) : 'Other';
        logo = attribute('tvg-logo', line);
        country = attribute('tvg-country', line).isNotEmpty ? attribute('tvg-country', line) : 'International';
        continue;
      }
      if (line.startsWith('#')) continue;
      final feedUri = playlistUri == null ? Uri.tryParse(line) : playlistUri.resolve(line);
      if (feedUri == null || !{'http', 'https'}.contains(feedUri.scheme.toLowerCase()) || feedUri.host.isEmpty) {
        continue;
      }
      final feedUrl = feedUri.toString();
      if (!existingUrls.add(feedUrl)) {
        name = null; category = 'Other'; logo = ''; country = 'International';
        continue;
      }
      final channelName = name?.trim().isNotEmpty == true ? name!.trim() : 'Unnamed Channel';
      final baseId = _makeChannelId(channelName);
      var channelId = baseId;
      var suffix = 2;
      while (!usedIds.add(channelId)) {
        channelId = '$baseId-$suffix';
        suffix++;
      }
      final path = feedUri.path.toLowerCase();
      imported.add({
        'id': channelId,
        'name': channelName,
        'country': country,
        'category': category,
        'logo': logo,
        'url': feedUrl,
        'stream_type': path.endsWith('.mpd') ? 'dash' : path.endsWith('.m3u8') ? 'hls' : 'auto',
      });
      name = null; category = 'Other'; logo = ''; country = 'International';
    }

    if (imported.isEmpty) {
      _message('No new channels found. The playlist is empty or all channels already exist.');
      return;
    }
    final preview = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Confirm import', style: TextStyle(color: Colors.white)),
        content: Text(
          '${imported.length} new channels found.\n\n${imported.take(6).map((item) => '• ${item['name']}').join('\n')}${imported.length > 6 ? '\n…and ${imported.length - 6} more' : ''}\n\nAdd these channels to Cricket Guru?',
          style: const TextStyle(color: Colors.white70),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Import channels')),
        ],
      ),
    );
    if (preview != true) return;

    try {
      _message('Importing ${imported.length} channels…');
      final payload = imported.map((channel) => <String, dynamic>{
        'channel_id': channel['id'], 'name': channel['name'],
        'country': channel['country'], 'category': channel['category'],
        'logo_url': channel['logo'], 'stream_url': channel['url'],
        'stream_type': channel['stream_type'], 'enabled': true,
      }).toList();
      // The server accepts at most 500 channels per import request.
      for (var start = 0; start < payload.length; start += 500) {
        await ChannelService.adminRequest(token: _adminToken, action: 'import',
          channels: payload.skip(start).take(500).toList());
      }
      final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
      final items = (data['channels'] as List? ?? const []);
      if (!mounted) return;
      setState(() => _channels..clear()..addAll(items.whereType<Map>().map(_normalize)));
      _message('${imported.length} channels imported. Tap a channel to start live playback.');
    } catch (error) {
      _message('Unable to import channels: $error');
    }
  }

  Future<void> _bulkManageChannels(String action) async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('Admin login and server connection are required.');
      return;
    }
    final ids = _selectedChannelIds.toList();
    if (ids.isEmpty) return;
    final verb = action == 'delete' ? 'delete' : action == 'enable' ? 'enable' : 'disable';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: Text('${ids.length}টি চ্যানেল $verb করবেন?', style: const TextStyle(color: Colors.white)),
        content: Text(action == 'delete' ? 'নির্বাচিত চ্যানেলগুলো স্থায়ীভাবে মুছে যাবে।'
          : 'নির্বাচিত সব চ্যানেল একসঙ্গে ${verb == 'enable' ? 'চালু' : 'বন্ধ'} হবে।',
          style: const TextStyle(color: Colors.white70)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: Text(verb)),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      for (var start = 0; start < ids.length; start += 500) {
        await ChannelService.adminRequest(token: _adminToken, action: 'bulk',
          channelIds: ids.skip(start).take(500).toList(), bulkAction: action);
      }
      if (!mounted) return;
      setState(() { _selectedChannelIds.clear(); _selectionMode = false; });
      await _refreshRemote();
      _message('${ids.length}টি চ্যানেলের কাজ সম্পন্ন হয়েছে।');
    } catch (error) {
      _message('Bulk channel update failed: $error');
    }
  }

  Future<void> _deleteChannel(int index) async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('Owner login and server connection are required to delete channels.');
      return;
    }
    final channel = _channels[index];
    try {
      await ChannelService.adminRequest(token: _adminToken, action: 'delete', channelId: channel['id']);
      final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
      final items = (data['channels'] as List? ?? const []);
      if (!mounted) return;
      setState(() => _channels..clear()..addAll(items.whereType<Map>().map(_normalize)));
    } catch (error) {
      _message('Server delete failed: $error');
    }
  }

  Future<void> _toggleFavorite(Map<String, String> channel) async {
    final id = _channelId(channel);
    setState(() {
      if (!_favorites.add(id)) _favorites.remove(id);
    });
    await _saveFavorites();
  }

  List<Map<String, String>> get _visibleChannels {
    return _channels.where((channel) {
      final matchesCountry = _country == 'All Countries' || channel['country'] == _country;
      final matchesCategory = _category == 'All Categories' || channel['category'] == _category;
      final query = _search.toLowerCase();
      final matchesSearch = query.isEmpty ||
          (channel['name'] ?? '').toLowerCase().contains(query) ||
          (channel['country'] ?? '').toLowerCase().contains(query) ||
          (channel['category'] ?? '').toLowerCase().contains(query);
      final matchesFavorite = !_favoritesOnly || _favorites.contains(_channelId(channel));
      return matchesCountry && matchesCategory && matchesSearch && matchesFavorite;
    }).toList();
  }

  void _playChannel(Map<String, String> channel) {
    final rawUrl = channel['url'] ?? '';
    final playbackUrl = rawUrl.startsWith('/')
        ? ChannelService.resolveServerUrl(rawUrl)
        : rawUrl;
    final uri = Uri.tryParse(playbackUrl);
    if (uri == null || !{'http', 'https'}.contains(uri.scheme) || uri.host.isEmpty) {
      _message('Enter a valid live stream URL (http:// or https://).');
      return;
    }
    Navigator.push(context, MaterialPageRoute(builder: (_) => PlayerScreen(
      match: MatchModel(
        id: 'channel-${channel['id']}',
        title: channel['name'] ?? 'Live Channel',
        team1: channel['country'] ?? 'Channel',
        team2: channel['category'] ?? 'Live TV',
        isLive: true,
        time: 'LIVE',
        streamUrl: playbackUrl,
        backupStreamUrls: (channel['backup_urls'] ?? '').split('\n').where((value) => value.trim().isNotEmpty).toList(),
        httpHeaders: {
          if ((channel['user_agent'] ?? '').isNotEmpty) 'User-Agent': channel['user_agent']!,
          if ((channel['referer'] ?? '').isNotEmpty) 'Referer': channel['referer']!,
          if ((channel['origin'] ?? '').isNotEmpty) 'Origin': channel['origin']!,
          if ((channel['accept'] ?? '').isNotEmpty) 'Accept': channel['accept']!,
        },
        sourceHeaders: _parseSourceHeaders(channel['source_headers'] ?? '{}'),
        sport: 'Channel',
      ),
    )));
  }

  String _countryFlag(String country) {
    const flags = <String, String>{
      'bangladesh':'🇧🇩','india':'🇮🇳','pakistan':'🇵🇰','sri lanka':'🇱🇰',
      'nepal':'🇳🇵','afghanistan':'🇦🇫','united arab emirates':'🇦🇪','uae':'🇦🇪',
      'qatar':'🇶🇦','saudi arabia':'🇸🇦','united kingdom':'🇬🇧','uk':'🇬🇧',
      'united states':'🇺🇸','usa':'🇺🇸','canada':'🇨🇦','australia':'🇦🇺',
      'new zealand':'🇳🇿','south africa':'🇿🇦','west indies':'🏝️','ireland':'🇮🇪',
      'zimbabwe':'🇿🇼','kenya':'🇰🇪','hong kong':'🇭🇰','singapore':'🇸🇬',
      'malaysia':'🇲🇾','indonesia':'🇮🇩','japan':'🇯🇵','south korea':'🇰🇷',
      'china':'🇨🇳','turkey':'🇹🇷','france':'🇫🇷','germany':'🇩🇪',
      'italy':'🇮🇹','spain':'🇪🇸','brazil':'🇧🇷','argentina':'🇦🇷',
    };
    return flags[country.trim().toLowerCase()] ?? '🌍';
  }

  Widget _buildChannelTile(Map<String, String> channel) {
    final id = _channelId(channel);
    final favorite = _favorites.contains(id);
    final logo = (channel['logo'] ?? '').trim();
    final category = (channel['category'] ?? 'General').trim();
    return Card(
      color: const Color(0xFF1c222d), elevation: 0,
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14), side: const BorderSide(color: Colors.white10)),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => _selectionMode
            ? setState(() {
                if (!_selectedChannelIds.add(id)) _selectedChannelIds.remove(id);
              })
            : _playChannel(channel),
        child: Padding(padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
          child: Row(children: [
            Container(width: 54, height: 54, padding: const EdgeInsets.all(7),
              decoration: BoxDecoration(color: const Color(0xFF101722), borderRadius: BorderRadius.circular(11)),
              child: logo.isNotEmpty
                ? Image.network(logo, fit: BoxFit.contain,
                    errorBuilder: (_, __, ___) => const Icon(Icons.live_tv_rounded, color: Color(0xFFff6b00), size: 28))
                : const Icon(Icons.live_tv_rounded, color: Color(0xFFff6b00), size: 28)),
            const SizedBox(width: 13),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(channel['name'] ?? 'Live Channel', maxLines: 1, overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Colors.white, fontSize: 14, fontWeight: FontWeight.w700)),
              const SizedBox(height: 5),
              Text(category.isEmpty ? 'General' : category, maxLines: 1, overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Colors.white54, fontSize: 11)),
              const SizedBox(height: 7),
              const Row(children: [
                Icon(Icons.play_circle_outline, color: Colors.greenAccent, size: 13),
                SizedBox(width: 4),
                Text('Tap to watch', style: TextStyle(color: Colors.white38, fontSize: 10)),
              ]),
            ])),
            IconButton(tooltip: favorite ? 'Remove from favorites' : 'Add to favorites',
              onPressed: () => _toggleFavorite(channel),
              icon: Icon(favorite ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                color: favorite ? Colors.redAccent : Colors.white38, size: 21)),
            if (widget.adminMode && _selectionMode)
              Checkbox(value: _selectedChannelIds.contains(id),
                activeColor: const Color(0xFFff6b00),
                onChanged: (checked) => setState(() {
                  if (checked == true) { _selectedChannelIds.add(id); }
                  else { _selectedChannelIds.remove(id); }
                })),
            if (widget.adminMode) ...[
              IconButton(tooltip: 'Source health', onPressed: () => _showChannelHealth(channel),
                icon: const Icon(Icons.monitor_heart_outlined, color: Colors.lightBlueAccent)),
              PopupMenuButton<String>(
                iconColor: Colors.white54,
                onSelected: (value) {
                  final index = _channels.indexOf(channel);
                  if (value == 'edit') _showChannelForm(editIndex: index);
                  if (value == 'delete') _deleteChannel(index);
                },
                itemBuilder: (_) => const [
                  PopupMenuItem(value: 'edit', child: Text('Edit channel')),
                  PopupMenuItem(value: 'delete', child: Text('Delete channel')),
                ]),
            ],
            const Icon(Icons.play_circle_fill_rounded, color: Color(0xFFff6b00), size: 27),
          ])),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final countryValues = _channels.map((e) => (e['country'] ?? 'Other').trim()).where((v) => v.isNotEmpty).toSet().toList()
      ..sort((a, b) => a.toLowerCase().compareTo(b.toLowerCase()));
    final categoryValues = _channels.map((e) => (e['category'] ?? 'Other').trim()).where((v) => v.isNotEmpty).toSet().toList()
      ..sort((a, b) => a.toLowerCase().compareTo(b.toLowerCase()));
    final countries = ['All Countries', ...countryValues];
    final categories = ['All Categories', ...categoryValues];
    final visible = _visibleChannels;
    final grouped = <String, List<Map<String, String>>>{};
    for (final channel in visible) {
      final country = (channel['country'] ?? 'Other').trim();
      grouped.putIfAbsent(country.isEmpty ? 'Other' : country, () => []).add(channel);
    }
    final countryNames = grouped.keys.toList()..sort((a, b) => a.toLowerCase().compareTo(b.toLowerCase()));
    for (final items in grouped.values) {
      items.sort((a, b) => (a['name'] ?? '').toLowerCase().compareTo((b['name'] ?? '').toLowerCase()));
    }

    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF101722), elevation: 0, titleSpacing: 18,
        title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(widget.adminMode ? 'চ্যানেল ম্যানেজমেন্ট' : 'Live Channels',
            style: const TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w800)),
          const Text('INTERNATIONAL TV DIRECTORY',
            style: TextStyle(color: Colors.white38, fontSize: 9, letterSpacing: 1.3)),
        ]),
        actions: [
          if (widget.adminMode) IconButton(tooltip: 'Xtream Codes যুক্ত করুন',
            onPressed: () async {
              await Navigator.push(context, MaterialPageRoute(
                builder: (_) => XtreamManagerScreen(adminToken: _adminToken),
              ));
              if (mounted) await _refreshRemote();
            },
            icon: const Icon(Icons.cloud_sync_rounded, color: Colors.orangeAccent)),
          IconButton(tooltip: 'Refresh channels', onPressed: _loading ? null : _refreshRemote,
            icon: const Icon(Icons.refresh_rounded, color: Colors.white)),
          const SizedBox(width: 4),
        ],
      ),
      floatingActionButton: widget.adminMode ? FloatingActionButton.extended(
        backgroundColor: const Color(0xFFff6b00), foregroundColor: Colors.white,
        onPressed: () => _showChannelForm(), icon: const Icon(Icons.add_rounded), label: const Text('চ্যানেল যোগ করুন'),
      ) : null,
      body: _loading ? const Center(child: CircularProgressIndicator(color: Color(0xFFff6b00))) : Column(children: [
        Container(
          width: double.infinity, margin: const EdgeInsets.fromLTRB(12, 12, 12, 8), padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            gradient: const LinearGradient(begin: Alignment.topLeft, end: Alignment.bottomRight,
              colors: [Color(0xFF202b3b), Color(0xFF151d29)]),
            borderRadius: BorderRadius.circular(18), border: Border.all(color: Colors.white10)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              const Icon(Icons.public_rounded, color: Color(0xFFff8a36), size: 22),
              const SizedBox(width: 8),
              Expanded(child: Text(_channels.length.toString() + ' Channels  •  ' + countryValues.length.toString() + ' Countries',
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: 14))),
              Icon(_remoteAvailable ? Icons.cloud_done_rounded : Icons.cloud_off_rounded,
                color: _remoteAvailable ? Colors.greenAccent : Colors.orangeAccent, size: 18),
            ]),
            const SizedBox(height: 5),
            Text(_remoteAvailable ? 'Browse live TV from around the world' : 'Channel service is currently unavailable',
              style: const TextStyle(color: Colors.white54, fontSize: 11)),
            if (_loadError != null) Padding(padding: const EdgeInsets.only(top: 6),
              child: Text(_loadError!, style: const TextStyle(color: Colors.orangeAccent, fontSize: 11))),
            const SizedBox(height: 13),
            TextField(
              controller: _searchController, onChanged: (v) => setState(() => _search = v.trim()),
              style: const TextStyle(color: Colors.white, fontSize: 13),
              decoration: InputDecoration(
                prefixIcon: const Icon(Icons.search_rounded, color: Colors.white54),
                hintText: 'Search channels, countries or categories',
                hintStyle: const TextStyle(color: Colors.white38, fontSize: 12),
                filled: true, fillColor: const Color(0xFF0d1420), isDense: true,
                contentPadding: const EdgeInsets.symmetric(vertical: 13),
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(12), borderSide: BorderSide.none)),
            ),
            const SizedBox(height: 10),
            Row(children: [
              Expanded(child: DropdownButtonFormField<String>(
                value: countries.contains(_country) ? _country : 'All Countries', isExpanded: true,
                dropdownColor: const Color(0xFF1c222d), style: const TextStyle(color: Colors.white, fontSize: 12),
                items: countries.map((v) => DropdownMenuItem(value: v, child: Text(v, overflow: TextOverflow.ellipsis))).toList(),
                onChanged: (v) => setState(() => _country = v ?? 'All Countries'),
                decoration: InputDecoration(labelText: 'Country', labelStyle: const TextStyle(color: Colors.white54, fontSize: 11),
                  filled: true, fillColor: const Color(0xFF0d1420), contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(11), borderSide: BorderSide.none)),
              )),
              const SizedBox(width: 9),
              Expanded(child: DropdownButtonFormField<String>(
                value: categories.contains(_category) ? _category : 'All Categories', isExpanded: true,
                dropdownColor: const Color(0xFF1c222d), style: const TextStyle(color: Colors.white, fontSize: 12),
                items: categories.map((v) => DropdownMenuItem(value: v, child: Text(v, overflow: TextOverflow.ellipsis))).toList(),
                onChanged: (v) => setState(() => _category = v ?? 'All Categories'),
                decoration: InputDecoration(labelText: 'Category', labelStyle: const TextStyle(color: Colors.white54, fontSize: 11),
                  filled: true, fillColor: const Color(0xFF0d1420), contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(11), borderSide: BorderSide.none)),
              )),
            ]),
            const SizedBox(height: 8),
            Wrap(spacing: 8, runSpacing: 2, children: [
              FilterChip(selected: _favoritesOnly, label: Text(_favoritesOnly ? 'Favorites only' : 'Favorites'),
                avatar: Icon(_favoritesOnly ? Icons.favorite : Icons.favorite_border, size: 16),
                onSelected: (v) => setState(() => _favoritesOnly = v),
                selectedColor: const Color(0xFF713044), backgroundColor: const Color(0xFF0d1420),
                labelStyle: const TextStyle(color: Colors.white, fontSize: 11), checkmarkColor: Colors.white, side: BorderSide.none),
              ActionChip(avatar: const Icon(Icons.filter_alt_off_rounded, size: 16, color: Colors.white70),
                label: const Text('ফিল্টার মুছুন'),
                onPressed: () => setState(() {
                  _country = 'All Countries'; _category = 'All Categories'; _search = ''; _favoritesOnly = false; _searchController.clear();
                }),
                backgroundColor: const Color(0xFF0d1420), labelStyle: const TextStyle(color: Colors.white70, fontSize: 11), side: BorderSide.none),
              if (widget.adminMode) ActionChip(
                avatar: Icon(_selectionMode ? Icons.check_box_rounded : Icons.check_box_outline_blank_rounded, size: 16, color: Colors.white70),
                label: Text(_selectionMode ? 'নির্বাচন বন্ধ' : 'একাধিক চ্যানেল নির্বাচন'),
                onPressed: () => setState(() {
                  _selectionMode = !_selectionMode;
                  if (!_selectionMode) _selectedChannelIds.clear();
                }),
                backgroundColor: const Color(0xFF0d1420), labelStyle: const TextStyle(color: Colors.white70, fontSize: 11), side: BorderSide.none),
              if (widget.adminMode) ActionChip(avatar: const Icon(Icons.playlist_add_rounded, size: 16, color: Colors.white70),
                label: const Text('M3U Playlist যোগ করুন'), onPressed: _importM3u,
                backgroundColor: const Color(0xFF0d1420), labelStyle: const TextStyle(color: Colors.white70, fontSize: 11), side: BorderSide.none),
              if (widget.adminMode) ActionChip(avatar: const Icon(Icons.monitor_heart_outlined, size: 16, color: Colors.white70),
                label: Text(_checkingHealth ? 'লিংক পরীক্ষা হচ্ছে…' : 'লিংক পরীক্ষা করুন'),
                onPressed: _checkingHealth ? null : _runChannelHealthCheck,
                backgroundColor: const Color(0xFF0d1420), labelStyle: const TextStyle(color: Colors.white70, fontSize: 11), side: BorderSide.none),
            ]),
          ]),
        ),
        if (widget.adminMode && _selectedChannelIds.isNotEmpty)
          Container(
            width: double.infinity, margin: const EdgeInsets.fromLTRB(12, 0, 12, 8),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(color: const Color(0xFF1c222d),
              borderRadius: BorderRadius.circular(12), border: Border.all(color: Colors.white12)),
            child: Wrap(spacing: 7, runSpacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
              Text('${_selectedChannelIds.length}টি নির্বাচিত',
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 12)),
              TextButton(onPressed: () => _bulkManageChannels('enable'), child: const Text('চালু করুন')),
              TextButton(onPressed: () => _bulkManageChannels('disable'), child: const Text('বন্ধ করুন')),
              TextButton(onPressed: () => _bulkManageChannels('delete'),
                child: const Text('মুছুন', style: TextStyle(color: Colors.redAccent))),
              TextButton(onPressed: () => setState(() => _selectedChannelIds.clear()), child: const Text('বাতিল')),
            ]),
          ),
        Expanded(child: visible.isEmpty
          ? Center(child: Padding(padding: const EdgeInsets.all(28), child: Column(mainAxisSize: MainAxisSize.min, children: [
              const Icon(Icons.live_tv_outlined, color: Colors.white24, size: 54),
              const SizedBox(height: 12),
              const Text('No channels found', style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w700)),
              const SizedBox(height: 5),
              const Text('Try another country or clear your filters.', textAlign: TextAlign.center,
                style: TextStyle(color: Colors.white54, fontSize: 12)),
              if (widget.adminMode) ...[
                const SizedBox(height: 14),
                OutlinedButton.icon(onPressed: _importM3u, icon: const Icon(Icons.playlist_add_rounded), label: const Text('M3U Playlist যোগ করুন')),
              ],
            ])))
          : ListView.builder(
              padding: const EdgeInsets.only(bottom: 96, top: 2),
              itemCount: countryNames.length,
              itemBuilder: (context, index) {
                final country = countryNames[index];
                final channels = grouped[country]!;
                return Padding(padding: const EdgeInsets.only(bottom: 8), child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Padding(padding: const EdgeInsets.fromLTRB(16, 15, 16, 5), child: Row(children: [
                      Text(_countryFlag(country), style: const TextStyle(fontSize: 23)),
                      const SizedBox(width: 9),
                      Expanded(child: Text(country, style: const TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.w800))),
                      Text(channels.length.toString() + (channels.length == 1 ? ' CHANNEL' : ' CHANNELS'),
                        style: const TextStyle(color: Colors.white38, fontSize: 9, letterSpacing: 1)),
                    ])),
                    ...channels.map(_buildChannelTile),
                  ],
                ));
              },
            )),
      ]),
    );
  }
}
