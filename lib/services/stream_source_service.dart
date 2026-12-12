import 'dart:convert';
import 'dart:io';
import 'dart:math';


/// Read-only viewer access and authenticated admin access to per-match sources.
class StreamSourceService {
  static const String _baseUrl = String.fromEnvironment(
    'CRICKET_GURU_API_BASE_URL',
    defaultValue: '',
  );

  static Future<void> _setAdminHeaders(
    HttpClientRequest request,
    String adminToken,
  ) async {
    if (adminToken.isEmpty) {
      throw StateError('Admin session expired. Please sign in again.');
    }
    request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
  }

  static Future<String> loginAdmin({
    required String username,
    required String password,
  }) async {
    final uri = _endpoint('/v1/admin/auth/login');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.contentType = ContentType.json;
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      request.write(jsonEncode({'username': username.trim(), 'password': password}));
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode != HttpStatus.ok ||
          decoded is! Map<String, dynamic> ||
          decoded['access_token'] is! String ||
          (decoded['access_token'] as String).isEmpty) {
        final detail = decoded is Map ? decoded['detail'] : null;
        throw Exception(detail ?? 'Username অথবা Password সঠিক নয়।');
      }
      return decoded['access_token'] as String;
    } finally {
      client.close(force: true);
    }
  }

  static Uri _endpoint(String suffix) {
    if (_baseUrl.isEmpty) throw Exception('Server API URL is not configured.');
    final base = Uri.tryParse(_baseUrl);
    if (base == null || !base.hasAuthority ||
        (base.scheme != 'https' && base.scheme != 'http')) {
      throw Exception('Invalid server API URL.');
    }
    final queryIndex = suffix.indexOf('?');
    final pathSuffix = queryIndex < 0 ? suffix : suffix.substring(0, queryIndex);
    final queryParameters = queryIndex < 0
        ? null
        : Uri.splitQueryString(suffix.substring(queryIndex + 1));
    return base.replace(
      path: '${base.path.replaceFirst(RegExp(r'/+$'), '')}$pathSuffix',
      queryParameters: queryParameters,
    );
  }

  static Future<List<Map<String, dynamic>>> fetchNotifications({int limit = 50}) async {
    if (limit < 1 || limit > 100) {
      throw ArgumentError.value(limit, 'limit', 'Must be between 1 and 100.');
    }
    final uri = _endpoint('/v1/notifications?limit=$limit');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw Exception('Notification request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['notifications'] is! List) {
        throw const FormatException('Invalid notifications response.');
      }
      return (decoded['notifications'] as List).map((item) {
        if (item is! Map) throw const FormatException('Invalid notification item.');
        final record = Map<String, dynamic>.from(item);
        if (record['id'] is! int || record['title'] is! String ||
            record['body'] is! String || record['created_at'] is! String) {
          throw const FormatException('Invalid notification fields.');
        }
        return record;
      }).toList(growable: false);
    } finally {
      client.close(force: true);
    }
  }

  static String? _activeViewerSessionId;

  static String _viewerSessionId() {
    return _activeViewerSessionId ??= List.generate(
      32,
      (_) => Random.secure().nextInt(16).toRadixString(16),
    ).join();
  }

  static Future<Map<String, dynamic>> _viewerSessionRequest(
    String path, {
    String? matchId,
    bool includeSessionId = true,
  }) async {
    final uri = _endpoint(path);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 4));
      request.headers.contentType = ContentType.json;
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      request.write(jsonEncode({
        if (includeSessionId) 'session_id': _viewerSessionId(),
        if (matchId != null && matchId.isNotEmpty) 'match_id': matchId,
      }));
      final response = await request.close().timeout(const Duration(seconds: 5));
      final raw = await response.transform(utf8.decoder).join();
      final decoded = raw.isEmpty ? <String, dynamic>{} : jsonDecode(raw);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw Exception('Viewer session request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<void> heartbeatActiveViewer({String? matchId}) async {
    await _viewerSessionRequest('/v1/analytics/sessions/heartbeat', matchId: matchId);
  }

  static Future<void> endActiveViewerSession() async {
    final sessionId = _activeViewerSessionId;
    if (sessionId == null) return;
    _activeViewerSessionId = null;
    final uri = _endpoint('/v1/analytics/sessions/end');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 4));
      request.headers.contentType = ContentType.json;
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      request.write(jsonEncode({'session_id': sessionId}));
      final response = await request.close().timeout(const Duration(seconds: 5));
      await response.drain<void>();
    } catch (_) {
      // The 90-second server expiry remains the fallback if the app is terminated.
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchActiveViewerCount({String? matchId}) async {
    final suffix = matchId == null || matchId.isEmpty
        ? '/v1/analytics/active'
        : '/v1/analytics/active?match_id=${Uri.encodeQueryComponent(matchId)}';
    final uri = _endpoint(suffix);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 4));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 5));
      final raw = await response.transform(utf8.decoder).join();
      final decoded = raw.isEmpty ? <String, dynamic>{} : jsonDecode(raw);
      if (response.statusCode != 200 || decoded is! Map<String, dynamic>) {
        throw Exception('Active viewer count is unavailable.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<void> trackViewerEvent({
    required String eventName,
    String? matchId,
  }) async {
    const allowed = {'app_open', 'match_open', 'player_open'};
    if (!allowed.contains(eventName)) return;
    if (eventName == 'app_open' && matchId != null) return;
    if (eventName != 'app_open' && (matchId == null || matchId.isEmpty)) return;
    try {
      final uri = _endpoint('/v1/analytics/events');
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
      try {
        final request = await client.postUrl(uri).timeout(const Duration(seconds: 4));
        request.headers.contentType = ContentType.json;
        request.headers.set(HttpHeaders.acceptHeader, 'application/json');
        request.write(jsonEncode({
          'event_name': eventName,
          if (matchId != null) 'match_id': matchId,
        }));
        final response = await request.close().timeout(const Duration(seconds: 5));
        await response.drain<void>();
      } finally {
        client.close(force: true);
      }
    } catch (_) {
      // Analytics must never interrupt playback or normal app navigation.
    }
  }

  static Future<void> reportAppHealthEvent({
    required String eventType,
    String errorCode = '',
    String appVersion = '1.0.0+1',
  }) async {
    const allowed = {'app_start', 'flutter_fatal', 'platform_fatal'};
    if (!allowed.contains(eventType)) return;
    try {
      final uri = _endpoint('/v1/app-health/events');
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
      try {
        final request = await client.postUrl(uri).timeout(const Duration(seconds: 4));
        request.headers.contentType = ContentType.json;
        request.headers.set(HttpHeaders.acceptHeader, 'application/json');
        request.write(jsonEncode({
          'event_type': eventType,
          'error_code': errorCode,
          'app_version': appVersion,
        }));
        final response = await request.close().timeout(const Duration(seconds: 5));
        await response.drain<void>();
      } finally {
        client.close(force: true);
      }
    } catch (_) {
      // Diagnostics must never interrupt app startup or playback.
    }
  }

  static Future<Map<String, dynamic>> fetchAppHealthSummary({
    required String adminToken,
    int hours = 24,
  }) async {
    if (hours < 1 || hours > 720) {
      throw ArgumentError.value(hours, 'hours', 'Must be between 1 and 720.');
    }
    final result = await _priorityProposalRequest(
      _endpoint('/v1/app-health/summary?hours=$hours'),
      adminToken,
    );
    if (result['total_events'] is! int ||
        result['by_type'] is! List ||
        result['by_version'] is! List ||
        result['recent_errors'] is! List) {
      throw const FormatException('Invalid app health response.');
    }
    return result;
  }

  static Future<Map<String, dynamic>> fetchViewerAnalytics({
    required String adminToken,
    int hours = 24,
  }) async {
    if (hours < 1 || hours > 720) {
      throw ArgumentError.value(hours, 'hours', 'Must be between 1 and 720.');
    }
    final result = await _priorityProposalRequest(
      _endpoint('/v1/analytics/summary?hours=$hours'),
      adminToken,
    );
    if (result['total_events'] is! int ||
        result['by_event'] is! List ||
        result['top_matches'] is! List ||
        result['hourly'] is! List) {
      throw const FormatException('Invalid viewer analytics response.');
    }
    return result;
  }

  static Future<Map<String, dynamic>> fetchAppConfig() async {
    final uri = _endpoint('/v1/app-config');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw Exception('App configuration request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> ||
          decoded['app_name'] is! String ||
          decoded['home_message'] is! String ||
          decoded['maintenance_enabled'] is! bool ||
          decoded['maintenance_message'] is! String ||
          decoded['contact_email'] is! String ||
          decoded['telegram_url'] is! String ||
          decoded['update_url'] is! String ||
          decoded['copyright_text'] is! String) {
        throw const FormatException('Invalid app configuration response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> updateAppConfig({
    required String adminToken,
    required String appName,
    required String homeMessage,
    required bool maintenanceEnabled,
    required String maintenanceMessage,
    String contactEmail = '',
    String telegramUrl = '',
    String updateUrl = '',
  }) async {
    if (appName.trim().isEmpty || appName.trim().length > 40) {
      throw ArgumentError.value(appName, 'appName', 'App name must be 1–40 characters.');
    }
    if (homeMessage.trim().length > 160 || maintenanceMessage.trim().length > 160) {
      throw ArgumentError('App messages must be at most 160 characters.');
    }
    if (maintenanceEnabled && maintenanceMessage.trim().isEmpty) {
      throw ArgumentError('Enter a maintenance message before enabling the notice.');
    }
    return _priorityProposalRequest(
      _endpoint('/v1/app-config'),
      adminToken,
      method: 'PUT',
      body: {
        'app_name': appName.trim(),
        'home_message': homeMessage.trim(),
        'maintenance_enabled': maintenanceEnabled,
        'maintenance_message': maintenanceMessage.trim(),
        'contact_email': contactEmail.trim(),
        'telegram_url': telegramUrl.trim(),
        'update_url': updateUrl.trim(),
      },
    );
  }

  static Future<String> fetchCopyrightText() async {
    final result = await _fetchProviderJson('/v1/copyright');
    if (result['text'] is! String) {
      throw const FormatException('Invalid copyright response.');
    }
    return result['text'] as String;
  }

  static Future<Map<String, dynamic>> updateCopyrightText({
    required String adminToken,
    required String text,
  }) async {
    if (text.length > 20000) {
      throw ArgumentError.value(text.length, 'text', 'Copyright text must be at most 20,000 characters.');
    }
    return _priorityProposalRequest(
      _endpoint('/v1/copyright'),
      adminToken,
      method: 'PUT',
      body: {'text': text},
    );
  }

  static Future<Map<String, dynamic>> fetchAnnouncement() async {
    final uri = _endpoint('/v1/announcement');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw Exception('Announcement request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['text'] is! String ||
          decoded['enabled'] is! bool || decoded['link_url'] is! String) {
        throw const FormatException('Invalid announcement response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> updateAnnouncement({
    required String adminToken,
    required String text,
    required bool enabled,
    String linkUrl = '',
  }) async {
    if (text.trim().isEmpty || text.trim().length > 240) {
      throw ArgumentError.value(text, 'text', 'Announcement must be 1–240 characters.');
    }
    if (linkUrl.trim().isNotEmpty) {
      final uri = Uri.tryParse(linkUrl.trim());
      if (uri == null || !uri.hasAuthority ||
          (uri.scheme != 'https' && uri.scheme != 'http')) {
        throw ArgumentError.value(linkUrl, 'linkUrl', 'Use a valid HTTP or HTTPS URL.');
      }
    }
    return _priorityProposalRequest(
      _endpoint('/v1/announcement'),
      adminToken,
      method: 'PUT',
      body: {'text': text.trim(), 'enabled': enabled, 'link_url': linkUrl.trim()},
    );
  }

  static Future<List<Map<String, dynamic>>> fetchMatches({
    int limit = 100,
    int offset = 0,
    String? status,
  }) async {
    final page = await fetchMatchPage(limit: limit, offset: offset, status: status);
    return page['matches'] as List<Map<String, dynamic>>;
  }

  static Future<Map<String, dynamic>> fetchMatchPage({
    int limit = 40,
    int offset = 0,
    String? status,
  }) async {
    if (limit < 1 || limit > 200) {
      throw ArgumentError.value(limit, 'limit', 'Must be between 1 and 200.');
    }
    if (offset < 0 || offset > 5000) {
      throw ArgumentError.value(offset, 'offset', 'Must be between 0 and 5000.');
    }
    if (status != null && !{'upcoming', 'live', 'finished'}.contains(status)) {
      throw ArgumentError.value(status, 'status', 'Unsupported match status.');
    }
    final query = <String, String>{
      'limit': '$limit',
      'offset': '$offset',
      if (status != null) 'status': status,
    };
    final uri = _endpoint('/v1/matches?${Uri(queryParameters: query).query}');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Match catalogue request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['matches'] is! List) {
        throw const FormatException('Invalid match catalogue response.');
      }
      final records = (decoded['matches'] as List)
          .whereType<Map>()
          .map((item) => Map<String, dynamic>.from(item))
          .toList(growable: false);
      final rawPagination = decoded['pagination'];
      final pagination = rawPagination is Map
          ? Map<String, dynamic>.from(rawPagination)
          : <String, dynamic>{};
      return {
        'matches': records,
        'has_more': pagination['has_more'] == true,
        'limit': pagination['limit'] is int ? pagination['limit'] as int : limit,
        'offset': pagination['offset'] is int ? pagination['offset'] as int : offset,
      };
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> _fetchProviderJson(String path) async {
    final uri = _endpoint(path);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 12));
      final raw = await response.transform(utf8.decoder).join();
      final decoded = raw.isEmpty ? <String, dynamic>{} : jsonDecode(raw);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final detail = decoded is Map ? decoded['detail'] : null;
        throw Exception(detail ?? 'Sports data request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic>) {
        throw const FormatException('Invalid sports provider response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static String footballTeamLogoUrl(int teamId) =>
      _baseUrl.isEmpty ? '' : _endpoint('/v1/football/teams/$teamId/logo').toString();

  static Future<Map<String, dynamic>> fetchCricketFixtures(DateTime localDate) =>
      _fetchProviderJson('/v1/cricket/fixtures/${localDate.year.toString().padLeft(4, '0')}-${localDate.month.toString().padLeft(2, '0')}-${localDate.day.toString().padLeft(2, '0')}');

  static Future<Map<String, dynamic>> fetchCricketLive() =>
      _fetchProviderJson('/v1/cricket/live');

  static Future<Map<String, dynamic>> fetchFootballFixtures(DateTime localDate) =>
      _fetchProviderJson('/v1/football/fixtures/${localDate.year.toString().padLeft(4, '0')}-${localDate.month.toString().padLeft(2, '0')}-${localDate.day.toString().padLeft(2, '0')}');

  static Future<Map<String, dynamic>> upsertMatch({
    required String adminToken,
    required String id,
    required String title,
    String team1Name = '',
    String team2Name = '',
    required String sport,
    required String status,
    String? scheduledAt,
  }) {
    final normalizedId = id.trim();
    final normalizedTitle = title.trim();
    if (normalizedId.isEmpty || normalizedId.length > 180 ||
        normalizedTitle.isEmpty || normalizedTitle.length > 240) {
      throw ArgumentError('Match ID or title is invalid.');
    }
    if (!{'upcoming', 'live', 'finished'}.contains(status)) {
      throw ArgumentError.value(status, 'status', 'Unsupported match status.');
    }
    if (status == 'upcoming' && (scheduledAt == null || scheduledAt.isEmpty)) {
      throw ArgumentError('Upcoming matches require a kickoff timestamp.');
    }
    return _priorityProposalRequest(
      _endpoint('/v1/matches'),
      adminToken,
      method: 'PUT',
      body: {
        'id': normalizedId,
        'title': normalizedTitle,
        'team1_name': team1Name.trim(),
        'team2_name': team2Name.trim(),
        'sport': sport.trim(),
        'status': status,
        'scheduled_at': scheduledAt,
        'finished_at': null,
        // Stream URLs are managed separately and must pass source approval.
        'stream_url': '',
      },
    );
  }

  static Future<Map<String, dynamic>> updateMatchData({
    required String adminToken,
    required String matchId,
    required Map<String, dynamic> data,
  }) async {
    final id = matchId.trim();
    if (id.isEmpty || id.length > 128) {
      throw ArgumentError.value(matchId, 'matchId', 'Invalid match ID.');
    }
    final uri = _endpoint('/v1/matches/${Uri.encodeComponent(id)}/data');
    return _priorityProposalRequest(
      uri,
      adminToken,
      method: 'PUT',
      body: data,
    );
  }

  static Future<Map<String, dynamic>> fetchMatchDetails(String matchId) async {
    final normalizedId = matchId.trim();
    if (normalizedId.isEmpty || normalizedId.length > 128) {
      throw ArgumentError.value(matchId, 'matchId', 'Invalid match ID.');
    }
    final encodedId = Uri.encodeComponent(normalizedId);
    final uri = _endpoint('/v1/matches/$encodedId/details');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final detail = decoded is Map ? decoded['detail'] : null;
        throw Exception(detail ?? 'Match details request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['match'] is! Map) {
        throw const FormatException('Invalid match details response.');
      }
      return Map<String, dynamic>.from(decoded['match'] as Map);
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchMatchUpdates({
    required DateTime since,
    int limit = 200,
    int offset = 0,
  }) async {
    if (limit < 1 || limit > 200 || offset < 0 || offset > 5000) {
      throw ArgumentError('Match update page bounds are invalid.');
    }
    final cursor = since.toUtc().toIso8601String();
    final query = Uri(queryParameters: {
      'since': cursor, 'limit': '$limit', 'offset': '$offset',
    }).query;
    final uri = _endpoint('/v1/matches/updates?$query');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Match update request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['matches'] is! List) {
        throw const FormatException('Invalid match updates response.');
      }
      return {
        'matches': (decoded['matches'] as List)
            .whereType<Map>()
            .map((item) => Map<String, dynamic>.from(item))
            .toList(growable: false),
        'has_more': decoded['has_more'] == true,
        'offset': decoded['offset'] is int ? decoded['offset'] as int : offset,
      };
    } finally {
      client.close(force: true);
    }
  }

  static Future<List<Map<String, String>>> fetchPreviewSourceRecords(String matchId) async {
    if (_baseUrl.isEmpty) return const [];
    final uri = _endpoint('/v1/matches/${Uri.encodeComponent(matchId)}/preview-streams');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 8));
      if (response.statusCode != HttpStatus.ok) return const [];
      final body = await response.transform(utf8.decoder).join();
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic> ||
          decoded['match_id'] != matchId || decoded['sources'] is! List ||
          decoded['preview_available'] != true) return const [];
      final records = <Map<String, String>>[];
      for (final item in decoded['sources'] as List) {
        if (item is! Map<String, dynamic> || item['health'] != 'healthy') continue;
        final rawUrl = item['url'];
        final rawId = item['source_id'];
        final parsed = rawUrl is String ? Uri.tryParse(rawUrl.trim()) : null;
        if (parsed == null || rawId is! String || rawId.isEmpty ||
            !(parsed.scheme == 'http' || parsed.scheme == 'https') || parsed.host.isEmpty) continue;
        final record = <String, String>{'source_id': rawId, 'url': parsed.toString()};
        final qualities = item['quality_urls'];
        if (qualities is Map) {
          for (final entry in qualities.entries) {
            if (entry.key is String && entry.value is String &&
                const {'240p','360p','480p','720p','1080p'}.contains(entry.key)) {
              final q = Uri.tryParse((entry.value as String).trim());
              if (q != null && (q.scheme == 'http' || q.scheme == 'https') && q.host.isNotEmpty) {
                record['quality:${entry.key}'] = q.toString();
              }
            }
          }
        }
        records.add(record);
      }
      return records.take(10).toList(growable: false);
    } catch (_) {
      return const [];
    } finally {
      client.close(force: true);
    }
  }

  static Future<List<Map<String, String>>> fetchHealthySourceRecords(String matchId) async {
    if (_baseUrl.isEmpty) return const [];
    Uri uri;
    try {
      uri = _endpoint('/v1/matches/${Uri.encodeComponent(matchId)}/streams');
    } catch (_) {
      return const [];
    }
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 8));
      if (response.statusCode != HttpStatus.ok) return const [];
      final body = await response.transform(utf8.decoder).join();
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic> ||
          decoded['match_id'] != matchId ||
          decoded['sources'] is! List) return const [];
      final records = <Map<String, String>>[];
      final seen = <String>{};
      for (final item in decoded['sources'] as List) {
        if (item is! Map<String, dynamic> || item['health'] != 'healthy') continue;
        final rawUrl = item['url'];
        final rawId = item['source_id'];
        if (rawUrl is! String || rawId is! String || rawId.isEmpty) continue;
        final parsed = Uri.tryParse(rawUrl.trim());
        if (parsed != null &&
            (parsed.scheme == 'https' || parsed.scheme == 'http') &&
            parsed.host.isNotEmpty && seen.add(parsed.toString())) {
          final record = <String, String>{
            'source_id': rawId,
            'url': parsed.toString(),
          };
          // Keep the server's exact-match Player evidence with each candidate.
          for (final key in const [
            'source_quality_score',
            'source_quality_samples',
            'priority',
          ]) {
            final value = item[key];
            if (value is num) record[key] = value.toString();
          }
          final rawQualities = item['quality_urls'];
          if (rawQualities is Map) {
            for (final entry in rawQualities.entries) {
              final label = entry.key;
              final qualityUrl = entry.value;
              if (label is String &&
                  const {'240p', '360p', '480p', '720p', '1080p'}.contains(label) &&
                  qualityUrl is String) {
                final qualityUri = Uri.tryParse(qualityUrl.trim());
                if (qualityUri != null &&
                    (qualityUri.scheme == 'https' || qualityUri.scheme == 'http') &&
                    qualityUri.host.isNotEmpty) {
                  record['quality:$label'] = qualityUri.toString();
                }
              }
            }
          }
          records.add(record);
        }
      }
      return records.take(10).toList(growable: false);
    } catch (_) {
      return const [];
    } finally {
      client.close(force: true);
    }
  }

  static Future<List<String>> fetchHealthySources(String matchId) async =>
      (await fetchHealthySourceRecords(matchId))
          .map((record) => record['url']!)
          .toList(growable: false);

  static Future<void> reportPlaybackFeedback({
    required String matchId,
    required String sourceId,
    required String event,
    String errorCode = '',
    int? durationMs,
  }) async {
    if (_baseUrl.isEmpty) return;
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/${Uri.encodeComponent(sourceId)}/playback-feedback',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 4);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 5));
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode({
        'event': event,
        'error_code': errorCode,
        if (durationMs != null) 'duration_ms': durationMs,
      }));
      final response = await request.close().timeout(const Duration(seconds: 6));
      await response.drain<void>();
    } catch (_) {
      // Playback must never be interrupted by telemetry failure.
    } finally {
      client.close(force: true);
    }
  }

  static Future<void> reportRuntimeEvent({
    required String matchId,
    required String sourceId,
    required String event,
    String detailCode = '',
    int? durationMs,
  }) async {
    if (_baseUrl.isEmpty || sourceId.isEmpty) return;
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/${Uri.encodeComponent(sourceId)}/runtime-event',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 4));
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode({
        'event': event,
        'detail_code': detailCode,
        if (durationMs != null) 'duration_ms': durationMs.clamp(0, 600000),
      }));
      final response = await request.close().timeout(const Duration(seconds: 5));
      await response.drain<void>();
    } catch (_) {
      // Runtime telemetry is best-effort and must never interrupt playback.
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchRuntimeTimeline({
    required String matchId,
    required String adminToken,
    int limit = 100,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/runtime-timeline?limit=$limit',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 4);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 5));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 7));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Runtime timeline request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['match_id'] != matchId ||
          decoded['events'] is! List) {
        throw Exception('Invalid runtime timeline response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> adminRequest({
    required String matchId,
    required String adminToken,
    String? sourceId,
    String? label,
    String? url,
    int priority = 100,
    bool approved = false,
    String sourceType = 'live',
    Map<String, String> qualityUrls = const {},
  }) async {
    final suffix = sourceId == null
        ? '/v1/matches/${Uri.encodeComponent(matchId)}/streams/admin'
        : '/v1/matches/${Uri.encodeComponent(matchId)}/streams';
    final uri = _endpoint(suffix);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = sourceId == null
          ? await client.getUrl(uri).timeout(const Duration(seconds: 6))
          : await client.postUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (sourceId != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode({
          'source_id': sourceId,
          'label': label,
          'url': url,
          'priority': priority,
          'approved': approved,
          'source_type': sourceType,
          'quality_urls': qualityUrls,
        }));
      }
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Server request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> importMatchM3uPlaylist({
    required String matchId,
    required String adminToken,
    String? content,
    String? playlistUrl,
  }) {
    final hasContent = content != null && content.trim().isNotEmpty;
    final hasUrl = playlistUrl != null && playlistUrl.trim().isNotEmpty;
    if (hasContent == hasUrl || (content?.length ?? 0) > 2000000 ||
        (playlistUrl?.length ?? 0) > 2048) {
      throw ArgumentError('Provide exactly one M3U URL or playlist content (maximum 2 MB).');
    }
    return _priorityProposalRequest(
      _endpoint('/v1/matches/${Uri.encodeComponent(matchId)}/streams/import-playlist'),
      adminToken,
      method: 'POST',
      body: {
        if (hasContent) 'content': content,
        if (hasUrl) 'playlist_url': playlistUrl,
        'priority_start': 100,
      },
    );
  }

  static Future<Map<String, dynamic>> fetchMatchAutoLive({
    required String matchId,
    required String adminToken,
  }) {
    return _priorityProposalRequest(
      _endpoint('/v1/matches/${Uri.encodeComponent(matchId)}/auto-live'),
      adminToken,
    );
  }

  static Future<Map<String, dynamic>> setMatchAutoLive({
    required String matchId,
    required String adminToken,
    required bool enabled,
  }) {
    return _priorityProposalRequest(
      _endpoint('/v1/matches/${Uri.encodeComponent(matchId)}/auto-live'),
      adminToken,
      method: 'POST',
      body: {'enabled': enabled},
    );
  }

  static Future<Map<String, dynamic>> fetchChannelHealthAdmin({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/channels/health/admin');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 12));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Channel health request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['channels'] is! List) {
        throw const FormatException('Invalid channel health response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> checkChannelHealthNow({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/channels/health/check');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 20));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Channel health check failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchServerEvents({
    required String adminToken,
    int limit = 100,
  }) async {
    if (limit < 1 || limit > 200) {
      throw ArgumentError.value(limit, 'limit', 'Must be between 1 and 200.');
    }
    final result = await _priorityProposalRequest(
      _endpoint('/v1/events?limit=$limit'),
      adminToken,
    );
    if (result['events'] is! List) {
      throw const FormatException('Invalid server events response.');
    }
    return result;
  }

  static Future<Map<String, dynamic>> fetchNotificationStatus({
    required String adminToken,
  }) async {
    final result = await _priorityProposalRequest(
      _endpoint('/v1/notifications/status'),
      adminToken,
      method: 'GET',
    );
    if (result['provider'] != 'firebase_cloud_messaging' ||
        result['configured'] is! bool ||
        result['inbox_count'] is! int) {
      throw const FormatException('Invalid notification delivery status.');
    }
    return result;
  }

  static Future<Map<String, dynamic>> sendPushNotification({
    required String adminToken,
    required String title,
    required String body,
  }) async {
    if (title.trim().isEmpty || title.trim().length > 120) {
      throw ArgumentError.value(title, 'title', 'Title must be 1–120 characters.');
    }
    if (body.trim().isEmpty || body.trim().length > 500) {
      throw ArgumentError.value(body, 'body', 'Message must be 1–500 characters.');
    }
    return _priorityProposalRequest(
      _endpoint('/v1/notifications/send'),
      adminToken,
      method: 'POST',
      body: {'title': title.trim(), 'body': body.trim()},
    );
  }

  static Future<Map<String, dynamic>> fetchBotStatus({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/bot/status');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Bot status request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['recent_events'] is! List) {
        throw const FormatException('Invalid bot status response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> controlBot({
    required String adminToken,
    required String action,
  }) async {
    if (!const {'start', 'stop', 'maintenance_on', 'maintenance_off'}.contains(action)) {
      throw ArgumentError.value(action, 'action', 'Unsupported bot control action.');
    }
    final uri = _endpoint('/v1/bot/control');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode({'action': action}));
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Bot control failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchServerHealth() async {
    final uri = _endpoint('/health');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 8));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw Exception('Health check failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['status'] != 'ok') {
        throw const FormatException('Unexpected server health response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchStreamHealthSummary({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/streams/health-summary');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Stream health request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['sources'] is! List) {
        throw const FormatException('Invalid stream health response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchRecoveryPerformance({
    required String adminToken,
    int hours = 12,
  }) async {
    if (hours < 1 || hours > 12) {
      throw ArgumentError.value(hours, 'hours', 'Must be between 1 and 12.');
    }
    final uri = _endpoint('/v1/streams/recovery-performance?hours=$hours');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Recovery performance request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> ||
          decoded['player'] is! Map || decoded['playback_feedback'] is! Map) {
        throw const FormatException('Invalid recovery performance response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchFailureAnalytics({
    required String adminToken,
    int hours = 12,
  }) async {
    if (hours < 1 || hours > 12) {
      throw ArgumentError.value(hours, 'hours', 'Must be between 1 and 12.');
    }
    final uri = _endpoint('/v1/streams/failure-analytics?hours=$hours');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Analytics request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic>) {
        throw const FormatException('Invalid analytics response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchMatchStreamRecommendations({
    required String matchId,
    required String adminToken,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/recommendations',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 20));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Match stream recommendations failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['recommendations'] is! List) {
        throw const FormatException('Invalid match stream recommendations response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchMatchRecoveryQualityReport({
    required String matchId,
    required String adminToken,
    int hours = 12,
  }) async {
    if (hours < 1 || hours > 12) {
      throw ArgumentError.value(hours, 'hours', 'Must be between 1 and 12.');
    }
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/recovery-report?hours=$hours',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Match recovery report failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> ||
          decoded['match_id'] != matchId ||
          decoded['summary'] is! Map ||
          decoded['sources'] is! List ||
          decoded['hourly'] is! List) {
        throw const FormatException('Invalid match recovery report response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchMatchQualityComparison({
    required String matchId,
    required String adminToken,
    int hours = 12,
  }) async {
    if (hours < 1 || hours > 12) {
      throw ArgumentError.value(hours, 'hours', 'Must be between 1 and 12');
    }
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/quality-comparison?hours=$hours',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 20));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Match quality comparison failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> ||
          decoded['comparison_scope'] != 'exact_match_only' ||
          decoded['sources'] is! List) {
        throw const FormatException('Invalid match quality comparison response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> fetchReliabilityAlerts({
    required String adminToken,
    String status = 'open',
    int limit = 100,
  }) async {
    const allowed = {'open', 'acknowledged', 'resolved', 'all'};
    if (!allowed.contains(status)) {
      throw ArgumentError.value(status, 'status', 'Unsupported alert status');
    }
    final boundedLimit = limit.clamp(1, 200);
    final uri = _endpoint(
      '/v1/streams/reliability-alerts?status=$status&limit=$boundedLimit',
    );
    return _priorityProposalRequest(uri, adminToken);
  }

  static Future<Map<String, dynamic>> checkReliabilityAlertsNow({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/streams/reliability-alerts/check');
    return _priorityProposalRequest(uri, adminToken, method: 'POST');
  }

  static Future<Map<String, dynamic>> acknowledgeReliabilityAlert({
    required String alertId,
    required String adminToken,
  }) async {
    final uri = _endpoint(
      '/v1/streams/reliability-alerts/${Uri.encodeComponent(alertId)}/acknowledge',
    );
    return _priorityProposalRequest(uri, adminToken, method: 'POST');
  }

  static Future<Map<String, dynamic>> createPriorityProposal({
    required String matchId,
    required String adminToken,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/priority-proposals',
    );
    return _priorityProposalRequest(uri, adminToken, method: 'POST');
  }

  static Future<Map<String, dynamic>> fetchPriorityProposals({
    required String matchId,
    required String adminToken,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/priority-proposals',
    );
    return _priorityProposalRequest(uri, adminToken);
  }

  static Future<Map<String, dynamic>> decidePriorityProposal({
    required String matchId,
    required String proposalId,
    required String adminToken,
    required bool approve,
    String note = '',
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/priority-proposals/'
      '${Uri.encodeComponent(proposalId)}/decision',
    );
    return _priorityProposalRequest(
      uri,
      adminToken,
      method: 'POST',
      body: {'decision': approve ? 'approve' : 'reject', 'note': note},
    );
  }

  static Future<Map<String, dynamic>> fetchTelegramStatus({
    required String adminToken,
  }) async {
    return _priorityProposalRequest(
      _endpoint('/v1/telegram/status'),
      adminToken,
    );
  }

  static Future<Map<String, dynamic>> sendTelegramTest({
    required String adminToken,
  }) async {
    return _priorityProposalRequest(
      _endpoint('/v1/telegram/test'),
      adminToken,
      method: 'POST',
    );
  }

  static Future<Map<String, dynamic>> fetchDailyTelegramReports({
    required String adminToken,
    int limit = 20,
  }) async {
    if (limit < 1 || limit > 100) {
      throw ArgumentError.value(limit, 'limit', 'Must be between 1 and 100.');
    }
    final result = await _priorityProposalRequest(
      _endpoint('/v1/telegram/daily-reports?limit=$limit'),
      adminToken,
    );
    if (result['reports'] is! List ||
        result['delivery_health'] is! String) {
      throw const FormatException('Invalid daily Telegram report status.');
    }
    return result;
  }

  static Future<Map<String, dynamic>> fetchWorkerSlowPhaseAlerts({
    required String adminToken,
    int limit = 50,
  }) async {
    if (limit < 1 || limit > 100) {
      throw ArgumentError.value(limit, 'limit', 'Must be between 1 and 100.');
    }
    final result = await _priorityProposalRequest(
      _endpoint('/v1/telegram/notification-outbox?limit=$limit'),
      adminToken,
    );
    if (result['alerts'] is! List ||
        result['delivery_health'] is! String) {
      throw const FormatException('Invalid worker alert delivery status.');
    }
    return result;
  }

  static Future<Map<String, dynamic>> requestDailyTelegramReport({
    required String adminToken,
    String? reportDate,
    bool resend = false,
  }) async {
    if (reportDate != null &&
        !RegExp(r'^\d{4}-\d{2}-\d{2}$').hasMatch(reportDate)) {
      throw ArgumentError.value(reportDate, 'reportDate', 'Use YYYY-MM-DD.');
    }
    return _priorityProposalRequest(
      _endpoint('/v1/telegram/daily-reports/request'),
      adminToken,
      method: 'POST',
      body: {
        if (reportDate != null) 'report_date': reportDate,
        'resend': resend,
      },
    );
  }

  static Future<Map<String, dynamic>> _priorityProposalRequest(
    Uri uri,
    String adminToken, {
    String method = 'GET',
    Map<String, dynamic>? body,
  }) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = method == 'POST'
          ? await client.postUrl(uri).timeout(const Duration(seconds: 6))
          : method == 'PUT'
              ? await client.putUrl(uri).timeout(const Duration(seconds: 6))
              : await client.getUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (body != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(body));
      }
      final response = await request.close().timeout(const Duration(seconds: 20));
      final responseBody = await response.transform(utf8.decoder).join();
      final decoded = responseBody.isEmpty ? <String, dynamic>{} : jsonDecode(responseBody);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Priority proposal request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }


  static Future<Map<String, dynamic>> simulateMatchStreamFailure({
    required String matchId,
    required String adminToken,
    required String scenario,
  }) async {
    const scenarios = {
      'network_timeout',
      'http_5xx',
      'buffering_timeout',
      'decoder_error',
    };
    if (!scenarios.contains(scenario)) {
      throw ArgumentError.value(scenario, 'scenario', 'Unsupported simulation scenario');
    }
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/simulate-failure',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.contentType = ContentType.json;
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      request.write(jsonEncode({'scenario': scenario}));
      final response = await request.close().timeout(const Duration(seconds: 15));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Failure simulation failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> ||
          decoded['dry_run'] != true ||
          decoded['mutations'] != false ||
          decoded['scope'] != 'exact_match_only') {
        throw const FormatException('Invalid or unsafe simulation response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> checkMatchStreamsNow({
    required String matchId,
    required String adminToken,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/check-now',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.postUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 45));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Match stream recheck failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic> || decoded['sources'] is! List) {
        throw const FormatException('Invalid match stream recheck response.');
      }
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> deleteSource({
    required String matchId,
    required String sourceId,
    required String adminToken,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/${Uri.encodeComponent(sourceId)}',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.deleteUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Source delete failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> controlSource({
    required String matchId,
    required String sourceId,
    required String adminToken,
    bool? enabled,
    bool? approved,
    int? priority,
  }) async {
    final uri = _endpoint(
      '/v1/matches/${Uri.encodeComponent(matchId)}/streams/${Uri.encodeComponent(sourceId)}',
    );
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.patchUrl(uri).timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode({
        if (enabled != null) 'enabled': enabled,
        if (approved != null) 'approved': approved,
        if (priority != null) 'priority': priority,
      }));
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Server request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }
  static Future<Map<String, dynamic>> _brandingRequest({
    required String path,
    required String adminToken,
    required Map<String, dynamic> body,
    String method = 'POST',
  }) async {
    final uri = _endpoint(path);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 8);
    try {
      final request = await client.openUrl(method, uri).timeout(const Duration(seconds: 10));
      await _setAdminHeaders(request, adminToken);
      request.headers.contentType = ContentType.json;
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      request.write(jsonEncode(body));
      final response = await request.close().timeout(const Duration(seconds: 90));
      final raw = await response.transform(utf8.decoder).join().timeout(const Duration(seconds: 90));
      final decoded = raw.isEmpty ? <String, dynamic>{} : jsonDecode(raw);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'AI branding request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> _discoveryFeedRequest({
    required String path,
    required String adminToken,
    String method = 'GET',
    Map<String, dynamic>? body,
  }) async {
    final uri = _endpoint(path);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await (() async {
        switch (method) {
          case 'POST': return client.postUrl(uri);
          case 'PATCH': return client.patchUrl(uri);
          case 'DELETE': return client.deleteUrl(uri);
          default: return client.getUrl(uri);
        }
      })().timeout(const Duration(seconds: 6));
      await _setAdminHeaders(request, adminToken);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (body != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(body));
      }
      final response = await request.close().timeout(const Duration(seconds: 12));
      final raw = await response.transform(utf8.decoder).join();
      final decoded = raw.isEmpty ? <String, dynamic>{} : jsonDecode(raw);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Discovery feed request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

  static Future<List<Map<String, dynamic>>> fetchDiscoveredStreamSources({
    required String adminToken,
    String status = 'pending',
    int limit = 100,
  }) async {
    if (!{'pending', 'accepted', 'rejected', 'all'}.contains(status)) {
      throw ArgumentError.value(status, 'status');
    }
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/sources/admin?status=$status&limit=${limit.clamp(1, 500)}',
      adminToken: adminToken,
    );
    final raw = result['sources'];
    if (raw is! List) throw const FormatException('Invalid discovered source queue.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> approveDiscoveredStreamSource({
    required String adminToken,
    required String discoveryId,
  }) {
    if (!RegExp(r'^[a-f0-9]{32}
    required String adminToken,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/feeds/admin', adminToken: adminToken,
    );
    final raw = result['feeds'];
    if (raw is! List) throw const FormatException('Invalid discovery feed response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> createDiscoveryFeed({
    required String adminToken,
    required String url,
    required String feedType,
    required String provider,
    required String country,
    int scanIntervalMinutes = 5,
    int retryAttempts = 1,
    bool autoPauseEnabled = true,
    int failureThreshold = 3,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin', adminToken: adminToken, method: 'POST',
    body: {
      'url': url, 'feed_type': feedType, 'provider': provider,
      'country': country, 'enabled': true,
      'scan_interval_minutes': scanIntervalMinutes, 'retry_attempts': retryAttempts,
      'auto_pause_enabled': autoPauseEnabled, 'failure_threshold': failureThreshold,
    },
  );

  static Future<Map<String, dynamic>> updateDiscoveryFeed({
    required String adminToken,
    required String feedId,
    required Map<String, dynamic> changes,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}',
    adminToken: adminToken, method: 'PATCH', body: changes,
  );

  static Future<Map<String, dynamic>> deleteDiscoveryFeed({
    required String adminToken,
    required String feedId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}',
    adminToken: adminToken, method: 'DELETE',
  );

  static Future<Map<String, dynamic>> fetchMatchSourceReadiness({
    required String adminToken,
    required String matchId,
    int target = 5,
  }) => _discoveryFeedRequest(
    path: '/v1/matches/${Uri.encodeComponent(matchId)}/source-readiness?target=$target',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDiscoveredSources({
    required String adminToken,
    String status = 'pending',
    int limit = 100,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/sources/admin?status=${Uri.encodeQueryComponent(status)}&limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['sources'];
    if (raw is! List) throw const FormatException('Invalid discovery source response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> reviewDiscoveredSource({
    required String adminToken,
    required String discoveryId,
    required String decision,
    String note = '',
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/sources/${Uri.encodeComponent(discoveryId)}/review',
    adminToken: adminToken,
    method: 'POST',
    body: {'decision': decision, 'note': note},
  );

  static Future<Map<String, dynamic>> registerAcceptedDiscoverySource({
    required String adminToken,
    required String discoveryId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/sources/${Uri.encodeComponent(discoveryId)}/register',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> scanDiscoveryFeedNow({
    required String adminToken,
    required String feedId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}/scan',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<List<Map<String, dynamic>>> fetchDiscoveryFeedHistory({
    required String adminToken,
    String? feedId,
    int limit = 50,
  }) async {
    final query = <String, String>{'limit': limit.toString()};
    if (feedId != null && feedId.isNotEmpty) query['feed_id'] = feedId;
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/feeds/admin/history?${Uri(queryParameters: query).query}',
      adminToken: adminToken,
    );
    final raw = result['runs'];
    if (raw is! List) throw const FormatException('Invalid feed history response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }


  static Future<Map<String, dynamic>> fetchDatabaseBackupHealth({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/backup-health',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackups({
    required String adminToken,
    int limit = 20,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backups?limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['backups'];
    if (raw is! List) throw const FormatException('Invalid database backup response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> createDatabaseBackup({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/backups',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> restoreDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/restore',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<List<Map<String, dynamic>>> fetchOffsiteDatabaseBackups({
    required String adminToken,
    int limit = 50,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/offsite-backups?limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['backups'];
    if (raw is! List) throw const FormatException('Invalid off-site backup response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> verifyOffsiteDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/verify-offsite',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<Map<String, dynamic>> fetchApiPerformance({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/api-performance',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> fetchMatchStatusAutomation({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/match-status-automation',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> updateMatchStatusAutomation({
    required String adminToken,
    required bool enabled,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/match-status-automation',
    adminToken: adminToken,
    method: 'PUT',
    body: {'enabled': enabled},
  );

  static Future<Map<String, dynamic>> fetchLiveScoreProviderConfig({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/live-score-provider',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> testLiveScoreProviderConnection({
    required String adminToken,
    required String endpointUrl,
    String accessToken = '',
  }) {
    final parsed = Uri.tryParse(endpointUrl.trim());
    if (parsed == null || parsed.scheme != 'https' || !parsed.hasAuthority ||
        parsed.userInfo.isNotEmpty || parsed.query.isNotEmpty || parsed.fragment.isNotEmpty) {
      throw ArgumentError.value(endpointUrl, 'endpointUrl', 'Use a fixed HTTPS endpoint URL.');
    }
    if (accessToken.length > 512) {
      throw ArgumentError.value(accessToken, 'accessToken', 'Token is too long.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/live-score-provider/test',
      adminToken: adminToken,
      method: 'POST',
      body: {
        'endpoint_url': endpointUrl.trim(),
        'access_token': accessToken,
      },
    );
  }

  static Future<Map<String, dynamic>> updateLiveScoreProviderConfig({
    required String adminToken,
    required String endpointUrl,
    required bool enabled,
    String accessToken = '',
  }) {
    final parsed = Uri.tryParse(endpointUrl.trim());
    if (parsed == null || parsed.scheme != 'https' || !parsed.hasAuthority ||
        parsed.userInfo.isNotEmpty || parsed.query.isNotEmpty || parsed.fragment.isNotEmpty) {
      throw ArgumentError.value(endpointUrl, 'endpointUrl', 'Use a fixed HTTPS endpoint URL.');
    }
    if (accessToken.length > 512) {
      throw ArgumentError.value(accessToken, 'accessToken', 'Token is too long.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/live-score-provider',
      adminToken: adminToken,
      method: 'PUT',
      body: {
        'endpoint_url': endpointUrl.trim(),
        'enabled': enabled,
        'access_token': accessToken,
      },
    );
  }

  static Future<Map<String, dynamic>> fetchWebSearchDiscoveryStatus({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/web-search-discovery',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> fetchSecurityStatus({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/security/status',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> setEmergencyLock({
    required String adminToken,
    required bool locked,
  }) => _discoveryFeedRequest(
    path: locked ? '/v1/security/emergency-lock' : '/v1/security/emergency-unlock',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> fetchProductionReadiness({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/production-readiness',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackupAlerts({
    required String adminToken,
    String status = 'all',
    int limit = 50,
  }) async {
    const allowed = {'open', 'acknowledged', 'resolved', 'all'};
    if (!allowed.contains(status)) throw ArgumentError.value(status, 'status');
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts?status=$status&limit=${limit.clamp(1, 200)}',
      adminToken: adminToken,
    );
    final raw = result['alerts'];
    if (raw is! List) throw const FormatException('Invalid backup alert response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> updateDatabaseBackupAlert({
    required String adminToken,
    required String alertId,
    required String action,
  }) {
    if (!RegExp(r'^[a-f0-9]{64}$').hasMatch(alertId) ||
        !{'acknowledge', 'resolve'}.contains(action)) {
      throw ArgumentError('Invalid backup alert action or ID.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts/$alertId/$action',
      adminToken: adminToken,
      method: 'POST',
    );
  }

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackupAlertHistory({
    required String adminToken,
    required String alertId,
  }) async {
    if (!RegExp(r'^[a-f0-9]{64}$').hasMatch(alertId)) {
      throw ArgumentError.value(alertId, 'alertId', 'Invalid backup alert ID');
    }
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts/$alertId/history',
      adminToken: adminToken,
    );
    final raw = result['history'];
    if (raw is! List) throw const FormatException('Invalid backup alert history response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> verifyLocalDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/verify-local',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<Map<String, dynamic>> preflightDatabaseRestore({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/restore-preflight',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );



  static Future<Map<String, dynamic>> resolveMatchBranding({
    required String adminToken,
    required String matchId,
    required String title,
    required String team1Name,
    required String team2Name,
    required String sport,
  }) => _brandingRequest(
    path: '/v1/branding/resolve',
    adminToken: adminToken,
    method: 'POST',
    body: {
      'match_id': matchId,
      'title': title.trim(),
      'team1_name': team1Name.trim(),
      'team2_name': team2Name.trim(),
      'sport': sport.trim(),
    },
  );

  static Future<Map<String, dynamic>> saveManualMatchBranding({
    required String adminToken,
    required String matchId,
    required String asset,
    String imageUrl = '',
    String imageData = '',
  }) {
    if (!{'team1', 'team2', 'tournament'}.contains(asset)) {
      throw ArgumentError.value(asset, 'asset');
    }
    return _brandingRequest(
      path: '/v1/branding/$matchId/manual',
      adminToken: adminToken,
      method: 'PUT',
      body: {
        'asset': asset,
        'image_url': imageUrl.trim(),
        'image_data': imageData,
      },
    );
  }

  static Future<Map<String, dynamic>> clearManualMatchBranding({
    required String adminToken,
    required String matchId,
    required String asset,
  }) {
    if (!{'team1', 'team2', 'tournament'}.contains(asset)) {
      throw ArgumentError.value(asset, 'asset');
    }
    return _brandingRequest(
      path: '/v1/branding/$matchId/manual/$asset',
      adminToken: adminToken,
      method: 'DELETE',
      body: const {},
    );
  }

  static Future<Map<String, dynamic>> approveMatchBranding({
    required String adminToken,
    required String matchId,
    required bool approved,
  }) => _discoveryFeedRequest(
    path: '/v1/branding/$matchId/approval',
    adminToken: adminToken,
    method: 'POST',
    body: {'approved': approved},
  );


}
).hasMatch(discoveryId)) {
      throw ArgumentError.value(discoveryId, 'discoveryId');
    }
    return _discoveryFeedRequest(
      path: '/v1/discovery/sources/$discoveryId/approve',
      adminToken: adminToken,
      method: 'POST',
    );
  }

  static Future<Map<String, dynamic>> deleteDiscoveredStreamSource({
    required String adminToken,
    required String discoveryId,
  }) {
    if (!RegExp(r'^[a-f0-9]{32}
    required String adminToken,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/feeds/admin', adminToken: adminToken,
    );
    final raw = result['feeds'];
    if (raw is! List) throw const FormatException('Invalid discovery feed response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> createDiscoveryFeed({
    required String adminToken,
    required String url,
    required String feedType,
    required String provider,
    required String country,
    int scanIntervalMinutes = 5,
    int retryAttempts = 1,
    bool autoPauseEnabled = true,
    int failureThreshold = 3,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin', adminToken: adminToken, method: 'POST',
    body: {
      'url': url, 'feed_type': feedType, 'provider': provider,
      'country': country, 'enabled': true,
      'scan_interval_minutes': scanIntervalMinutes, 'retry_attempts': retryAttempts,
      'auto_pause_enabled': autoPauseEnabled, 'failure_threshold': failureThreshold,
    },
  );

  static Future<Map<String, dynamic>> updateDiscoveryFeed({
    required String adminToken,
    required String feedId,
    required Map<String, dynamic> changes,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}',
    adminToken: adminToken, method: 'PATCH', body: changes,
  );

  static Future<Map<String, dynamic>> deleteDiscoveryFeed({
    required String adminToken,
    required String feedId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}',
    adminToken: adminToken, method: 'DELETE',
  );

  static Future<Map<String, dynamic>> fetchMatchSourceReadiness({
    required String adminToken,
    required String matchId,
    int target = 5,
  }) => _discoveryFeedRequest(
    path: '/v1/matches/${Uri.encodeComponent(matchId)}/source-readiness?target=$target',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDiscoveredSources({
    required String adminToken,
    String status = 'pending',
    int limit = 100,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/sources/admin?status=${Uri.encodeQueryComponent(status)}&limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['sources'];
    if (raw is! List) throw const FormatException('Invalid discovery source response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> reviewDiscoveredSource({
    required String adminToken,
    required String discoveryId,
    required String decision,
    String note = '',
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/sources/${Uri.encodeComponent(discoveryId)}/review',
    adminToken: adminToken,
    method: 'POST',
    body: {'decision': decision, 'note': note},
  );

  static Future<Map<String, dynamic>> registerAcceptedDiscoverySource({
    required String adminToken,
    required String discoveryId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/sources/${Uri.encodeComponent(discoveryId)}/register',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> scanDiscoveryFeedNow({
    required String adminToken,
    required String feedId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}/scan',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<List<Map<String, dynamic>>> fetchDiscoveryFeedHistory({
    required String adminToken,
    String? feedId,
    int limit = 50,
  }) async {
    final query = <String, String>{'limit': limit.toString()};
    if (feedId != null && feedId.isNotEmpty) query['feed_id'] = feedId;
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/feeds/admin/history?${Uri(queryParameters: query).query}',
      adminToken: adminToken,
    );
    final raw = result['runs'];
    if (raw is! List) throw const FormatException('Invalid feed history response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }


  static Future<Map<String, dynamic>> fetchDatabaseBackupHealth({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/backup-health',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackups({
    required String adminToken,
    int limit = 20,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backups?limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['backups'];
    if (raw is! List) throw const FormatException('Invalid database backup response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> createDatabaseBackup({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/backups',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> restoreDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/restore',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<List<Map<String, dynamic>>> fetchOffsiteDatabaseBackups({
    required String adminToken,
    int limit = 50,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/offsite-backups?limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['backups'];
    if (raw is! List) throw const FormatException('Invalid off-site backup response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> verifyOffsiteDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/verify-offsite',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<Map<String, dynamic>> fetchApiPerformance({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/api-performance',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> fetchMatchStatusAutomation({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/match-status-automation',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> updateMatchStatusAutomation({
    required String adminToken,
    required bool enabled,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/match-status-automation',
    adminToken: adminToken,
    method: 'PUT',
    body: {'enabled': enabled},
  );

  static Future<Map<String, dynamic>> fetchLiveScoreProviderConfig({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/live-score-provider',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> testLiveScoreProviderConnection({
    required String adminToken,
    required String endpointUrl,
    String accessToken = '',
  }) {
    final parsed = Uri.tryParse(endpointUrl.trim());
    if (parsed == null || parsed.scheme != 'https' || !parsed.hasAuthority ||
        parsed.userInfo.isNotEmpty || parsed.query.isNotEmpty || parsed.fragment.isNotEmpty) {
      throw ArgumentError.value(endpointUrl, 'endpointUrl', 'Use a fixed HTTPS endpoint URL.');
    }
    if (accessToken.length > 512) {
      throw ArgumentError.value(accessToken, 'accessToken', 'Token is too long.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/live-score-provider/test',
      adminToken: adminToken,
      method: 'POST',
      body: {
        'endpoint_url': endpointUrl.trim(),
        'access_token': accessToken,
      },
    );
  }

  static Future<Map<String, dynamic>> updateLiveScoreProviderConfig({
    required String adminToken,
    required String endpointUrl,
    required bool enabled,
    String accessToken = '',
  }) {
    final parsed = Uri.tryParse(endpointUrl.trim());
    if (parsed == null || parsed.scheme != 'https' || !parsed.hasAuthority ||
        parsed.userInfo.isNotEmpty || parsed.query.isNotEmpty || parsed.fragment.isNotEmpty) {
      throw ArgumentError.value(endpointUrl, 'endpointUrl', 'Use a fixed HTTPS endpoint URL.');
    }
    if (accessToken.length > 512) {
      throw ArgumentError.value(accessToken, 'accessToken', 'Token is too long.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/live-score-provider',
      adminToken: adminToken,
      method: 'PUT',
      body: {
        'endpoint_url': endpointUrl.trim(),
        'enabled': enabled,
        'access_token': accessToken,
      },
    );
  }

  static Future<Map<String, dynamic>> fetchWebSearchDiscoveryStatus({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/web-search-discovery',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> fetchSecurityStatus({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/security/status',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> setEmergencyLock({
    required String adminToken,
    required bool locked,
  }) => _discoveryFeedRequest(
    path: locked ? '/v1/security/emergency-lock' : '/v1/security/emergency-unlock',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> fetchProductionReadiness({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/production-readiness',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackupAlerts({
    required String adminToken,
    String status = 'all',
    int limit = 50,
  }) async {
    const allowed = {'open', 'acknowledged', 'resolved', 'all'};
    if (!allowed.contains(status)) throw ArgumentError.value(status, 'status');
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts?status=$status&limit=${limit.clamp(1, 200)}',
      adminToken: adminToken,
    );
    final raw = result['alerts'];
    if (raw is! List) throw const FormatException('Invalid backup alert response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> updateDatabaseBackupAlert({
    required String adminToken,
    required String alertId,
    required String action,
  }) {
    if (!RegExp(r'^[a-f0-9]{64}$').hasMatch(alertId) ||
        !{'acknowledge', 'resolve'}.contains(action)) {
      throw ArgumentError('Invalid backup alert action or ID.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts/$alertId/$action',
      adminToken: adminToken,
      method: 'POST',
    );
  }

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackupAlertHistory({
    required String adminToken,
    required String alertId,
  }) async {
    if (!RegExp(r'^[a-f0-9]{64}$').hasMatch(alertId)) {
      throw ArgumentError.value(alertId, 'alertId', 'Invalid backup alert ID');
    }
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts/$alertId/history',
      adminToken: adminToken,
    );
    final raw = result['history'];
    if (raw is! List) throw const FormatException('Invalid backup alert history response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> verifyLocalDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/verify-local',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<Map<String, dynamic>> preflightDatabaseRestore({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/restore-preflight',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );



  static Future<Map<String, dynamic>> resolveMatchBranding({
    required String adminToken,
    required String matchId,
    required String title,
    required String team1Name,
    required String team2Name,
    required String sport,
  }) => _brandingRequest(
    path: '/v1/branding/resolve',
    adminToken: adminToken,
    method: 'POST',
    body: {
      'match_id': matchId,
      'title': title.trim(),
      'team1_name': team1Name.trim(),
      'team2_name': team2Name.trim(),
      'sport': sport.trim(),
    },
  );

  static Future<Map<String, dynamic>> saveManualMatchBranding({
    required String adminToken,
    required String matchId,
    required String asset,
    String imageUrl = '',
    String imageData = '',
  }) {
    if (!{'team1', 'team2', 'tournament'}.contains(asset)) {
      throw ArgumentError.value(asset, 'asset');
    }
    return _brandingRequest(
      path: '/v1/branding/$matchId/manual',
      adminToken: adminToken,
      method: 'PUT',
      body: {
        'asset': asset,
        'image_url': imageUrl.trim(),
        'image_data': imageData,
      },
    );
  }

  static Future<Map<String, dynamic>> clearManualMatchBranding({
    required String adminToken,
    required String matchId,
    required String asset,
  }) {
    if (!{'team1', 'team2', 'tournament'}.contains(asset)) {
      throw ArgumentError.value(asset, 'asset');
    }
    return _brandingRequest(
      path: '/v1/branding/$matchId/manual/$asset',
      adminToken: adminToken,
      method: 'DELETE',
      body: const {},
    );
  }

  static Future<Map<String, dynamic>> approveMatchBranding({
    required String adminToken,
    required String matchId,
    required bool approved,
  }) => _discoveryFeedRequest(
    path: '/v1/branding/$matchId/approval',
    adminToken: adminToken,
    method: 'POST',
    body: {'approved': approved},
  );


}
).hasMatch(discoveryId)) {
      throw ArgumentError.value(discoveryId, 'discoveryId');
    }
    return _discoveryFeedRequest(
      path: '/v1/discovery/sources/$discoveryId',
      adminToken: adminToken,
      method: 'DELETE',
    );
  }

  static Future<List<Map<String, dynamic>>> fetchDiscoveryFeeds({
    required String adminToken,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/feeds/admin', adminToken: adminToken,
    );
    final raw = result['feeds'];
    if (raw is! List) throw const FormatException('Invalid discovery feed response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> createDiscoveryFeed({
    required String adminToken,
    required String url,
    required String feedType,
    required String provider,
    required String country,
    int scanIntervalMinutes = 5,
    int retryAttempts = 1,
    bool autoPauseEnabled = true,
    int failureThreshold = 3,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin', adminToken: adminToken, method: 'POST',
    body: {
      'url': url, 'feed_type': feedType, 'provider': provider,
      'country': country, 'enabled': true,
      'scan_interval_minutes': scanIntervalMinutes, 'retry_attempts': retryAttempts,
      'auto_pause_enabled': autoPauseEnabled, 'failure_threshold': failureThreshold,
    },
  );

  static Future<Map<String, dynamic>> updateDiscoveryFeed({
    required String adminToken,
    required String feedId,
    required Map<String, dynamic> changes,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}',
    adminToken: adminToken, method: 'PATCH', body: changes,
  );

  static Future<Map<String, dynamic>> deleteDiscoveryFeed({
    required String adminToken,
    required String feedId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}',
    adminToken: adminToken, method: 'DELETE',
  );

  static Future<Map<String, dynamic>> fetchMatchSourceReadiness({
    required String adminToken,
    required String matchId,
    int target = 5,
  }) => _discoveryFeedRequest(
    path: '/v1/matches/${Uri.encodeComponent(matchId)}/source-readiness?target=$target',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDiscoveredSources({
    required String adminToken,
    String status = 'pending',
    int limit = 100,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/sources/admin?status=${Uri.encodeQueryComponent(status)}&limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['sources'];
    if (raw is! List) throw const FormatException('Invalid discovery source response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> reviewDiscoveredSource({
    required String adminToken,
    required String discoveryId,
    required String decision,
    String note = '',
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/sources/${Uri.encodeComponent(discoveryId)}/review',
    adminToken: adminToken,
    method: 'POST',
    body: {'decision': decision, 'note': note},
  );

  static Future<Map<String, dynamic>> registerAcceptedDiscoverySource({
    required String adminToken,
    required String discoveryId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/sources/${Uri.encodeComponent(discoveryId)}/register',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> scanDiscoveryFeedNow({
    required String adminToken,
    required String feedId,
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin/${Uri.encodeComponent(feedId)}/scan',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<List<Map<String, dynamic>>> fetchDiscoveryFeedHistory({
    required String adminToken,
    String? feedId,
    int limit = 50,
  }) async {
    final query = <String, String>{'limit': limit.toString()};
    if (feedId != null && feedId.isNotEmpty) query['feed_id'] = feedId;
    final result = await _discoveryFeedRequest(
      path: '/v1/discovery/feeds/admin/history?${Uri(queryParameters: query).query}',
      adminToken: adminToken,
    );
    final raw = result['runs'];
    if (raw is! List) throw const FormatException('Invalid feed history response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }


  static Future<Map<String, dynamic>> fetchDatabaseBackupHealth({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/backup-health',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackups({
    required String adminToken,
    int limit = 20,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backups?limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['backups'];
    if (raw is! List) throw const FormatException('Invalid database backup response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> createDatabaseBackup({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/backups',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> restoreDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/restore',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<List<Map<String, dynamic>>> fetchOffsiteDatabaseBackups({
    required String adminToken,
    int limit = 50,
  }) async {
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/offsite-backups?limit=$limit',
      adminToken: adminToken,
    );
    final raw = result['backups'];
    if (raw is! List) throw const FormatException('Invalid off-site backup response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> verifyOffsiteDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/verify-offsite',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<Map<String, dynamic>> fetchApiPerformance({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/api-performance',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> fetchMatchStatusAutomation({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/match-status-automation',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> updateMatchStatusAutomation({
    required String adminToken,
    required bool enabled,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/match-status-automation',
    adminToken: adminToken,
    method: 'PUT',
    body: {'enabled': enabled},
  );

  static Future<Map<String, dynamic>> fetchLiveScoreProviderConfig({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/live-score-provider',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> testLiveScoreProviderConnection({
    required String adminToken,
    required String endpointUrl,
    String accessToken = '',
  }) {
    final parsed = Uri.tryParse(endpointUrl.trim());
    if (parsed == null || parsed.scheme != 'https' || !parsed.hasAuthority ||
        parsed.userInfo.isNotEmpty || parsed.query.isNotEmpty || parsed.fragment.isNotEmpty) {
      throw ArgumentError.value(endpointUrl, 'endpointUrl', 'Use a fixed HTTPS endpoint URL.');
    }
    if (accessToken.length > 512) {
      throw ArgumentError.value(accessToken, 'accessToken', 'Token is too long.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/live-score-provider/test',
      adminToken: adminToken,
      method: 'POST',
      body: {
        'endpoint_url': endpointUrl.trim(),
        'access_token': accessToken,
      },
    );
  }

  static Future<Map<String, dynamic>> updateLiveScoreProviderConfig({
    required String adminToken,
    required String endpointUrl,
    required bool enabled,
    String accessToken = '',
  }) {
    final parsed = Uri.tryParse(endpointUrl.trim());
    if (parsed == null || parsed.scheme != 'https' || !parsed.hasAuthority ||
        parsed.userInfo.isNotEmpty || parsed.query.isNotEmpty || parsed.fragment.isNotEmpty) {
      throw ArgumentError.value(endpointUrl, 'endpointUrl', 'Use a fixed HTTPS endpoint URL.');
    }
    if (accessToken.length > 512) {
      throw ArgumentError.value(accessToken, 'accessToken', 'Token is too long.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/live-score-provider',
      adminToken: adminToken,
      method: 'PUT',
      body: {
        'endpoint_url': endpointUrl.trim(),
        'enabled': enabled,
        'access_token': accessToken,
      },
    );
  }

  static Future<Map<String, dynamic>> fetchWebSearchDiscoveryStatus({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/web-search-discovery',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> fetchSecurityStatus({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/security/status',
    adminToken: adminToken,
  );

  static Future<Map<String, dynamic>> setEmergencyLock({
    required String adminToken,
    required bool locked,
  }) => _discoveryFeedRequest(
    path: locked ? '/v1/security/emergency-lock' : '/v1/security/emergency-unlock',
    adminToken: adminToken,
    method: 'POST',
  );

  static Future<Map<String, dynamic>> fetchProductionReadiness({
    required String adminToken,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/production-readiness',
    adminToken: adminToken,
  );

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackupAlerts({
    required String adminToken,
    String status = 'all',
    int limit = 50,
  }) async {
    const allowed = {'open', 'acknowledged', 'resolved', 'all'};
    if (!allowed.contains(status)) throw ArgumentError.value(status, 'status');
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts?status=$status&limit=${limit.clamp(1, 200)}',
      adminToken: adminToken,
    );
    final raw = result['alerts'];
    if (raw is! List) throw const FormatException('Invalid backup alert response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> updateDatabaseBackupAlert({
    required String adminToken,
    required String alertId,
    required String action,
  }) {
    if (!RegExp(r'^[a-f0-9]{64}$').hasMatch(alertId) ||
        !{'acknowledge', 'resolve'}.contains(action)) {
      throw ArgumentError('Invalid backup alert action or ID.');
    }
    return _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts/$alertId/$action',
      adminToken: adminToken,
      method: 'POST',
    );
  }

  static Future<List<Map<String, dynamic>>> fetchDatabaseBackupAlertHistory({
    required String adminToken,
    required String alertId,
  }) async {
    if (!RegExp(r'^[a-f0-9]{64}$').hasMatch(alertId)) {
      throw ArgumentError.value(alertId, 'alertId', 'Invalid backup alert ID');
    }
    final result = await _discoveryFeedRequest(
      path: '/v1/admin/database/backup-alerts/$alertId/history',
      adminToken: adminToken,
    );
    final raw = result['history'];
    if (raw is! List) throw const FormatException('Invalid backup alert history response.');
    return raw.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> verifyLocalDatabaseBackup({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/verify-local',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );

  static Future<Map<String, dynamic>> preflightDatabaseRestore({
    required String adminToken,
    required String backupId,
  }) => _discoveryFeedRequest(
    path: '/v1/admin/database/restore-preflight',
    adminToken: adminToken,
    method: 'POST',
    body: {'backup_id': backupId},
  );



  static Future<Map<String, dynamic>> resolveMatchBranding({
    required String adminToken,
    required String matchId,
    required String title,
    required String team1Name,
    required String team2Name,
    required String sport,
  }) => _brandingRequest(
    path: '/v1/branding/resolve',
    adminToken: adminToken,
    method: 'POST',
    body: {
      'match_id': matchId,
      'title': title.trim(),
      'team1_name': team1Name.trim(),
      'team2_name': team2Name.trim(),
      'sport': sport.trim(),
    },
  );

  static Future<Map<String, dynamic>> saveManualMatchBranding({
    required String adminToken,
    required String matchId,
    required String asset,
    String imageUrl = '',
    String imageData = '',
  }) {
    if (!{'team1', 'team2', 'tournament'}.contains(asset)) {
      throw ArgumentError.value(asset, 'asset');
    }
    return _brandingRequest(
      path: '/v1/branding/$matchId/manual',
      adminToken: adminToken,
      method: 'PUT',
      body: {
        'asset': asset,
        'image_url': imageUrl.trim(),
        'image_data': imageData,
      },
    );
  }

  static Future<Map<String, dynamic>> clearManualMatchBranding({
    required String adminToken,
    required String matchId,
    required String asset,
  }) {
    if (!{'team1', 'team2', 'tournament'}.contains(asset)) {
      throw ArgumentError.value(asset, 'asset');
    }
    return _brandingRequest(
      path: '/v1/branding/$matchId/manual/$asset',
      adminToken: adminToken,
      method: 'DELETE',
      body: const {},
    );
  }

  static Future<Map<String, dynamic>> approveMatchBranding({
    required String adminToken,
    required String matchId,
    required bool approved,
  }) => _discoveryFeedRequest(
    path: '/v1/branding/$matchId/approval',
    adminToken: adminToken,
    method: 'POST',
    body: {'approved': approved},
  );


}
