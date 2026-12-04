class MatchModel {
  final String id;
  final String title;
  final String team1;
  final String team2;
  final bool isLive;
  final bool isFinished;
  final String time;
  final String streamUrl;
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
    this.sport = '',
    this.scheduledAt,
    this.finishedAt,
  }) : id = id ?? '${title.toLowerCase().replaceAll(RegExp(r'[^a-z0-9]+'), '-')}-${team1.toLowerCase()}-${team2.toLowerCase()}';

  bool get isUpcoming => !isLive && !isFinished;

  bool occursOn(DateTime date) {
    final value = scheduledAt;
    return value != null &&
        value.year == date.year &&
        value.month == date.month &&
        value.day == date.day;
  }
}
