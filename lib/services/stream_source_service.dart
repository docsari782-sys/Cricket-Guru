import 'dart:convert';
import 'dart:io';

/// Fetches only server-approved, currently healthy sources for one exact match.
class StreamSourceService {
  static const String _baseUrl = String.fromEnvironment(
    'CRICFY_API_BASE_URL',
    defaultValue: '',
  );

  static Future<List<String>> fetchHealthySources(String matchId) async {
    if (_baseUrl.isEmpty) return const [];
    final base = Uri.tryParse(_baseUrl);
    if (base == null || !base.hasAuthority ||
        (base.scheme != 'https' && base.scheme != 'http')) {
      return const [];
    }

    final uri = base.replace(
      path: '${base.path.replaceFirst(RegExp(r'/+$'), '')}/v1/matches/${Uri.encodeComponent(matchId)}/streams',
    );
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
          decoded['sources'] is! List) {
        return const [];
      }
      final urls = <String>[];
      for (final item in decoded['sources'] as List) {
        if (item is! Map<String, dynamic> || item['health'] != 'healthy') continue;
        final raw = item['url'];
        if (raw is! String) continue;
        final parsed = Uri.tryParse(raw.trim());
        if (parsed != null &&
            (parsed.scheme == 'https' || parsed.scheme == 'http') &&
            parsed.host.isNotEmpty &&
            !urls.contains(parsed.toString())) {
          urls.add(parsed.toString());
        }
      }
      return urls.take(10).toList(growable: false);
    } catch (_) {
      return const [];
    } finally {
      client.close(force: true);
    }
  }
}
