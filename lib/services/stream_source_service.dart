import 'dart:convert';
import 'dart:io';

/// Read-only viewer access and authenticated admin access to per-match sources.
class StreamSourceService {
  static const String _baseUrl = String.fromEnvironment(
    'CRICFY_API_BASE_URL',
    defaultValue: '',
  );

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
      path: '${base.path.replaceFirst(RegExp(r'/+  }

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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (sourceId != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode({
          'source_id': sourceId,
          'label': label,
          'url': url,
          'priority': priority,
          'approved': approved,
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

  static Future<Map<String, dynamic>> fetchChannelHealthAdmin({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/channels/health/admin');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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

  static Future<Map<String, dynamic>> fetchBotStatus({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/bot/status');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
          : await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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


}
), '')}$pathSuffix',
      queryParameters: queryParameters,
    );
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (sourceId != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode({
          'source_id': sourceId,
          'label': label,
          'url': url,
          'priority': priority,
          'approved': approved,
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

  static Future<Map<String, dynamic>> fetchChannelHealthAdmin({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/channels/health/admin');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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

  static Future<Map<String, dynamic>> fetchBotStatus({
    required String adminToken,
  }) async {
    final uri = _endpoint('/v1/bot/status');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
          : await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $adminToken');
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
  }) => _discoveryFeedRequest(
    path: '/v1/discovery/feeds/admin', adminToken: adminToken, method: 'POST',
    body: {
      'url': url, 'feed_type': feedType, 'provider': provider,
      'country': country, 'enabled': true,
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


}
