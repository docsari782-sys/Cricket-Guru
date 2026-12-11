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
  final _acceptController = TextEditingController();
  final _credentialController = TextEditingController();
  String _credentialType = 'none';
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
      _refererController, _originController, _acceptController, _credentialController, _sourceHeadersController, _idController,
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
    'country': (item['country'] ?? 'Bangladesh').toString(),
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
        _loadError = 'সার্ভার সংযোগ সেটআপ পাওয়া যায়নি। চ্যানেল তালিকা এখন খোলা যাচ্ছে না।';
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
      _message('সার্ভার সংযোগ পাওয়া যাচ্ছে না।');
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
      if (showMessage) _message('লাইভ লিংকের অবস্থা আপডেট হয়েছে।');
    } catch (error) {
      if (showMessage) _message('লাইভ লিংকের অবস্থা পাওয়া যায়নি: $error');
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
            child: const Text('রিফ্রেশ'),
          ),
          TextButton(onPressed: () => Navigator.pop(dialogContext),
              child: const Text('Close')),
        ],
      ),
    );
  }

  Future<void> _runChannelHealthCheck() async {
    if (!widget.adminMode || _adminToken.isEmpty || !ChannelService.isConfigured) {
      _message('অ্যাডমিন সেশন বা সার্ভার সংযোগ পাওয়া যাচ্ছে না। আবার অ্যাডমিন অ্যাপে প্রবেশ করুন।');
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
      _message('লাইভ লিংক পরীক্ষা করা যায়নি: $error');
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
      _message('অ্যাডমিন সেশন বা সার্ভার সংযোগ পাওয়া যাচ্ছে না। আবার অ্যাডমিন অ্যাপে প্রবেশ করুন।');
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
    _acceptController.text = old?['accept'] ?? '';
    _credentialController.clear();
    _credentialType = 'none';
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
              _field(_categoryController, 'ধরন / ক্যাটাগরি'),
              _field(_urlController, 'প্রোভাইডারের লাইভ Feed URL *'),
              DropdownButtonFormField<String>(
                value: _selectedStreamType,
                dropdownColor: const Color(0xFF1c222d),
                decoration: const InputDecoration(
                  labelText: 'স্ট্রিম ফরম্যাট',
                  labelStyle: TextStyle(color: Colors.white60),
                  enabledBorder: OutlineInputBorder(borderSide: BorderSide(color: Colors.white24)),
                ),
                style: const TextStyle(color: Colors.white),
                items: const [
                  DropdownMenuItem(value: 'auto', child: Text('Auto Detect (প্রস্তাবিত)')),
                  DropdownMenuItem(value: 'hls', child: Text('HLS / M3U8')),
                  DropdownMenuItem(value: 'dash', child: Text('MPEG-DASH / MPD')),
                  DropdownMenuItem(value: 'mp4', child: Text('MP4 / সরাসরি ভিডিও')),
                ],
                onChanged: (value) { if (value != null) _selectedStreamType = value; },
              ),
              const SizedBox(height: 10),
              const Align(
                alignment: Alignment.centerLeft,
                child: Padding(
                  padding: EdgeInsets.only(top: 2, bottom: 8),
                  child: Text(
                    'M3U8, M3U, MPD বা প্রোভাইডারের HTTP/HTTPS Feed URL পেস্ট করুন।',
                    style: TextStyle(color: Colors.white54, fontSize: 11),
                  ),
                ),
              ),
              _field(_logoController, 'লোগো লিংক (ঐচ্ছিক)'),
              Theme(
                data: Theme.of(dialogContext).copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  title: const Text('অতিরিক্ত সেটিংস (ঐচ্ছিক)',
                      style: TextStyle(color: Colors.white70, fontSize: 13)),
                  children: [
                    _field(_backupUrlsController, 'বিকল্প Feed URL (প্রতি লাইনে একটি, সর্বোচ্চ ৯টি)'),
                    _field(_userAgentController, 'User-Agent (প্রয়োজন হলে)'),
                    _field(_refererController, 'Referer (প্রয়োজন হলে)'),
                    _field(_originController, 'Origin (প্রয়োজন হলে)'),
                    _field(_acceptController, 'Accept (প্রয়োজন হলে)'),
                    DropdownButtonFormField<String>(
                      value: _credentialType,
                      dropdownColor: const Color(0xFF1c222d),
                      decoration: const InputDecoration(
                        labelText: 'Authentication ধরন',
                        labelStyle: TextStyle(color: Colors.white60),
                        enabledBorder: OutlineInputBorder(borderSide: BorderSide(color: Colors.white24)),
                      ),
                      style: const TextStyle(color: Colors.white),
                      items: const [
                        DropdownMenuItem(value: 'none', child: Text('কোনো Authentication নয়')),
                        DropdownMenuItem(value: 'bearer', child: Text('Bearer Token')),
                        DropdownMenuItem(value: 'basic', child: Text('Basic Authorization')),
                        DropdownMenuItem(value: 'cookie', child: Text('Cookie')),
                        DropdownMenuItem(value: 'api_key', child: Text('API Key')),
                        DropdownMenuItem(value: 'custom', child: Text('সম্পূর্ণ Authorization Header')),
                      ],
                      onChanged: (value) { if (value != null) _credentialType = value; },
                    ),
                    const SizedBox(height: 8),
                    TextField(
                      controller: _credentialController,
                      obscureText: true,
                      style: const TextStyle(color: Colors.white),
                      decoration: const InputDecoration(
                        labelText: 'Token / Password / Cookie (ঐচ্ছিক)',
                        labelStyle: TextStyle(color: Colors.white60),
                        enabledBorder: OutlineInputBorder(borderSide: BorderSide(color: Colors.white24)),
                        helperText: 'খালি রাখলে আগের সংরক্ষিত credential অপরিবর্তিত থাকবে।',
                        helperStyle: TextStyle(color: Colors.white54, fontSize: 10),
                      ),
                    ),
                    _field(_sourceHeadersController, 'Advanced Headers JSON (শুধু Developer-এর জন্য)'),
                    const Align(
                      alignment: Alignment.centerLeft,
                      child: Padding(
                        padding: EdgeInsets.only(bottom: 8),
                        child: Text('সাধারণত এখানে কিছু লিখতে হয় না।',
                            style: TextStyle(color: Colors.white54, fontSize: 11)),
                      ),
                    ),
                  ],
                ),
              ),
              const Text('সংরক্ষণ করলে চ্যানেলটি Viewer অ্যাপে দেখা যাবে।',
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
            child: const Text('সংরক্ষণ করুন'),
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
      'accept': _acceptController.text.trim(),
      'source_headers': _sourceHeadersController.text.trim().isEmpty ? '{}' : _sourceHeadersController.text.trim(),
      'stream_type': _selectedStreamType == 'auto' ? _detectStreamType(_urlController.text.trim()) : _selectedStreamType,
    };
    final primaryUri = Uri.tryParse(channel['url'] ?? '');
    if (primaryUri == null || !primaryUri.hasAuthority ||
        !{'http', 'https'}.contains(primaryUri.scheme.toLowerCase())) {
      _message('প্রোভাইডারের সঠিক HTTP/HTTPS Feed URL দিন।');
      return;
    }
    final invalidBackup = (channel['backup_urls'] ?? '').split('\n').where((value) => value.trim().isNotEmpty).any((value) {
      final uri = Uri.tryParse(value.trim());
      return uri == null || !uri.hasAuthority || !{'http', 'https'}.contains(uri.scheme.toLowerCase());
    });
    if (invalidBackup) {
      _message('প্রতিটি Backup Feed URL অবশ্যই HTTP/HTTPS হতে হবে।');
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
      final credentialValue = _credentialController.text.trim();
      final secretHeaders = <String, String>{};
      if (credentialValue.isNotEmpty) {
        switch (_credentialType) {
          case 'bearer': secretHeaders['Authorization'] = 'Bearer $credentialValue'; break;
          case 'basic': secretHeaders['Authorization'] = 'Basic $credentialValue'; break;
          case 'cookie': secretHeaders['Cookie'] = credentialValue; break;
          case 'api_key': secretHeaders['X-API-Key'] = credentialValue; break;
          case 'custom': secretHeaders['Authorization'] = credentialValue; break;
        }
      }
      await ChannelService.adminRequest(
        token: _adminToken,
        action: 'save',
        channel: {
          'secret_headers': secretHeaders,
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
      _message('চ্যানেল সংরক্ষণ হয়েছে। Viewer অ্যাপে দেখাবে।');
    } catch (error) {
      _message('চ্যানেল সংরক্ষণ হয়নি: $error');
    }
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
      _message('M3U যোগ করতে Admin অ্যাকাউন্ট ও সার্ভার সংযোগ প্রয়োজন।');
      return;
    }
    _playlistController.clear();
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('M3U Playlist যোগ করুন', style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'Playlist URL পেস্ট করুন, অথবা M3U লেখা পেস্ট করুন। Import হলে চ্যানেল তালিকায় চলে আসবে।',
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
                  hintText: 'https://example.com/get.php?...\nঅথবা #EXTM3U দিয়ে শুরু হওয়া Playlist',
                  hintStyle: TextStyle(color: Colors.white38),
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              const Text(
                'চালাতে: Import করুন → তালিকা থেকে চ্যানেলের নাম চাপুন।',
                style: TextStyle(color: Colors.orangeAccent, fontSize: 11),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Playlist খুঁজুন')),
        ],
      ),
    );
    if (result != true) return;

    var playlistText = _playlistController.text.trim();
    Uri? playlistUri;
    if (playlistText.startsWith('https://') || playlistText.startsWith('http://')) {
      playlistUri = Uri.tryParse(playlistText);
      if (playlistUri == null || !{'http', 'https'}.contains(playlistUri.scheme.toLowerCase()) || playlistUri.host.isEmpty) {
        _message('M3U Playlist URL সঠিক নয়।');
        return;
      }
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
      try {
        final request = await client.getUrl(playlistUri).timeout(const Duration(seconds: 12));
        request.headers.set(HttpHeaders.acceptHeader, 'application/vnd.apple.mpegurl, audio/x-mpegurl, */*');
        final response = await request.close().timeout(const Duration(seconds: 25));
        if (response.statusCode < 200 || response.statusCode >= 300) {
          _message('Playlist পাওয়া যায়নি (HTTP ${response.statusCode})।');
          return;
        }
        playlistText = await response.transform(utf8.decoder).join();
      } catch (error) {
        _message('Playlist লোড হয়নি: $error');
        return;
      } finally {
        client.close(force: true);
      }
    }
    if (!playlistText.trimLeft().startsWith('#EXTM3U')) {
      _message('এটি M3U Playlist নয়। Provider-এর সঠিক Playlist URL দিন।');
      return;
    }

    final imported = <Map<String, String>>[];
    final usedIds = _channels.map((item) => item['id'] ?? '').where((id) => id.isNotEmpty).toSet();
    final existingUrls = _channels.map((item) => item['url'] ?? '').where((url) => url.isNotEmpty).toSet();
    String? name;
    String category = 'Other';
    String logo = '';
    String country = 'Bangladesh';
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
        country = attribute('tvg-country', line).isNotEmpty ? attribute('tvg-country', line) : 'Bangladesh';
        continue;
      }
      if (line.startsWith('#')) continue;
      final feedUri = playlistUri == null ? Uri.tryParse(line) : playlistUri.resolve(line);
      if (feedUri == null || !{'http', 'https'}.contains(feedUri.scheme.toLowerCase()) || feedUri.host.isEmpty) {
        continue;
      }
      final feedUrl = feedUri.toString();
      if (!existingUrls.add(feedUrl)) {
        name = null; category = 'Other'; logo = ''; country = 'Bangladesh';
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
      name = null; category = 'Other'; logo = ''; country = 'Bangladesh';
    }

    if (imported.isEmpty) {
      _message('নতুন কোনো চ্যানেল পাওয়া যায়নি। Playlist ফাঁকা বা সব চ্যানেল আগে থেকেই যোগ করা আছে।');
      return;
    }
    final preview = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Import নিশ্চিত করুন', style: TextStyle(color: Colors.white)),
        content: Text(
          '${imported.length}টি নতুন চ্যানেল পাওয়া গেছে।\n\n${imported.take(6).map((item) => '• ${item['name']}').join('\n')}${imported.length > 6 ? '\n…আরও ${imported.length - 6}টি' : ''}\n\nএগুলো Cricket Guru-তে যোগ করবেন?',
          style: const TextStyle(color: Colors.white70),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('যোগ করুন')),
        ],
      ),
    );
    if (preview != true) return;

    try {
      _message('${imported.length}টি চ্যানেল যোগ হচ্ছে…');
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
      _message('${imported.length}টি চ্যানেল যোগ হয়েছে। এখন চ্যানেলের নামে চাপলেই Live চালু হবে।');
    } catch (error) {
      _message('চ্যানেল যোগ করা যায়নি: $error');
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
      _message('সঠিক লাইভ লিংক দিন (http:// অথবা https://)।');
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
        title: Text(widget.adminMode ? 'চ্যানেল পরিচালনা' : 'লাইভ চ্যানেল',
            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
        actions: [
          if (widget.adminMode)
            IconButton(
              tooltip: 'Xtream সংযোগ',
              onPressed: () async {
                await Navigator.push(context, MaterialPageRoute(
                  builder: (_) => XtreamManagerScreen(adminToken: _adminToken),
                ));
              },
              icon: const Icon(Icons.cloud_sync, color: Colors.orangeAccent),
            ),
          IconButton(tooltip: 'রিফ্রেশ', onPressed: _loading ? null : _refreshRemote, icon: const Icon(Icons.refresh)),
        ],
      ),
      floatingActionButton: widget.adminMode
          ? FloatingActionButton.extended(
              backgroundColor: const Color(0xFFff6b00),
              onPressed: () => _showChannelForm(),
              icon: const Icon(Icons.add),
              label: const Text('নতুন চ্যানেল যোগ করুন'),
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
              Text('${_channels.length}টি চ্যানেল • ${countries.length - 1}টি দেশ',
                  style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
              Text(_remoteAvailable ? 'সার্ভারের চ্যানেল তালিকা' : 'সার্ভার সংযোগ নেই',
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
                  prefixIcon: Icon(Icons.search), hintText: 'চ্যানেল, দেশ বা ধরন খুঁজুন',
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
                  decoration: const InputDecoration(labelText: 'দেশ', isDense: true),
                )),
                const SizedBox(width: 8),
                Expanded(child: DropdownButtonFormField<String>(
                  value: _category, isExpanded: true,
                  dropdownColor: const Color(0xFF1c222d),
                  items: categories.map((value) => DropdownMenuItem(value: value, child: Text(value, overflow: TextOverflow.ellipsis))).toList(),
                  onChanged: (value) => setState(() => _category = value ?? 'All Categories'),
                  decoration: const InputDecoration(labelText: 'ধরন', isDense: true),
                )),
              ]),
              const SizedBox(height: 4),
              Wrap(spacing: 8, children: [
                if (widget.adminMode) ...[
                  OutlinedButton.icon(onPressed: _importM3u, icon: const Icon(Icons.playlist_add), label: const Text('M3U তালিকা যোগ করুন')),
                  OutlinedButton.icon(
                    onPressed: _checkingHealth ? null : _runChannelHealthCheck,
                    icon: _checkingHealth
                        ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.monitor_heart),
                    label: Text(_checkingHealth ? 'পরীক্ষা হচ্ছে...' : 'লাইভ লিংক পরীক্ষা'),
                  ),
                ],
                OutlinedButton.icon(
                  onPressed: () => setState(() => _favoritesOnly = !_favoritesOnly),
                  icon: Icon(_favoritesOnly ? Icons.favorite : Icons.favorite_border),
                  label: Text(_favoritesOnly ? 'সব চ্যানেল' : 'প্রিয় চ্যানেল'),
                ),
                OutlinedButton.icon(
                  onPressed: () => setState(() {
                    _country = 'All Countries'; _category = 'All Categories'; _search = ''; _searchController.clear();
                  }),
                  icon: const Icon(Icons.filter_alt_off), label: const Text('ফিল্টার মুছুন'),
                ),
              ]),
            ]),
          ),
          Expanded(
            child: visible.isEmpty
                ? const Center(child: Text('এই ফিল্টারে কোনো চ্যানেল পাওয়া যায়নি।', style: TextStyle(color: Colors.white54)))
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
                            return Text('${channel['country']} • ${channel['category']}\\nঅবস্থা: $status',
                              maxLines: 2, overflow: TextOverflow.ellipsis,
                              style: TextStyle(color: bad > 0 ? Colors.orangeAccent : Colors.white54, fontSize: 11));
                          }),
                          trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                            if (widget.adminMode)
                              IconButton(
                                tooltip: 'লাইভ লিংকের অবস্থা',
                                onPressed: () => _showChannelHealth(channel),
                                icon: const Icon(Icons.info_outline, color: Colors.lightBlueAccent),
                              ),
                            IconButton(
                              tooltip: 'প্রিয় তালিকায় রাখুন',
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
                                  PopupMenuItem(value: 'edit', child: Text('সম্পাদনা')),
                                  PopupMenuItem(value: 'delete', child: Text('মুছে ফেলুন')),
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
