class MatchModel {
  final String title;
  final String team1;
  final String team2;
  final bool isLive;
  final String time;
  final String streamUrl;

  MatchModel({
    required this.title,
    required this.team1,
    required this.team2,
    required this.isLive,
    required this.time,
    required this.streamUrl,
  });
}