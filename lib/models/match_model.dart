class MatchModel {
  final String id;
  final String title;
  final String team1;
  final String team2;
  final bool isLive;
  final bool isFinished;
  final String time;
  final String streamUrl;
  /// Additional sources for this exact match, ordered by failover priority.
  /// Sources must be authorized and verified before being supplied to the player.
  final List<String> backupStreamUrls;
  final String sport;
  final DateTime? scheduledAt;
  final DateTime? finishedAt;

  MatchModel({
    String? id,
    required this.title,
    required this.team1,
    required this.team2,
    required this.isLive,
    this.isFinished = false,
    required this.time,
    required this.streamUrl,
    List<String> backupStreamUrls = const [],
    this.sport = '',
    this.scheduledAt,
    this.finishedAt,
  })  : id = id ??
            '${title.toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}-${team1.toLowerCase()}-${team2.toLowerCase()}',
        backupStreamUrls = List.unmodifiable(backupStreamUrls);

  /// Primary plus unique backup URLs. The primary always has first priority.
  List<String> get orderedStreamUrls {
    final candidates = <String>[streamUrl, ...backupStreamUrls];
    final seen = <String>{};
    return candidates.where((url) {
      final value = url.trim();
      final uri = Uri.tryParse(value);
      final valid = uri != null &&
          (uri.scheme == 'https' || uri.scheme == 'http') &&
          uri.host.isNotEmpty;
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
