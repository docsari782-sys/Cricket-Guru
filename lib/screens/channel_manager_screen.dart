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
  final _countryController = TextEditingController(text: 'Bangladesh');
  final _categoryController = TextEditingController(text: 'Sports');
  final _logoController = TextEditingController();
  final _urlController = TextEditingController();
  final _backupUrlsController = TextEditingController();
  final _userAgentController = TextEditingController();
  final _refererController = TextEditingController();
  final _originController = TextEditingController();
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
      _refererController, _originController, _sourceHeadersController, _idController,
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
        .replaceAll(RegExp(r'^-+|-+
  Map<String, String> _normalize(Map item) => {
    'id': (item['channel_id'] ?? item['id'] ?? 'local-${(item['name'] ?? 'channel').toString().toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}').toString(),
    'name': (item['name'] ?? '').toString(),
    'country': (item['country'] ?? 'Bangladesh').toString(),
    'category': (item['category'] ?? 'Other').toString(),
    'logo': (item['logo_url'] ?? item['logo'] ?? '').toString(),
    'url': (item['stream_url'] ?? item['url'] ?? '').toString(),
    'stream_type': (item['stream_type'] ?? 'auto').toString(),
    'backup_urls': item['backup_urls'] is List ? (item['backup_urls'] as List).whereType<String>().join('\n') : (item['backup_urls'] ?? '').toString(),
    'user_agent': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['User-Agent'] ?? item['user_agent'] ?? '').toString(),
    'referer': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Referer'] ?? item['referer'] ?? '').toString(),
    'origin': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Origin'] ?? item['origin'] ?? '').toString(),
    'source_headers': item['source_headers'] is Map ? jsonEncode(item['source_headers']) : (item['source_headers'] ?? '{}').toString(),
  };

  Future<void> _loadChannels() async {
    final prefs = await SharedPreferences.getInstance();
    _favorites.addAll(prefs.getStringList(_favoritesKey) ?? const []);
    if (!ChannelService.isConfigured) {
      if (mounted) setState(() {
        _loading = false;
        _loadError = 'Server API is not configured. Channel directory is unavailable.';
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
      _message('Server API URL is not configured.');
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
      if (showMessage) _message('Per-source health details refreshed.');
    } catch (error) {
      if (showMessage) _message('Could not load source health: $error');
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
      _message('Connect Channel Admin and configure the server API first.');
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
      _message('Channel health check failed: $error');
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
      _message('Owner login and server connection are required to manage channels.');
      return;
    }
    final old = editIndex == null ? null : _channels[editIndex];
    _idController.text = old?['id'] ?? '';
    _nameController.text = old?['name'] ?? '';
    _countryController.text = old?['country'] ?? 'Bangladesh';
    _categoryController.text = old?['category'] ?? 'Sports';
    _logoController.text = old?['logo'] ?? '';
    _urlController.text = old?['url'] ?? '';
    _backupUrlsController.text = old?['backup_urls'] ?? '';
    _userAgentController.text = old?['user_agent'] ?? '';
    _refererController.text = old?['referer'] ?? '';
    _originController.text = old?['origin'] ?? '';
    _sourceHeadersController.text = old?['source_headers'] ?? '{}';

    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(old == null ? 'Add Channel' : 'Edit Channel',
            style: const TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              _field(_nameController, 'Channel name *'),
              _field(_countryController, 'Country'),
              _field(_categoryController, 'Category'),
              _field(_urlController, 'Stream link (M3U8 / direct URL) *'),
              _field(_logoController, 'Logo link (optional)'),
              Theme(
                data: Theme.of(dialogContext).copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  title: const Text('More settings (optional)',
                      style: TextStyle(color: Colors.white70, fontSize: 13)),
                  children: [
                    _field(_backupUrlsController, 'Backup links (one per line)'),
                    const Align(
                      alignment: Alignment.centerLeft,
                      child: Padding(
                        padding: EdgeInsets.only(bottom: 8),
                        child: Text('Most streams do not need extra settings.',
                            style: TextStyle(color: Colors.white54, fontSize: 11)),
                      ),
                    ),
                  ],
                ),
              ),
              const Text('Changes are saved to the central server and shared with viewers.',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')),
          ElevatedButton(
            onPressed: () {
              if (_nameController.text.trim().isEmpty ||
                  _urlController.text.trim().isEmpty) return;
              Navigator.pop(dialogContext, true);
            },
            child: const Text('Save Channel'),
          ),
        ],
      ),
    );

    if (result != true) return;
    final channel = <String, String>{
      'id': old?['id'] ?? _makeChannelId(_nameController.text),
      'name': _nameController.text.trim(),
      'country': _countryController.text.trim().isEmpty ? 'Bangladesh' : _countryController.text.trim(),
      'category': _categoryController.text.trim().isEmpty ? 'Other' : _categoryController.text.trim(),
      'logo': _logoController.text.trim(),
      'url': _urlController.text.trim(),
      'backup_urls': _backupUrlsController.text.split(RegExp(r'\r?\n')).map((value) => value.trim()).where((value) => value.isNotEmpty).take(9).join('\n'),
      'user_agent': _userAgentController.text.trim(),
      'referer': _refererController.text.trim(),
      'origin': _originController.text.trim(),
      'source_headers': _sourceHeadersController.text.trim().isEmpty ? '{}' : _sourceHeadersController.text.trim(),
      'stream_type': _urlController.text.trim().toLowerCase().contains('.mpd') ? 'dash' :
          _urlController.text.trim().toLowerCase().contains('.m3u8') ? 'hls' : 'auto',
    };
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
      _message('Channel saved to server.');
    } catch (error) {
      _message('Server save failed: $error');
    }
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
    _playlistController.clear();
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Import M3U Playlist', style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: TextField(
            controller: _playlistController,
            maxLines: 10,
            style: const TextStyle(color: Colors.white, fontSize: 12),
            decoration: const InputDecoration(
              hintText: 'Paste an M3U playlist URL or playlist text here',
              hintStyle: TextStyle(color: Colors.white38),
              border: OutlineInputBorder(),
            ),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Import')),
        ],
      ),
    );
    if (result != true) return;

    var playlistText = _playlistController.text.trim();
    if (playlistText.startsWith('https://') || playlistText.startsWith('http://')) {
      final uri = Uri.tryParse(playlistText);
      if (uri == null || !{'http', 'https'}.contains(uri.scheme) || uri.host.isEmpty) {
        _message('Playlist link is not valid.');
        return;
      }
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 8);
      try {
        final request = await client.getUrl(uri).timeout(const Duration(seconds: 10));
        request.headers.set(HttpHeaders.acceptHeader, 'application/vnd.apple.mpegurl, audio/x-mpegurl, */*');
        final response = await request.close().timeout(const Duration(seconds: 20));
        playlistText = await response.transform(utf8.decoder).join();
        if (response.statusCode < 200 || response.statusCode >= 300) {
          _message('Playlist download failed (\${response.statusCode}).');
          return;
        }
      } catch (error) {
        _message('Could not download playlist: $error');
        return;
      } finally {
        client.close(force: true);
      }
    }
    if (!playlistText.trimLeft().startsWith('#EXTM3U')) {
      _message('This does not look like an M3U playlist.');
      return;
    }
    final lines = playlistText.split(RegExp(r'\\r?\\n'));
    String? name;
    String category = 'Other';
    String logo = '';
    String country = 'Bangladesh';
    final imported = <Map<String, String>>[];
    for (final rawLine in lines) {
      final line = rawLine.trim();
      if (line.startsWith('#EXTINF')) {
        final comma = line.lastIndexOf(',');
        name = comma >= 0 ? line.substring(comma + 1).trim() : 'Unnamed Channel';
        category = RegExp(r'group-title="([^"]*)"').firstMatch(line)?.group(1) ?? 'Other';
        logo = RegExp(r'tvg-logo="([^"]*)"').firstMatch(line)?.group(1) ?? '';
        country = RegExp(r'tvg-country="([^"]*)"').firstMatch(line)?.group(1) ?? 'Bangladesh';
      } else if (line.startsWith('http://') || line.startsWith('https://')) {
        final channelName = name != null && name.isNotEmpty ? name : 'Unnamed Channel';
        imported.add({
          'id': 'ch-${channelName.toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}-${imported.length}',
          'name': channelName, 'country': country, 'category': category,
          'logo': logo, 'url': line,
          'stream_type': line.toLowerCase().contains('.mpd') ? 'dash' :
              line.toLowerCase().contains('.m3u8') ? 'hls' : 'auto',
        });
        name = null; category = 'Other'; logo = ''; country = 'Bangladesh';
      }
    }
    if (imported.isEmpty) {
      _message('No valid M3U channels found.');
      return;
    }
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('Owner login and server connection are required to import channels.');
      return;
    }
    try {
      await ChannelService.adminRequest(
        token: _adminToken,
        action: 'import',
        channels: imported.map((channel) => <String, dynamic>{
          'channel_id': channel['id'], 'name': channel['name'],
          'country': channel['country'], 'category': channel['category'],
          'logo_url': channel['logo'], 'stream_url': channel['url'],
          'stream_type': channel['stream_type'], 'enabled': true,
        }).toList(),
      );
      final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
      final items = (data['channels'] as List? ?? const []);
      if (!mounted) return;
      setState(() => _channels..clear()..addAll(items.whereType<Map>().map(_normalize)));
      _message('${imported.length} channels imported to server.');
    } catch (error) {
      _message('Server import failed: $error');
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
      _message('Invalid channel URL.');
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
        },
        sourceHeaders: _parseSourceHeaders(channel['source_headers'] ?? '{}'),
        sport: 'Channel',
      ),
    )));
  }

  @override
  Widget build(BuildContext context) {
    final countryValues = _channels.map((e) => e['country'] ?? 'Other').toSet().toList()..sort();
    final categoryValues = _channels.map((e) => e['category'] ?? 'Other').toSet().toList()..sort();
    final countries = ['All Countries', ...countryValues];
    final categories = ['All Categories', ...categoryValues];
    final visible = _visibleChannels;
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(widget.adminMode ? 'Manage Country Channels' : 'Channel Directory',
            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
        actions: [
          if (widget.adminMode)
            IconButton(
              tooltip: 'Xtream Provider',
              onPressed: () async {
                await Navigator.push(context, MaterialPageRoute(
                  builder: (_) => XtreamManagerScreen(adminToken: _adminToken),
                ));
              },
              icon: const Icon(Icons.cloud_sync, color: Colors.orangeAccent),
            ),
          IconButton(tooltip: 'Refresh', onPressed: _loading ? null : _refreshRemote, icon: const Icon(Icons.refresh)),
        ],
      ),
      floatingActionButton: widget.adminMode
          ? FloatingActionButton.extended(
              backgroundColor: const Color(0xFFff6b00),
              onPressed: () => _showChannelForm(),
              icon: const Icon(Icons.add),
              label: const Text('Add Channel'),
            )
          : null,
      body: _loading ? const Center(child: CircularProgressIndicator()) : Column(
        children: [
          Container(
            width: double.infinity,
            margin: const EdgeInsets.all(12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFF1c222d),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: Colors.white12),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${_channels.length} channels • ${countries.length - 1} countries',
                  style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
              Text(_remoteAvailable ? 'Live server directory' : 'Server directory unavailable',
                  style: const TextStyle(color: Colors.white54, fontSize: 11)),
              if (_loadError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(_loadError!, style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
                ),
              const SizedBox(height: 8),
              TextField(
                controller: _searchController,
                onChanged: (value) => setState(() => _search = value.trim()),
                style: const TextStyle(color: Colors.white),
                decoration: const InputDecoration(
                  prefixIcon: Icon(Icons.search), hintText: 'Search channel, country or category',
                  isDense: true, border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              Row(children: [
                Expanded(child: DropdownButtonFormField<String>(
                  value: _country, isExpanded: true,
                  dropdownColor: const Color(0xFF1c222d),
                  items: countries.map((value) => DropdownMenuItem(value: value, child: Text(value, overflow: TextOverflow.ellipsis))).toList(),
                  onChanged: (value) => setState(() => _country = value ?? 'All Countries'),
                  decoration: const InputDecoration(labelText: 'Country', isDense: true),
                )),
                const SizedBox(width: 8),
                Expanded(child: DropdownButtonFormField<String>(
                  value: _category, isExpanded: true,
                  dropdownColor: const Color(0xFF1c222d),
                  items: categories.map((value) => DropdownMenuItem(value: value, child: Text(value, overflow: TextOverflow.ellipsis))).toList(),
                  onChanged: (value) => setState(() => _category = value ?? 'All Categories'),
                  decoration: const InputDecoration(labelText: 'Category', isDense: true),
                )),
              ]),
              const SizedBox(height: 4),
              Wrap(spacing: 8, children: [
                if (widget.adminMode) ...[
                  OutlinedButton.icon(onPressed: _importM3u, icon: const Icon(Icons.playlist_add), label: const Text('Import M3U')),
                  OutlinedButton.icon(
                    onPressed: _checkingHealth ? null : _runChannelHealthCheck,
                    icon: _checkingHealth
                        ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.monitor_heart),
                    label: Text(_checkingHealth ? 'Checking...' : 'Check Stream Health'),
                  ),
                ],
                OutlinedButton.icon(
                  onPressed: () => setState(() => _favoritesOnly = !_favoritesOnly),
                  icon: Icon(_favoritesOnly ? Icons.favorite : Icons.favorite_border),
                  label: Text(_favoritesOnly ? 'All channels' : 'Favorites'),
                ),
                OutlinedButton.icon(
                  onPressed: () => setState(() {
                    _country = 'All Countries'; _category = 'All Categories'; _search = ''; _searchController.clear();
                  }),
                  icon: const Icon(Icons.filter_alt_off), label: const Text('Clear filters'),
                ),
              ]),
            ]),
          ),
          Expanded(
            child: visible.isEmpty
                ? const Center(child: Text('No channels match your filters.', style: TextStyle(color: Colors.white54)))
                : ListView.builder(
                    itemCount: visible.length,
                    itemBuilder: (context, index) {
                      final channel = visible[index];
                      final id = _channelId(channel);
                      final isFavorite = _favorites.contains(id);
                      return Card(
                        color: const Color(0xFF1c222d),
                        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                        child: ListTile(
                          onTap: () => _playChannel(channel),
                          leading: (channel['logo'] ?? '').isNotEmpty
                              ? ClipRRect(
                                  borderRadius: BorderRadius.circular(6),
                                  child: Image.network(channel['logo']!, width: 44, height: 44, fit: BoxFit.contain,
                                    errorBuilder: (_, __, ___) => const Icon(Icons.live_tv, color: Color(0xFFff6b00))),
                                )
                              : const Icon(Icons.live_tv, color: Color(0xFFff6b00), size: 30),
                          title: Text(channel['name'] ?? '', style: const TextStyle(color: Colors.white)),
                          subtitle: Builder(builder: (context) {
                            final health = _healthByChannel[id];
                            final total = (health?['source_count'] as num?)?.toInt() ?? 0;
                            final good = (health?['healthy_count'] as num?)?.toInt() ?? 0;
                            final weak = (health?['degraded_count'] as num?)?.toInt() ?? 0;
                            final bad = (health?['unhealthy_count'] as num?)?.toInt() ?? 0;
                            final status = total == 0
                                ? 'Health: not checked'
                                : 'Feeds $good healthy • $weak degraded • $bad unhealthy';
                            return Text('${channel['country']} • ${channel['category']}\\n$status',
                              maxLines: 2, overflow: TextOverflow.ellipsis,
                              style: TextStyle(color: bad > 0 ? Colors.orangeAccent : Colors.white54, fontSize: 11));
                          }),
                          trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                            if (widget.adminMode)
                              IconButton(
                                tooltip: 'Source Health Details',
                                onPressed: () => _showChannelHealth(channel),
                                icon: const Icon(Icons.info_outline, color: Colors.lightBlueAccent),
                              ),
                            IconButton(
                              tooltip: 'Favorite',
                              onPressed: () => _toggleFavorite(channel),
                              icon: Icon(isFavorite ? Icons.favorite : Icons.favorite_border,
                                  color: isFavorite ? Colors.redAccent : Colors.white54),
                            ),
                            if (widget.adminMode)
                              PopupMenuButton<String>(
                                onSelected: (value) {
                                  final originalIndex = _channels.indexOf(channel);
                                  if (value == 'edit') _showChannelForm(editIndex: originalIndex);
                                  if (value == 'delete') _deleteChannel(originalIndex);
                                },
                                itemBuilder: (_) => const [
                                  PopupMenuItem(value: 'edit', child: Text('Edit')),
                                  PopupMenuItem(value: 'delete', child: Text('Delete')),
                                ],
                              ),
                          ]),
                        ),
                      );
                    },
                  ),
          ),
        ],
      ),
    );
  }
}
), '');
    final base = slug.isEmpty ? 'channel' : slug;
    final existing = _channels.map((item) => item['id']).toSet();
    var candidate = 'channel-$base';
    var suffix = 2;
    while (existing.contains(candidate)) {
      candidate = 'channel-$base-$suffix';
      suffix++;
    }
    return candidate;
  }

  Map<String, String> _normalize(Map item) => {
    'id': (item['channel_id'] ?? item['id'] ?? 'local-${(item['name'] ?? 'channel').toString().toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}').toString(),
    'name': (item['name'] ?? '').toString(),
    'country': (item['country'] ?? 'Bangladesh').toString(),
    'category': (item['category'] ?? 'Other').toString(),
    'logo': (item['logo_url'] ?? item['logo'] ?? '').toString(),
    'url': (item['stream_url'] ?? item['url'] ?? '').toString(),
    'stream_type': (item['stream_type'] ?? 'auto').toString(),
    'backup_urls': item['backup_urls'] is List ? (item['backup_urls'] as List).whereType<String>().join('\n') : (item['backup_urls'] ?? '').toString(),
    'user_agent': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['User-Agent'] ?? item['user_agent'] ?? '').toString(),
    'referer': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Referer'] ?? item['referer'] ?? '').toString(),
    'origin': ((item['http_headers'] is Map ? item['http_headers'] as Map : const {})['Origin'] ?? item['origin'] ?? '').toString(),
    'source_headers': item['source_headers'] is Map ? jsonEncode(item['source_headers']) : (item['source_headers'] ?? '{}').toString(),
  };

  Future<void> _loadChannels() async {
    final prefs = await SharedPreferences.getInstance();
    _favorites.addAll(prefs.getStringList(_favoritesKey) ?? const []);
    if (!ChannelService.isConfigured) {
      if (mounted) setState(() {
        _loading = false;
        _loadError = 'Server API is not configured. Channel directory is unavailable.';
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
      _message('Server API URL is not configured.');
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
      if (showMessage) _message('Per-source health details refreshed.');
    } catch (error) {
      if (showMessage) _message('Could not load source health: $error');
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
      _message('Connect Channel Admin and configure the server API first.');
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
      _message('Channel health check failed: $error');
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
      _message('Owner login and server connection are required to manage channels.');
      return;
    }
    final old = editIndex == null ? null : _channels[editIndex];
    _idController.text = old?['id'] ?? 'local-${(old?['name'] ?? 'channel').toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}';
    _nameController.text = old?['name'] ?? '';
    _countryController.text = old?['country'] ?? 'Bangladesh';
    _categoryController.text = old?['category'] ?? 'Sports';
    _logoController.text = old?['logo'] ?? '';
    _urlController.text = old?['url'] ?? '';
    _backupUrlsController.text = old?['backup_urls'] ?? '';
    _userAgentController.text = old?['user_agent'] ?? '';
    _refererController.text = old?['referer'] ?? '';
    _originController.text = old?['origin'] ?? '';
    _sourceHeadersController.text = old?['source_headers'] ?? '{}';

    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(old == null ? 'Add Channel' : 'Edit Channel',
            style: const TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              _field(_idController, 'Unique Channel ID *'),
              _field(_nameController, 'Channel name *'),
              _field(_countryController, 'Country *'),
              _field(_categoryController, 'Category (Sports, News, Movies...)'),
              _field(_logoController, 'Logo image URL (optional)'),
              _field(_urlController, 'Primary Stream URL (M3U8 / MPD / URL) *'),
              _field(_backupUrlsController, 'Backup URLs (one URL per line, max 9)'),
              const SizedBox(height: 4),
              const Align(alignment: Alignment.centerLeft, child: Text('Optional Provider HTTP Headers', style: TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold))),
              _field(_userAgentController, 'User-Agent (optional)'),
              _field(_refererController, 'Referer (optional)'),
              _field(_originController, 'Origin (optional)'),
              _field(_sourceHeadersController, 'Per-source headers JSON (optional)'),
              const Padding(padding: EdgeInsets.only(bottom: 10), child: Text('Use exact stream URL as each JSON key; value is a header object. Example: {"https://backup.example/live.m3u8":{"User-Agent":"ProviderPlayer/1.0","Referer":"https://provider.example/"}}', style: TextStyle(color: Colors.white54, fontSize: 11))),
              const Text('Changes are saved to the central server and shared with viewers.',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')),
          ElevatedButton(
            onPressed: () {
              if (_idController.text.trim().isEmpty ||
                  _nameController.text.trim().isEmpty ||
                  _countryController.text.trim().isEmpty ||
                  _urlController.text.trim().isEmpty) return;
              Navigator.pop(dialogContext, true);
            },
            child: const Text('Save Channel'),
          ),
        ],
      ),
    );

    if (result != true) return;
    final channel = <String, String>{
      'id': _idController.text.trim(),
      'name': _nameController.text.trim(),
      'country': _countryController.text.trim(),
      'category': _categoryController.text.trim().isEmpty ? 'Other' : _categoryController.text.trim(),
      'logo': _logoController.text.trim(),
      'url': _urlController.text.trim(),
      'backup_urls': _backupUrlsController.text.split(RegExp(r'\r?\n')).map((value) => value.trim()).where((value) => value.isNotEmpty).take(9).join('\n'),
      'user_agent': _userAgentController.text.trim(),
      'referer': _refererController.text.trim(),
      'origin': _originController.text.trim(),
      'source_headers': _sourceHeadersController.text.trim(),
      'stream_type': _urlController.text.trim().toLowerCase().contains('.mpd') ? 'dash' :
          _urlController.text.trim().toLowerCase().contains('.m3u8') ? 'hls' : 'auto',
    };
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
      _message('Channel saved to server.');
    } catch (error) {
      _message('Server save failed: $error');
    }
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
    _playlistController.clear();
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Import M3U Playlist', style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: TextField(
            controller: _playlistController,
            maxLines: 10,
            style: const TextStyle(color: Colors.white, fontSize: 12),
            decoration: const InputDecoration(
              hintText: 'Paste your authorized M3U playlist here',
              hintStyle: TextStyle(color: Colors.white38),
              border: OutlineInputBorder(),
            ),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Import')),
        ],
      ),
    );
    if (result != true) return;

    final lines = _playlistController.text.split(RegExp(r'\r?\n'));
    String? name;
    String category = 'Other';
    String logo = '';
    String country = 'Bangladesh';
    final imported = <Map<String, String>>[];
    for (final rawLine in lines) {
      final line = rawLine.trim();
      if (line.startsWith('#EXTINF')) {
        final comma = line.lastIndexOf(',');
        name = comma >= 0 ? line.substring(comma + 1).trim() : 'Unnamed Channel';
        category = RegExp(r'group-title="([^"]*)"').firstMatch(line)?.group(1) ?? 'Other';
        logo = RegExp(r'tvg-logo="([^"]*)"').firstMatch(line)?.group(1) ?? '';
        country = RegExp(r'tvg-country="([^"]*)"').firstMatch(line)?.group(1) ?? 'Bangladesh';
      } else if (line.startsWith('http://') || line.startsWith('https://')) {
        final channelName = name != null && name.isNotEmpty ? name : 'Unnamed Channel';
        imported.add({
          'id': 'ch-${channelName.toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}-${imported.length}',
          'name': channelName, 'country': country, 'category': category,
          'logo': logo, 'url': line,
          'stream_type': line.toLowerCase().contains('.mpd') ? 'dash' :
              line.toLowerCase().contains('.m3u8') ? 'hls' : 'auto',
        });
        name = null; category = 'Other'; logo = ''; country = 'Bangladesh';
      }
    }
    if (imported.isEmpty) {
      _message('No valid M3U channels found.');
      return;
    }
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('Owner login and server connection are required to import channels.');
      return;
    }
    try {
      await ChannelService.adminRequest(
        token: _adminToken,
        action: 'import',
        channels: imported.map((channel) => <String, dynamic>{
          'channel_id': channel['id'], 'name': channel['name'],
          'country': channel['country'], 'category': channel['category'],
          'logo_url': channel['logo'], 'stream_url': channel['url'],
          'stream_type': channel['stream_type'], 'enabled': true,
        }).toList(),
      );
      final data = await ChannelService.adminRequest(token: _adminToken, action: 'list');
      final items = (data['channels'] as List? ?? const []);
      if (!mounted) return;
      setState(() => _channels..clear()..addAll(items.whereType<Map>().map(_normalize)));
      _message('${imported.length} channels imported to server.');
    } catch (error) {
      _message('Server import failed: $error');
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
      _message('Invalid channel URL.');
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
        },
        sourceHeaders: _parseSourceHeaders(channel['source_headers'] ?? '{}'),
        sport: 'Channel',
      ),
    )));
  }

  @override
  Widget build(BuildContext context) {
    final countryValues = _channels.map((e) => e['country'] ?? 'Other').toSet().toList()..sort();
    final categoryValues = _channels.map((e) => e['category'] ?? 'Other').toSet().toList()..sort();
    final countries = ['All Countries', ...countryValues];
    final categories = ['All Categories', ...categoryValues];
    final visible = _visibleChannels;
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(widget.adminMode ? 'Manage Country Channels' : 'Channel Directory',
            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
        actions: [
          if (widget.adminMode)
            IconButton(
              tooltip: 'Xtream Provider',
              onPressed: () async {
                await Navigator.push(context, MaterialPageRoute(
                  builder: (_) => XtreamManagerScreen(adminToken: _adminToken),
                ));
              },
              icon: const Icon(Icons.cloud_sync, color: Colors.orangeAccent),
            ),
          IconButton(tooltip: 'Refresh', onPressed: _loading ? null : _refreshRemote, icon: const Icon(Icons.refresh)),
        ],
      ),
      floatingActionButton: widget.adminMode
          ? FloatingActionButton.extended(
              backgroundColor: const Color(0xFFff6b00),
              onPressed: () => _showChannelForm(),
              icon: const Icon(Icons.add),
              label: const Text('Add Channel'),
            )
          : null,
      body: _loading ? const Center(child: CircularProgressIndicator()) : Column(
        children: [
          Container(
            width: double.infinity,
            margin: const EdgeInsets.all(12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFF1c222d),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: Colors.white12),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${_channels.length} channels • ${countries.length - 1} countries',
                  style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
              Text(_remoteAvailable ? 'Live server directory' : 'Server directory unavailable',
                  style: const TextStyle(color: Colors.white54, fontSize: 11)),
              if (_loadError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(_loadError!, style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
                ),
              const SizedBox(height: 8),
              TextField(
                controller: _searchController,
                onChanged: (value) => setState(() => _search = value.trim()),
                style: const TextStyle(color: Colors.white),
                decoration: const InputDecoration(
                  prefixIcon: Icon(Icons.search), hintText: 'Search channel, country or category',
                  isDense: true, border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              Row(children: [
                Expanded(child: DropdownButtonFormField<String>(
                  value: _country, isExpanded: true,
                  dropdownColor: const Color(0xFF1c222d),
                  items: countries.map((value) => DropdownMenuItem(value: value, child: Text(value, overflow: TextOverflow.ellipsis))).toList(),
                  onChanged: (value) => setState(() => _country = value ?? 'All Countries'),
                  decoration: const InputDecoration(labelText: 'Country', isDense: true),
                )),
                const SizedBox(width: 8),
                Expanded(child: DropdownButtonFormField<String>(
                  value: _category, isExpanded: true,
                  dropdownColor: const Color(0xFF1c222d),
                  items: categories.map((value) => DropdownMenuItem(value: value, child: Text(value, overflow: TextOverflow.ellipsis))).toList(),
                  onChanged: (value) => setState(() => _category = value ?? 'All Categories'),
                  decoration: const InputDecoration(labelText: 'Category', isDense: true),
                )),
              ]),
              const SizedBox(height: 4),
              Wrap(spacing: 8, children: [
                if (widget.adminMode) ...[
                  OutlinedButton.icon(onPressed: _importM3u, icon: const Icon(Icons.playlist_add), label: const Text('Import M3U')),
                  OutlinedButton.icon(
                    onPressed: _checkingHealth ? null : _runChannelHealthCheck,
                    icon: _checkingHealth
                        ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.monitor_heart),
                    label: Text(_checkingHealth ? 'Checking...' : 'Check Stream Health'),
                  ),
                ],
                OutlinedButton.icon(
                  onPressed: () => setState(() => _favoritesOnly = !_favoritesOnly),
                  icon: Icon(_favoritesOnly ? Icons.favorite : Icons.favorite_border),
                  label: Text(_favoritesOnly ? 'All channels' : 'Favorites'),
                ),
                OutlinedButton.icon(
                  onPressed: () => setState(() {
                    _country = 'All Countries'; _category = 'All Categories'; _search = ''; _searchController.clear();
                  }),
                  icon: const Icon(Icons.filter_alt_off), label: const Text('Clear filters'),
                ),
              ]),
            ]),
          ),
          Expanded(
            child: visible.isEmpty
                ? const Center(child: Text('No channels match your filters.', style: TextStyle(color: Colors.white54)))
                : ListView.builder(
                    itemCount: visible.length,
                    itemBuilder: (context, index) {
                      final channel = visible[index];
                      final id = _channelId(channel);
                      final isFavorite = _favorites.contains(id);
                      return Card(
                        color: const Color(0xFF1c222d),
                        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                        child: ListTile(
                          onTap: () => _playChannel(channel),
                          leading: (channel['logo'] ?? '').isNotEmpty
                              ? ClipRRect(
                                  borderRadius: BorderRadius.circular(6),
                                  child: Image.network(channel['logo']!, width: 44, height: 44, fit: BoxFit.contain,
                                    errorBuilder: (_, __, ___) => const Icon(Icons.live_tv, color: Color(0xFFff6b00))),
                                )
                              : const Icon(Icons.live_tv, color: Color(0xFFff6b00), size: 30),
                          title: Text(channel['name'] ?? '', style: const TextStyle(color: Colors.white)),
                          subtitle: Builder(builder: (context) {
                            final health = _healthByChannel[id];
                            final total = (health?['source_count'] as num?)?.toInt() ?? 0;
                            final good = (health?['healthy_count'] as num?)?.toInt() ?? 0;
                            final weak = (health?['degraded_count'] as num?)?.toInt() ?? 0;
                            final bad = (health?['unhealthy_count'] as num?)?.toInt() ?? 0;
                            final status = total == 0
                                ? 'Health: not checked'
                                : 'Feeds $good healthy • $weak degraded • $bad unhealthy';
                            return Text('${channel['country']} • ${channel['category']}\\n$status',
                              maxLines: 2, overflow: TextOverflow.ellipsis,
                              style: TextStyle(color: bad > 0 ? Colors.orangeAccent : Colors.white54, fontSize: 11));
                          }),
                          trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                            if (widget.adminMode)
                              IconButton(
                                tooltip: 'Source Health Details',
                                onPressed: () => _showChannelHealth(channel),
                                icon: const Icon(Icons.info_outline, color: Colors.lightBlueAccent),
                              ),
                            IconButton(
                              tooltip: 'Favorite',
                              onPressed: () => _toggleFavorite(channel),
                              icon: Icon(isFavorite ? Icons.favorite : Icons.favorite_border,
                                  color: isFavorite ? Colors.redAccent : Colors.white54),
                            ),
                            if (widget.adminMode)
                              PopupMenuButton<String>(
                                onSelected: (value) {
                                  final originalIndex = _channels.indexOf(channel);
                                  if (value == 'edit') _showChannelForm(editIndex: originalIndex);
                                  if (value == 'delete') _deleteChannel(originalIndex);
                                },
                                itemBuilder: (_) => const [
                                  PopupMenuItem(value: 'edit', child: Text('Edit')),
                                  PopupMenuItem(value: 'delete', child: Text('Delete')),
                                ],
                              ),
                          ]),
                        ),
                      );
                    },
                  ),
          ),
        ],
      ),
    );
  }
}
