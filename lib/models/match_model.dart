class MatchModel {
  final String id;
  final String title;
  final String team1;
  final String team2;
  final String team1LogoUrl;
  final String team2LogoUrl;
  final String team1FlagUrl;
  final String team2FlagUrl;
  /// Attribution and license details for externally sourced team marks.
  final String logoCredits;
  final String tournamentLogoUrl;
  final String tournamentName;
  final bool isLive;
  final bool isFinished;
  final String time;
  final String streamUrl;
  /// Additional sources for this exact match, ordered by failover priority.
  /// Sources must be authorized and verified before being supplied to the player.
  final List<String> backupStreamUrls;
  /// Optional direct quality variants for the primary source (240p-1080p).
  final Map<String, String> qualityUrls;
  /// Per-channel HTTP headers required by the stream provider.
  final Map<String, String> httpHeaders;
  /// Optional headers keyed by the exact primary/backup source URL.
  final Map<String, Map<String, String>> sourceHeaders;
  final String sport;
  final DateTime? scheduledAt;
  final DateTime? startedAt;
  final DateTime? finishedAt;
  final String scoreText;
  final String providerSource;
  final Map<String, dynamic> externalData;

  MatchModel({
    String? id,
    required this.title,
    required this.team1,
    required this.team2,
    this.team1LogoUrl = '',
    this.team2LogoUrl = '',
    this.team1FlagUrl = '',
    this.team2FlagUrl = '',
    this.logoCredits = '',
    this.tournamentLogoUrl = '',
    this.tournamentName = '',
    required this.isLive,
    this.isFinished = false,
    required this.time,
    required this.streamUrl,
    List<String> backupStreamUrls = const [],
    Map<String, String> qualityUrls = const {},
    Map<String, String> httpHeaders = const {},
    Map<String, Map<String, String>> sourceHeaders = const {},
    this.sport = '',
    this.scheduledAt,
    this.startedAt,
    this.finishedAt,
    this.scoreText = '',
    this.providerSource = '',
    Map<String, dynamic> externalData = const {},
  })  : id = id ??
            '${title.toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}-${team1.toLowerCase()}-${team2.toLowerCase()}',
        backupStreamUrls = List.unmodifiable(backupStreamUrls),
        qualityUrls = Map.unmodifiable({
          for (final entry in qualityUrls.entries)
            if (MatchModel._allowedQualities.contains(entry.key) && MatchModel._isHttpUrl(entry.value))
              entry.key: entry.value.trim(),
        }),
        httpHeaders = Map.unmodifiable({
          for (final entry in httpHeaders.entries)
            if (const {'User-Agent', 'Referer', 'Origin', 'Accept'}.contains(entry.key) &&
                entry.value.length <= 512 && !entry.value.contains('\r') && !entry.value.contains('\n') && entry.value.trim().isNotEmpty)
              entry.key: entry.value.trim(),
        }),
        externalData = Map.unmodifiable(externalData),
        sourceHeaders = Map.unmodifiable({
          for (final source in sourceHeaders.entries)
            source.key: Map.unmodifiable({
              for (final header in source.value.entries)
                if (const {'User-Agent', 'Referer', 'Origin', 'Accept'}.contains(header.key) &&
                    header.value.length <= 512 && !header.value.contains('\r') && !header.value.contains('\n') && header.value.trim().isNotEmpty)
                  header.key: header.value.trim(),
            }),
        });

  static const Set<String> _allowedQualities = {
    '240p', '360p', '480p', '720p', '1080p',
  };

  static bool _isSupportedStreamUrl(String value) {
    final uri = Uri.tryParse(value.trim());
    return uri != null &&
        const {'http', 'https', 'rtsp', 'rtmp', 'rtmps', 'srt', 'udp', 'rtp'}
            .contains(uri.scheme.toLowerCase()) &&
        uri.host.isNotEmpty &&
        uri.userInfo.isEmpty;
  }

  static bool _isHttpUrl(String value) {
    final uri = Uri.tryParse(value.trim());
    return uri != null &&
        (uri.scheme == 'https' || uri.scheme == 'http') &&
        uri.host.isNotEmpty;
  }

  /// Primary plus unique backup URLs. The primary always has first priority.
  List<String> get orderedStreamUrls {
    final candidates = <String>[streamUrl, ...backupStreamUrls];
    final seen = <String>{};
    return candidates.where((url) {
      final value = url.trim();
      final uri = Uri.tryParse(value);
      final valid = uri != null &&
          _isSupportedStreamUrl(value);
      return valid && seen.add(value);
    }).toList(growable: false);
  }

  bool get isUpcoming => !isLive && !isFinished;

  bool occursOn(DateTime date) {
    final value = scheduledAt;
    return value != null &&
        value.year == date.year &&
        value.month == date.month &&
        value.day == date.day;
  }
}
