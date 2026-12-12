import 'dart:convert';
import 'dart:io';

class ChannelService {
  static const String _baseUrl = String.fromEnvironment(
    'CRICKET_GURU_API_BASE_URL',
    defaultValue: String.fromEnvironment('CRICFY_API_BASE_URL', defaultValue: ''),
  );

  static bool get isConfigured => _baseUrl.isNotEmpty;

  static String resolveServerUrl(String path) {
    final parsed = Uri.tryParse(path);
    if (parsed != null && parsed.hasAuthority &&
        (parsed.scheme == 'http' || parsed.scheme == 'https')) return path;
    return _endpoint(path.startsWith('/') ? path : '/$path').toString();
  }

  static Map<String, dynamic> _resolveChannelUrls(Map<String, dynamic> item) {
    final result = Map<String, dynamic>.from(item);
    final streamUrl = result['stream_url'];
    if (streamUrl is String && streamUrl.startsWith('/')) {
      result['stream_url'] = resolveServerUrl(streamUrl);
    }
    final backups = result['backup_urls'];
    if (backups is List) {
      result['backup_urls'] = backups.map((value) =>
          value is String && value.startsWith('/') ? resolveServerUrl(value) : value).toList();
    }
    final sources = result['source_health'];
    if (sources is List) {
      result['source_health'] = sources.map((entry) {
        if (entry is! Map) return entry;
        final source = Map<String, dynamic>.from(entry);
        if (source['url'] is String && (source['url'] as String).startsWith('/')) {
          source['url'] = resolveServerUrl(source['url'] as String);
        }
        return source;
      }).toList();
    }
    return result;
  }


  static Uri _endpoint(String path) {
    final base = Uri.tryParse(_baseUrl);
    if (base == null || !base.hasAuthority ||
        (base.scheme != 'https' && base.scheme != 'http')) {
      throw Exception('Invalid server API URL.');
    }
    return base.replace(
      path: '${base.path.replaceFirst(RegExp(r'/+$'), '')}$path',
    );
  }

  static Future<List<Map<String, dynamic>>> fetchChannels({
    String? country,
    String? category,
    String? search,
  }) async {
    if (!isConfigured) return const [];
    final query = <String, String>{
      if (country != null && country.isNotEmpty) 'country': country,
      if (category != null && category.isNotEmpty) 'category': category,
      if (search != null && search.isNotEmpty) 'search': search,
    };
    final uri = _endpoint('/v1/channels').replace(queryParameters: query);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      if (response.statusCode != 200) throw Exception('Channel API failed (${response.statusCode}).');
      final decoded = jsonDecode(body);
      if (decoded is! Map || decoded['channels'] is! List) return const [];
      return (decoded['channels'] as List)
          .whereType<Map>()
          .map((item) => _resolveChannelUrls(Map<String, dynamic>.from(item)))
          .toList(growable: false);
    } finally {
      client.close(force: true);
    }
  }

  static Future<List<Map<String, dynamic>>> fetchChannelSources(String channelId) async {
    if (!isConfigured) return const [];
    final uri = _endpoint('/v1/channels/${Uri.encodeComponent(channelId)}/sources');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = await client.getUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      final response = await request.close().timeout(const Duration(seconds: 10));
      final body = await response.transform(utf8.decoder).join();
      if (response.statusCode == 404) return const [];
      if (response.statusCode != 200) {
        throw Exception('Channel source refresh failed (${response.statusCode}).');
      }
      final decoded = jsonDecode(body);
      if (decoded is! Map || decoded['sources'] is! List) return const [];
      return (decoded['sources'] as List)
          .whereType<Map>()
          .map((item) {
            final source = Map<String, dynamic>.from(item);
            if (source['url'] is String && (source['url'] as String).startsWith('/')) {
              source['url'] = resolveServerUrl(source['url'] as String);
            }
            return source;
          })
          .toList(growable: false);
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> adminRequest({
    required String token,
    required String action,
    Map<String, dynamic>? channel,
    String? channelId,
    List<Map<String, dynamic>> channels = const [],
    List<String> channelIds = const [],
    String? bulkAction,
  }) async {
    final path = action == 'list'
        ? '/v1/channels/admin'
        : action == 'healthList'
            ? '/v1/channels/health/admin'
            : action == 'healthCheck'
                ? '/v1/channels/health/check'
                : action == 'bulk'
                    ? '/v1/channels/bulk'
                    : action == 'import'
            ? '/v1/channels/import'
            : channelId != null
                ? '/v1/channels/${Uri.encodeComponent(channelId)}'
                : '/v1/channels';
    final uri = _endpoint(path);
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = (action == 'list' || action == 'healthList')
          ? await client.getUrl(uri).timeout(const Duration(seconds: 6))
          : action == 'delete'
              ? await client.deleteUrl(uri).timeout(const Duration(seconds: 6))
              : action == 'patch'
                  ? await client.patchUrl(uri).timeout(const Duration(seconds: 6))
                  : await client.postUrl(uri).timeout(const Duration(seconds: 6));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (action == 'save' || action == 'patch' || action == 'import' || action == 'bulk') {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(action == 'import'
            ? {'channels': channels}
            : action == 'bulk'
                ? {'channel_ids': channelIds, 'action': bulkAction}
                : channel));
      }
      final response = await request.close().timeout(const Duration(seconds: 15));
      final body = await response.transform(utf8.decoder).join();
      final decoded = body.isEmpty ? <String, dynamic>{} : jsonDecode(body);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Channel admin request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }
  static Future<Map<String, dynamic>> xtreamRequest({
    required String token,
    required String path,
    String method = 'GET',
    Map<String, dynamic>? body,
  }) async {
    final uri = _endpoint('/v1/xtream$path');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final request = switch (method) {
        'PUT' => await client.putUrl(uri).timeout(const Duration(seconds: 6)),
        'POST' => await client.postUrl(uri).timeout(const Duration(seconds: 6)),
        'DELETE' => await client.deleteUrl(uri).timeout(const Duration(seconds: 6)),
        _ => await client.getUrl(uri).timeout(const Duration(seconds: 6)),
      };
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (body != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(body));
      }
      final response = await request.close().timeout(const Duration(seconds: 15));
      final text = await response.transform(utf8.decoder).join();
      final decoded = text.isEmpty ? <String, dynamic>{} : jsonDecode(text);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final message = decoded is Map ? decoded['detail'] : null;
        throw Exception(message ?? 'Xtream request failed (${response.statusCode}).');
      }
      return decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
    } finally {
      client.close(force: true);
    }
  }

}
