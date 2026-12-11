import 'dart:async';
import 'package:flutter/material.dart';
import '../models/match_model.dart';
import '../services/stream_source_service.dart';
import 'player_screen.dart';

class MatchDetailsScreen extends StatefulWidget {
  final MatchModel match;
  const MatchDetailsScreen({super.key, required this.match});

  @override
  State<MatchDetailsScreen> createState() => _MatchDetailsScreenState();
}

class _MatchDetailsScreenState extends State<MatchDetailsScreen> with WidgetsBindingObserver {
  static const Color _background = Color(0xFF080B11);
  static const Color _panel = Color(0xFF151B26);
  static const Color _orange = Color(0xFFFF6B00);

  late Map<String, dynamic> _details;
  bool _loading = false;
  bool _previewAvailable = false;
  String? _error;
  Timer? _refreshTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _details = _fallbackDetails();
    _refreshDetails();
    _refreshTimer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        unawaited(_refreshDetails());
      }
    });
  }

  Map<String, dynamic> _fallbackDetails() => {
    'id': widget.match.id,
    'title': widget.match.title,
    'sport': widget.match.sport,
    'status': widget.match.isLive
        ? 'live' : widget.match.isFinished ? 'finished' : 'upcoming',
    'scheduled_at': widget.match.scheduledAt?.toUtc().toIso8601String(),
    'finished_at': widget.match.finishedAt?.toUtc().toIso8601String(),
  };

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) unawaited(_refreshDetails());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _refreshTimer?.cancel();
    super.dispose();
  }

  Future<void> _refreshDetails() async {
    if (_loading) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      if (widget.match.externalData.isNotEmpty) {
        if (!mounted) return;
        setState(() {
          _details = Map<String, dynamic>.from(widget.match.externalData);
          _previewAvailable = false;
          _loading = false;
        });
        return;
      }
      final result = await StreamSourceService.fetchMatchDetails(widget.match.id);
      final previewSources = (result['status'] ?? '').toString() == 'upcoming'
          ? await StreamSourceService.fetchPreviewSourceRecords(widget.match.id)
          : const <Map<String, String>>[];
      if (!mounted) return;
      setState(() {
        _details = result;
        _previewAvailable = previewSources.isNotEmpty;
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error.toString().replaceFirst('Exception: ', '');
      });
    }
  }

  String _dateTime(dynamic raw) {
    if (raw is! String || raw.trim().isEmpty) return 'Not available';
    final value = DateTime.tryParse(raw)?.toLocal();
    if (value == null) return 'Not available';
    final day = value.day.toString().padLeft(2, '0');
    final month = value.month.toString().padLeft(2, '0');
    final year = value.year.toString();
    final hour = value.hour.toString().padLeft(2, '0');
    final minute = value.minute.toString().padLeft(2, '0');
    return '$day/$month/$year  $hour:$minute';
  }

  MatchModel _currentMatch() {
    final status = (_details['status'] ?? 'upcoming').toString().toLowerCase();
    final title = (_details['title'] ?? widget.match.title).toString();
    final teams = title.split(RegExp(r'\s+(?:vs?\.?|v)\s+', caseSensitive: false));
    final scheduled = DateTime.tryParse((_details['scheduled_at'] ?? '').toString())?.toLocal();
    final finished = DateTime.tryParse((_details['finished_at'] ?? '').toString())?.toLocal();
    return MatchModel(
      id: widget.match.id,
      title: title,
      team1: widget.match.team1,
      team2: widget.match.team2,
      isLive: status == 'live',
      isFinished: status == 'finished',
      time: status == 'live' ? 'LIVE NOW' : status == 'finished' ? 'FINISHED' : 'SCHEDULE TBA',
      streamUrl: widget.match.streamUrl,
      backupStreamUrls: widget.match.backupStreamUrls,
      qualityUrls: widget.match.qualityUrls,
      httpHeaders: widget.match.httpHeaders,
      sourceHeaders: widget.match.sourceHeaders,
      sport: (_details['sport'] ?? widget.match.sport).toString(),
      team1LogoUrl: widget.match.team1LogoUrl,
      team2LogoUrl: widget.match.team2LogoUrl,
      tournamentName: widget.match.tournamentName,
      scoreText: widget.match.scoreText,
      providerSource: widget.match.providerSource,
      externalData: widget.match.externalData,
      scheduledAt: scheduled,
      finishedAt: finished,
    );
  }

  @override
  Widget build(BuildContext context) {
    final match = _currentMatch();
    final status = (_details['status'] ?? 'upcoming').toString().toLowerCase();
    final live = status == 'live';
    final preview = status == 'upcoming' && _previewAvailable;
    final finished = status == 'finished';
    final statusText = live ? 'LIVE NOW' : finished ? 'FINISHED' : 'UPCOMING';

    return Scaffold(
      backgroundColor: _background,
      appBar: AppBar(
        backgroundColor: _background,
        title: const Text('Match Details'),
        actions: [
          IconButton(
            tooltip: 'Refresh match details',
            onPressed: _loading ? null : _refreshDetails,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: RefreshIndicator(
        color: _orange,
        onRefresh: _refreshDetails,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Container(
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color: _panel,
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: _orange.withOpacity(0.35)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        decoration: BoxDecoration(
                          color: live ? Colors.red.withOpacity(0.16) : Colors.white10,
                          borderRadius: BorderRadius.circular(20),
                        ),
                        child: Text(statusText, style: TextStyle(
                          color: live ? Colors.redAccent : Colors.white70,
                          fontWeight: FontWeight.bold,
                          fontSize: 11,
                        )),
                      ),
                      const Spacer(),
                      Text((_details['sport'] ?? widget.match.sport).toString(),
                        style: const TextStyle(color: Colors.white60)),
                    ],
                  ),
                  const SizedBox(height: 22),
                  Center(
                    child: Text(
                      (_details['title'] ?? widget.match.title).toString(),
                      textAlign: TextAlign.center,
                      style: const TextStyle(color: Colors.white, fontSize: 23,
                        fontWeight: FontWeight.bold),
                    ),
                  ),
                  const SizedBox(height: 12),
                  const Center(child: Text('Official match information',
                    style: TextStyle(color: Colors.white54, fontSize: 12))),
                ],
              ),
            ),
            const SizedBox(height: 16),
            if ((_details['venue'] ?? '').toString().isNotEmpty ||
                (_details['summary'] ?? '').toString().isNotEmpty ||
                (_details['teams'] is List && (_details['teams'] as List).isNotEmpty) ||
                (_details['statistics'] is List && (_details['statistics'] as List).isNotEmpty)) ...[
              const SizedBox(height: 16),
              const Text('MATCH SCORECARD', style: TextStyle(
                color: Colors.white, fontWeight: FontWeight.bold, letterSpacing: 1.1)),
              const SizedBox(height: 10),
              if ((_details['venue'] ?? '').toString().isNotEmpty)
                _infoTile(Icons.stadium_outlined, 'Venue', _details['venue'].toString()),
              if ((_details['provider_source'] ?? '').toString().isNotEmpty) ...[
                const SizedBox(height: 10),
                _infoTile(Icons.verified_outlined, 'Score data source',
                  _details['provider_source'].toString()),
              ],
              if ((_details['summary'] ?? '').toString().isNotEmpty) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(color: _panel, borderRadius: BorderRadius.circular(13)),
                  child: Text(_details['summary'].toString(),
                    style: const TextStyle(color: Colors.white70)),
                ),
              ],
              if (_details['teams'] is List)
                for (final item in (_details['teams'] as List).whereType<Map>())
                  Padding(
                    padding: const EdgeInsets.only(top: 10),
                    child: _teamScoreTile(Map<String, dynamic>.from(item)),
                  ),
              if (_details['statistics'] is List &&
                  (_details['statistics'] as List).isNotEmpty) ...[
                const SizedBox(height: 14),
                const Text('MATCH STATISTICS', style: TextStyle(
                  color: Colors.white, fontWeight: FontWeight.bold, letterSpacing: 1.0)),
                const SizedBox(height: 8),
                for (final item in (_details['statistics'] as List).whereType<Map>())
                  _infoTile(Icons.insights, (item['label'] ?? '').toString(),
                    (item['value'] ?? '').toString()),
              ],
            ],
            const SizedBox(height: 14),
            _infoTile(Icons.event, 'Scheduled time', _dateTime(_details['scheduled_at'])),
            const SizedBox(height: 10),
            _infoTile(Icons.flag_outlined, 'Match status', statusText),
            const SizedBox(height: 10),
            _infoTile(Icons.update, 'Last updated', _dateTime(_details['updated_at'])),
            const SizedBox(height: 10),
            _infoTile(Icons.check_circle_outline, 'Finished at',
              finished ? _dateTime(_details['finished_at']) : 'Not finished'),
            const SizedBox(height: 14),
            if (_loading)
              const Center(child: Padding(
                padding: EdgeInsets.all(12),
                child: CircularProgressIndicator(color: _orange),
              )),
            if (_error != null)
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(color: _panel, borderRadius: BorderRadius.circular(12)),
                child: Row(children: [
                  const Icon(Icons.info_outline, color: Colors.orangeAccent),
                  const SizedBox(width: 8),
                  Expanded(child: Text(_error!, style: const TextStyle(color: Colors.white70))),
                  TextButton(onPressed: _refreshDetails, child: const Text('Retry')),
                ]),
              ),
            if ((live || preview) && widget.match.externalData.isEmpty)
              SizedBox(
                height: 52,
                child: ElevatedButton.icon(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: _orange,
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  ),
                  onPressed: () => Navigator.push(context,
                    MaterialPageRoute(builder: (_) => PlayerScreen(match: match))),
                  icon: const Icon(Icons.play_arrow),
                  label: Text(preview ? 'WATCH PREVIEW' : 'WATCH LIVE', style: const TextStyle(fontWeight: FontWeight.bold)),
                ),
              )
            else
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(color: _panel, borderRadius: BorderRadius.circular(12)),
                child: Text(
                  finished
                      ? 'This match is marked as finished. Live playback is unavailable.'
                      : widget.match.externalData.isNotEmpty
                          ? 'Official score data is shown here. A verified live video source is not available for this match.'
                          : 'Preview is not available yet. Approved, healthy preview sources may appear during the final 10 minutes before kickoff.',
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: Colors.white70),
                ),
              ),
            const SizedBox(height: 20),
            const Text(
              'Scores, venue and team statistics will appear here when a trusted match-data provider supplies those fields.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white38, fontSize: 12),
            ),
          ],
        ),
      ),
    );
  }

  Widget _teamScoreTile(Map<String, dynamic> team) {
    final name = (team['team_name'] ?? 'Team').toString();
    final score = (team['score'] ?? '').toString();
    final overs = (team['overs'] ?? '').toString();
    final wickets = team['wickets'];
    final detail = [
      if (overs.isNotEmpty) 'Overs $overs',
      if (wickets is int) '$wickets wickets',
    ].join('  •  ');
    return Container(
      padding: const EdgeInsets.all(15),
      decoration: BoxDecoration(
        color: _panel,
        borderRadius: BorderRadius.circular(13),
        border: Border.all(color: Colors.white10),
      ),
      child: Row(children: [
        Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(name, style: const TextStyle(color: Colors.white70, fontWeight: FontWeight.w600)),
          if (detail.isNotEmpty) ...[
            const SizedBox(height: 5),
            Text(detail, style: const TextStyle(color: Colors.white38, fontSize: 11)),
          ],
        ])),
        const SizedBox(width: 12),
        Text(score.isEmpty ? '—' : score, style: const TextStyle(
          color: Colors.white, fontSize: 21, fontWeight: FontWeight.bold)),
      ]),
    );
  }

  Widget _infoTile(IconData icon, String label, String value) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 14),
      decoration: BoxDecoration(color: _panel, borderRadius: BorderRadius.circular(13)),
      child: Row(children: [
        Icon(icon, color: _orange, size: 21),
        const SizedBox(width: 12),
        Expanded(child: Text(label, style: const TextStyle(color: Colors.white70))),
        const SizedBox(width: 12),
        Flexible(child: Text(value, textAlign: TextAlign.end,
          style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600))),
      ]),
    );
  }
}
