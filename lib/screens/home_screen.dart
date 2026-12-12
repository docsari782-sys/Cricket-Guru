import 'dart:async';
import 'dart:convert';

import '../services/stream_source_service.dart';
import '../services/remote_app_config_service.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import '../models/match_model.dart';
import '../widgets/side_drawer.dart';
import 'match_details_screen.dart';
import 'player_screen.dart';
import 'multi_screen.dart';
import 'channel_manager_screen.dart';
import 'notification_center_screen.dart';

String _teamCountryFlag(String value) {
  final key = value.trim().toLowerCase()
      .replaceAll(RegExp(r'[(][^)]*[)]'), ' ')
      .replaceAll(RegExp(r'[^a-z0-9]+'), ' ')
      .trim();
  const flags = <String, String>{
    'bangladesh':'🇧🇩','bd':'🇧🇩','india':'🇮🇳','ind':'🇮🇳',
    'pakistan':'🇵🇰','pak':'🇵🇰','sri lanka':'🇱🇰','srilanka':'🇱🇰','sl':'🇱🇰',
    'afghanistan':'🇦🇫','afg':'🇦🇫','nepal':'🇳🇵','uae':'🇦🇪',
    'united arab emirates':'🇦🇪','australia':'🇦🇺','aus':'🇦🇺',
    'new zealand':'🇳🇿','nz':'🇳🇿','south africa':'🇿🇦','rsa':'🇿🇦',
    'england':'🏴','ireland':'🇮🇪','west indies':'🏝️','zimbabwe':'🇿🇼',
    'kenya':'🇰🇪','scotland':'🏴','netherlands':'🇳🇱','the netherlands':'🇳🇱',
    'usa':'🇺🇸','united states':'🇺🇸','canada':'🇨🇦','oman':'🇴🇲',
    'qatar':'🇶🇦','hong kong':'🇭🇰','papua new guinea':'🇵🇬',
    'malaysia':'🇲🇾','singapore':'🇸🇬','italy':'🇮🇹','germany':'🇩🇪',
    'france':'🇫🇷','spain':'🇪🇸','brazil':'🇧🇷','argentina':'🇦🇷',
    'japan':'🇯🇵','south korea':'🇰🇷','china':'🇨🇳',
    // Common franchise and club aliases; these identify the team's home country.
    'mumbai indians':'🇮🇳','chennai super kings':'🇮🇳','kolkata knight riders':'🇮🇳',
    'royal challengers bengaluru':'🇮🇳','royal challengers bangalore':'🇮🇳',
    'rajasthan royals':'🇮🇳','delhi capitals':'🇮🇳','punjab kings':'🇮🇳',
    'sunrisers hyderabad':'🇮🇳','gujarat titans':'🇮🇳','lucknow super giants':'🇮🇳',
    'lahore qalandars':'🇵🇰','karachi kings':'🇵🇰','islamabad united':'🇵🇰',
    'peshawar zalmi':'🇵🇰','quetta gladiators':'🇵🇰','multan sultans':'🇵🇰',
    'sydney sixers':'🇦🇺','sydney thunder':'🇦🇺','melbourne stars':'🇦🇺',
    'melbourne renegades':'🇦🇺','brisbane heat':'🇦🇺','perth scorchers':'🇦🇺',
    'adelaide strikers':'🇦🇺','hobart hurricanes':'🇦🇺',
    'cape town':'🇿🇦','pretoria capitals':'🇿🇦','joburg super kings':'🇿🇦',
    'paarl royals':'🇿🇦','durban super giants':'🇿🇦','sunrisers eastern cape':'🇿🇦',
  };
  final direct = flags[key];
  if (direct != null) return direct;
  final tokens = key.split(' ').where((part) => part.isNotEmpty).toList();
  // National team suffixes/prefixes and age-group labels are common in fixtures.
  const countryAliases = <String, String>{
    'bangladesh':'🇧🇩','india':'🇮🇳','pakistan':'🇵🇰','sri lanka':'🇱🇰',
    'afghanistan':'🇦🇫','australia':'🇦🇺','new zealand':'🇳🇿',
    'south africa':'🇿🇦','england':'🏴','ireland':'🇮🇪','zimbabwe':'🇿🇼',
    'scotland':'🏴','netherlands':'🇳🇱','nepal':'🇳🇵','oman':'🇴🇲',
    'canada':'🇨🇦','united states':'🇺🇸','usa':'🇺🇸','uae':'🇦🇪',
  };
  for (final entry in countryAliases.entries) {
    final parts = entry.key.split(' ');
    for (var i = 0; i <= tokens.length - parts.length; i++) {
      if (List.generate(parts.length, (j) => tokens[i + j]).join(' ') == entry.key) {
        return entry.value;
      }
    }
  }
  return '';
}
ImageProvider _matchLogoProvider(String value) {
  if (value.startsWith('data:image/') && value.contains(',')) {
    try {
      return MemoryImage(base64Decode(value.substring(value.indexOf(',') + 1)));
    } catch (_) {
      return NetworkImage(value);
    }
  }
  return NetworkImage(value);
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> with WidgetsBindingObserver {
  static const Color orange = Color(0xFFFF6B00);
  static const Color background = Color(0xFF080B11);
  static const Color panel = Color(0xFF151B26);

  bool _isLoadingMatches = false;
  bool _isLoadingMoreMatches = false;
  bool _hasMoreMatches = true;
  int _matchOffset = 0;
  int _catalogueRequestGeneration = 0;
  static const int _matchPageSize = 40;
  String? _matchLoadError;
  String? _loadMoreError;
  final ScrollController _matchScrollController = ScrollController();
  Timer? _matchUpdateTimer;
  Timer? _clockTimer;
  int _clockTick = 0;
  bool _isSyncingMatchUpdates = false;
  bool _isLoadingProviderMatches = false;
  DateTime? _lastProviderRefresh;
  Timer? _providerRefreshTimer;
  final List<MatchModel> _providerMatches = [];
  String _announcementText = '';
  String _announcementLink = '';
  bool _announcementEnabled = false;
  String _appName = 'Cricket Guru';
  String _homeMessage = '';
  bool _maintenanceEnabled = false;
  String _maintenanceMessage = '';
  String _contactEmail = '';
  String _telegramUrl = '';
  String _updateUrl = '';
  String _copyrightText = '';
  String _matchFilter = 'All';
  String _category = 'All Sports';
  String _searchText = '';
  final List<MatchModel> matches = [];

  bool _isToday(MatchModel match) => match.occursOn(DateTime.now());

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _providerRefreshTimer = Timer.periodic(const Duration(minutes: 5), (_) {
      if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        unawaited(_loadProviderMatches());
        unawaited(_loadAppConfig());
      }
    });
    _matchUpdateTimer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        unawaited(_syncMatchUpdates());
      }
    });
    _clockTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted && WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        setState(() => _clockTick++);
      }
    });
    unawaited(StreamSourceService.trackViewerEvent(eventName: 'app_open'));
    _matchScrollController.addListener(_onMatchScroll);
    _loadMatches();
    _loadProviderMatches();
    _loadAnnouncement();
    _loadAppConfig();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      unawaited(_syncMatchUpdates());
      final last = _lastProviderRefresh;
      if (last == null || DateTime.now().difference(last) >= const Duration(minutes: 5)) {
        unawaited(_loadProviderMatches());
      }
      unawaited(_loadAppConfig());
    }
  }

  Future<void> _syncMatchUpdates() async {
    if (!mounted || _isSyncingMatchUpdates || _isLoadingMatches ||
        _isLoadingMoreMatches ||
        WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) {
      return;
    }
    _isSyncingMatchUpdates = true;
    // Refresh every page already loaded, rather than applying update-only
    // records. The updates endpoint cannot represent deletions, so a removed
    // finished match would otherwise remain in this in-memory catalogue.
    final targetCount = matches.length;
    try {
      final refreshed = <MatchModel>[];
      var offset = 0;
      var hasMore = true;
      while (hasMore && (refreshed.isEmpty || refreshed.length < targetCount) && offset <= 5000) {
        final page = await StreamSourceService.fetchMatchPage(
          limit: _matchPageSize,
          offset: offset,
        );
        final records = page['matches'] as List<Map<String, dynamic>>;
        refreshed.addAll(records.map(_matchFromServer));
        offset += records.length;
        hasMore = page['has_more'] == true && records.isNotEmpty;
        if (records.isEmpty) break;
      }
      if (!mounted) return;
      setState(() {
        matches
          ..clear()
          ..addAll(refreshed);
        _matchOffset = refreshed.length;
        _hasMoreMatches = hasMore;
        _loadMoreError = null;
      });
    } catch (_) {
      // Keep the last successful catalogue if a refresh temporarily fails.
    } finally {
      _isSyncingMatchUpdates = false;
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _matchUpdateTimer?.cancel();
    _providerRefreshTimer?.cancel();
    _clockTimer?.cancel();
    _matchScrollController
      ..removeListener(_onMatchScroll)
      ..dispose();
    super.dispose();
  }

  void _onMatchScroll() {
    if (!_matchScrollController.hasClients ||
        !_hasMoreMatches ||
        _isLoadingMatches ||
        _isLoadingMoreMatches) return;
    if (_matchScrollController.position.extentAfter < 500) {
      _loadMoreMatches();
    }
  }

  void _checkForShortPage() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_matchScrollController.hasClients ||
          !_hasMoreMatches || _isLoadingMoreMatches) return;
      if (_matchScrollController.position.extentAfter < 500) {
        _loadMoreMatches();
      }
    });
  }

  Future<void> _loadMatches() async {
    if (_isLoadingMatches) return;
    final generation = ++_catalogueRequestGeneration;
    setState(() {
      _isLoadingMatches = true;
      _isLoadingMoreMatches = false;
      _matchLoadError = null;
      _loadMoreError = null;
      _matchOffset = 0;
      _hasMoreMatches = true;
    });
    try {
      final page = await StreamSourceService.fetchMatchPage(
        limit: _matchPageSize, offset: 0);
      final records = page['matches'] as List<Map<String, dynamic>>;
      final loaded = records.map(_matchFromServer).toList(growable: false);
      if (!mounted || generation != _catalogueRequestGeneration) return;
      setState(() {
        matches
          ..clear()
          ..addAll(loaded);
        _matchOffset = records.length;
        _hasMoreMatches = page['has_more'] == true;
        _isLoadingMatches = false;
      });
      _checkForShortPage();
    } catch (error) {
      if (!mounted || generation != _catalogueRequestGeneration) return;
      setState(() {
        _isLoadingMatches = false;
        _matchLoadError = error.toString().replaceFirst('Exception: ', '');
      });
    }
  }

  Future<void> _loadMoreMatches() async {
    if (_isLoadingMatches || _isLoadingMoreMatches || !_hasMoreMatches) return;
    final generation = _catalogueRequestGeneration;
    setState(() {
      _isLoadingMoreMatches = true;
      _loadMoreError = null;
    });
    try {
      final page = await StreamSourceService.fetchMatchPage(
        limit: _matchPageSize, offset: _matchOffset);
      final records = page['matches'] as List<Map<String, dynamic>>;
      final loaded = records.map(_matchFromServer).toList(growable: false);
      if (!mounted || generation != _catalogueRequestGeneration) return;
      final existingIds = matches.map((match) => match.id).toSet();
      final unique = loaded.where((match) => existingIds.add(match.id)).toList();
      setState(() {
        matches.addAll(unique);
        _matchOffset += records.length;
        _hasMoreMatches = page['has_more'] == true && records.isNotEmpty;
        _isLoadingMoreMatches = false;
      });
      _checkForShortPage();
    } catch (error) {
      if (!mounted || generation != _catalogueRequestGeneration) return;
      setState(() {
        _isLoadingMoreMatches = false;
        _loadMoreError = error.toString().replaceFirst('Exception: ', '');
      });
    }
  }

  Map<String, dynamic>? _providerPayload(Map<String, dynamic>? response) {
    if (response == null) return null;
    final raw = response['matches'] ?? response['data'];
    if (raw is! List) return <String, dynamic>{'matches': <dynamic>[]};
    return <String, dynamic>{'matches': raw};
  }

  Map<String, dynamic>? _nestedProviderTeam(dynamic value) {
    if (value is! Map) return null;
    final data = value['data'];
    if (data is Map) return Map<String, dynamic>.from(data);
    return Map<String, dynamic>.from(value);
  }

  String _providerText(dynamic value, [String fallback = '']) {
    if (value == null) return fallback;
    final text = value.toString().trim();
    return text.isEmpty ? fallback : text;
  }

  MatchModel? _footballProviderMatch(Map<String, dynamic> row) {
    final id = _providerText(row['fixture_id'] ?? row['id']);
    final home = _providerText(row['home_team']);
    final away = _providerText(row['away_team']);
    if (id.isEmpty || home.isEmpty || away.isEmpty) return null;
    final rawStatus = _providerText(row['status']).toUpperCase();
    const liveStatuses = {'LIVE', 'HT', '1H', '2H', 'ET', 'PENS', 'INPLAY', 'IN_PLAY'};
    const finishedStatuses = {'FT', 'AET', 'PEN', 'FINISHED', 'COMPLETED', 'FULL_TIME'};
    final live = liveStatuses.contains(rawStatus);
    final finished = finishedStatuses.contains(rawStatus);
    final kickoff = DateTime.tryParse(_providerText(row['kickoff_utc']))?.toLocal();
    if (finished && kickoff != null && DateTime.now().difference(kickoff) > const Duration(hours: 12)) return null;
    final homeGoals = row['home_goals'];
    final awayGoals = row['away_goals'];
    final hasScore = homeGoals is num && awayGoals is num;
    final score = hasScore ? '${homeGoals.toInt()} - ${awayGoals.toInt()}' : '';
    final minute = _providerText(row['minute']);
    final league = _providerText(row['league'], 'Football');
    final title = '$home vs $away';
    final details = <String, dynamic>{
      'id': 'sportapi-$id', 'title': title, 'sport': 'Football',
      'status': live ? 'live' : finished ? 'finished' : 'upcoming',
      'scheduled_at': kickoff?.toUtc().toIso8601String(),
      'updated_at': null, 'venue': '',
      'provider_source': 'SportAPI.ai',
      'summary': [league, _providerText(row['country']), if (minute.isNotEmpty) minute,
        if (score.isNotEmpty) score].where((part) => part.isNotEmpty).join(' • '),
      'teams': [
        {'team_name': home, 'score': homeGoals?.toString() ?? ''},
        {'team_name': away, 'score': awayGoals?.toString() ?? ''},
      ],
      'statistics': <dynamic>[],
    };
    return MatchModel(
      id: 'sportapi-$id', title: title, team1: home, team2: away,
      team1LogoUrl: row['home_team_id'] is int ? StreamSourceService.footballTeamLogoUrl(row['home_team_id'] as int) : '',
      team2LogoUrl: row['away_team_id'] is int ? StreamSourceService.footballTeamLogoUrl(row['away_team_id'] as int) : '',
      isLive: live, isFinished: finished,
      time: live ? 'LIVE NOW' : finished ? 'FINISHED' : 'SCHEDULED',
      streamUrl: '', sport: 'Football', tournamentName: league,
      scheduledAt: kickoff, scoreText: score, providerSource: 'SportAPI.ai',
      externalData: details,
    );
  }

  String _cricketTeamName(Map<String, dynamic>? team, dynamic fallbackId) =>
      _providerText(team?['name'], 'Team ${_providerText(fallbackId, 'TBA')}');

  String _cricketRunText(dynamic runs, dynamic teamId) {
    if (runs is! List) return '';
    for (final item in runs.whereType<Map>()) {
      final run = Map<String, dynamic>.from(item);
      if (_providerText(run['team_id']) != _providerText(teamId)) continue;
      final score = _providerText(run['score']);
      final wickets = run['wickets'];
      final overs = _providerText(run['overs']);
      if (score.isEmpty) return '';
      return '$score${wickets is num ? '/${wickets.toInt()}' : ''}${overs.isNotEmpty ? ' ($overs ov)' : ''}';
    }
    return '';
  }

  MatchModel? _cricketProviderMatch(Map<String, dynamic> row) {
    final id = _providerText(row['id']);
    if (id.isEmpty) return null;
    final homeTeam = _nestedProviderTeam(row['localteam']);
    final awayTeam = _nestedProviderTeam(row['visitorteam']);
    final home = _cricketTeamName(homeTeam, row['localteam_id']);
    final away = _cricketTeamName(awayTeam, row['visitorteam_id']);
    final rawStatus = _providerText(row['status']).toLowerCase();
    final finished = rawStatus.contains('finish') || rawStatus.contains('result') ||
        rawStatus.contains('abandon') || rawStatus.contains('cancel');
    final live = !finished && (row['live'] == true ||
        rawStatus.contains('inning') || rawStatus.contains('stump') ||
        rawStatus.contains('break') || rawStatus.contains('tea') ||
        rawStatus.contains('lunch') || rawStatus.contains('day '));
    final kickoff = DateTime.tryParse(_providerText(row['starting_at']))?.toLocal();
    if (finished && kickoff != null && DateTime.now().difference(kickoff) > const Duration(hours: 12)) return null;
    final homeScore = _cricketRunText(row['runs'], row['localteam_id']);
    final awayScore = _cricketRunText(row['runs'], row['visitorteam_id']);
    final score = [homeScore, awayScore].where((value) => value.isNotEmpty).join('  •  ');
    final league = _providerText(_nestedProviderTeam(row['league'])?['name'], 'Cricket');
    final title = '$home vs $away';
    final details = <String, dynamic>{
      'id': 'sportmonks-$id', 'title': title, 'sport': 'Cricket',
      'status': live ? 'live' : finished ? 'finished' : 'upcoming',
      'scheduled_at': kickoff?.toUtc().toIso8601String(),
      'updated_at': _providerText(row['updated_at']),
      'venue': _providerText(_nestedProviderTeam(row['venue'])?['name']),
      'provider_source': 'Sportmonks',
      'summary': [league, _providerText(row['note']), if (score.isNotEmpty) score]
          .where((part) => part.isNotEmpty).join(' • '),
      'teams': [
        {'team_name': home, 'score': homeScore},
        {'team_name': away, 'score': awayScore},
      ],
      'statistics': <dynamic>[],
    };
    return MatchModel(
      id: 'sportmonks-$id', title: title, team1: home, team2: away,
      team1LogoUrl: _providerText(homeTeam?['image_path']),
      team2LogoUrl: _providerText(awayTeam?['image_path']),
      isLive: live, isFinished: finished,
      time: live ? 'LIVE NOW' : finished ? 'FINISHED' : 'SCHEDULED',
      streamUrl: '', sport: 'Cricket', tournamentName: league,
      scheduledAt: kickoff, scoreText: score, providerSource: 'Sportmonks',
      externalData: details,
    );
  }

  Future<void> _loadProviderMatches() async {
    if (_isLoadingProviderMatches) return;
    _isLoadingProviderMatches = true;
    _lastProviderRefresh = DateTime.now();
    final today = DateTime.now();
    Future<Map<String, dynamic>?> safe(Future<Map<String, dynamic>> request) async {
      try { return await request; } catch (_) { return null; }
    }
    try {
      final responses = await Future.wait<Map<String, dynamic>?>([
        safe(StreamSourceService.fetchCricketFixtures(today)),
        safe(StreamSourceService.fetchCricketLive()),
        safe(StreamSourceService.fetchFootballFixtures(today)),
      ]);
      if (!mounted) return;
      // A failed provider must not erase its last successful feed. Successful
      // empty responses are authoritative and may clear stale provider matches.
      final next = <String, MatchModel>{};
      final cricketAvailable = responses[0] != null || responses[1] != null;
      final footballAvailable = responses[2] != null;
      if (cricketAvailable) {
        for (final response in responses.take(2)) {
          final payload = _providerPayload(response);
          for (final item in (payload?['matches'] as List? ?? const [])) {
            if (item is Map) {
              final match = _cricketProviderMatch(Map<String, dynamic>.from(item));
              if (match != null) next[match.id] = match;
            }
          }
        }
      } else {
        for (final match in _providerMatches.where((item) => item.sport == 'Cricket')) {
          next[match.id] = match;
        }
      }
      if (footballAvailable) {
        final payload = _providerPayload(responses[2]);
        for (final item in (payload?['matches'] as List? ?? const [])) {
          if (item is Map) {
            final match = _footballProviderMatch(Map<String, dynamic>.from(item));
            if (match != null) next[match.id] = match;
          }
        }
      } else {
        for (final match in _providerMatches.where((item) => item.sport == 'Football')) {
          next[match.id] = match;
        }
      }
      setState(() {
        _providerMatches
          ..clear()
          ..addAll(next.values);
      });
    } finally {
      _isLoadingProviderMatches = false;
    }
  }

  Future<void> _loadAppConfig() async {
    try {
      final data = await StreamSourceService.fetchAppConfig();
      if (!mounted) return;
      setState(() {
        _appName = (data['app_name'] as String).trim().isEmpty
            ? 'Cricket Guru' : (data['app_name'] as String).trim();
        _homeMessage = data['home_message'] as String;
        _maintenanceEnabled = data['maintenance_enabled'] == true;
        _maintenanceMessage = data['maintenance_message'] as String;
        _contactEmail = (data['contact_email'] ?? '').toString().trim();
        _telegramUrl = (data['telegram_url'] ?? '').toString().trim();
        _updateUrl = (data['update_url'] ?? '').toString().trim();
        _copyrightText = (data['copyright_text'] ?? '').toString();
      });
    } catch (_) {
      // Firebase Remote Config is a fallback only; server settings stay primary.
      final fallback = RemoteAppConfigService.getFallbackConfig();
      if (fallback == null || !mounted) return;
      setState(() {
        _appName = (fallback['app_name'] as String?)?.trim().isNotEmpty == true
            ? (fallback['app_name'] as String).trim() : 'Cricket Guru';
        _homeMessage = fallback['home_message'] as String? ?? '';
        _maintenanceEnabled = fallback['maintenance_enabled'] == true;
        _maintenanceMessage = fallback['maintenance_message'] as String? ?? '';
        _contactEmail = (fallback['contact_email'] as String? ?? '').trim();
        _telegramUrl = (fallback['telegram_url'] as String? ?? '').trim();
        _updateUrl = (fallback['update_url'] as String? ?? '').trim();
        _copyrightText = fallback['copyright_text'] as String? ?? '';
      });
    }
  }

  Future<void> _loadAnnouncement() async {
    try {
      final data = await StreamSourceService.fetchAnnouncement();
      if (!mounted) return;
      setState(() {
        _announcementText = data['text'] as String;
        _announcementLink = data['link_url'] as String;
        _announcementEnabled = data['enabled'] == true && _announcementText.isNotEmpty;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _announcementText = '';
        _announcementLink = '';
        _announcementEnabled = false;
      });
    }
  }

  MatchModel _matchFromServer(Map<String, dynamic> record) {
    final id = (record['id'] ?? '').toString().trim();
    final title = (record['title'] ?? '').toString().trim();
    final sport = (record['sport'] ?? '').toString().trim();
    final status = (record['status'] ?? '').toString().toLowerCase();
    if (id.isEmpty || title.isEmpty || !{'upcoming', 'live', 'finished'}.contains(status)) {
      throw const FormatException('Server returned an invalid match record.');
    }
    final scheduledAt = DateTime.tryParse((record['scheduled_at'] ?? '').toString())?.toLocal();
    final startedAt = DateTime.tryParse((record['started_at'] ?? '').toString())?.toLocal();
    final finishedAt = DateTime.tryParse((record['finished_at'] ?? '').toString())?.toLocal();
    final teams = title.split(RegExp(r'\s+(?:vs?\.?|v)\s+', caseSensitive: false));
    final team1 = (record['team1_name'] ?? '').toString().trim().isNotEmpty
        ? (record['team1_name'] ?? '').toString().trim()
        : (teams.isNotEmpty ? teams.first.trim() : title);
    final team2 = (record['team2_name'] ?? '').toString().trim().isNotEmpty
        ? (record['team2_name'] ?? '').toString().trim()
        : (teams.length > 1 ? teams.sublist(1).join(' vs ').trim() : 'TBA');
    final time = status == 'live'
        ? 'LIVE NOW'
        : status == 'finished'
            ? 'FINISHED'
            : scheduledAt == null
                ? 'SCHEDULE TBA'
                : '${scheduledAt.day.toString().padLeft(2, '0')}/${scheduledAt.month.toString().padLeft(2, '0')}  ${scheduledAt.hour.toString().padLeft(2, '0')}:${scheduledAt.minute.toString().padLeft(2, '0')}';
    return MatchModel(
      id: id,
      title: title,
      team1: team1.isEmpty ? title : team1,
      team2: team2.isEmpty ? 'TBA' : team2,
      team1LogoUrl: (record['team1_logo_url'] ?? '').toString(),
      team2LogoUrl: (record['team2_logo_url'] ?? '').toString(),
      team1FlagUrl: (record['team1_flag_url'] ?? '').toString(),
      team2FlagUrl: (record['team2_flag_url'] ?? '').toString(),
      logoCredits: [
        (record['team1_logo_license'] ?? '').toString(),
        (record['team1_logo_attribution'] ?? '').toString(),
        (record['team1_logo_source_page'] ?? '').toString(),
        (record['team2_logo_license'] ?? '').toString(),
        (record['team2_logo_attribution'] ?? '').toString(),
        (record['team2_logo_source_page'] ?? '').toString(),
      ].where((value) => value.trim().isNotEmpty).toSet().join(' • '),
      tournamentLogoUrl: (record['tournament_logo_url'] ?? '').toString(),
      tournamentName: (record['tournament_name'] ?? '').toString(),
      isLive: status == 'live',
      isFinished: status == 'finished',
      time: time,
      streamUrl: '',
      sport: sport,
      scheduledAt: scheduledAt,
      startedAt: startedAt,
      finishedAt: finishedAt,
    );
  }

  bool _isCricket(MatchModel match) =>
      (match.sport.isNotEmpty ? match.sport : match.title).toLowerCase().contains('cricket');
  bool _isFootball(MatchModel match) =>
      (match.sport.isNotEmpty ? match.sport : match.title).toLowerCase().contains('football');

  List<MatchModel> get _visibleMatches {
    return [...matches, ..._providerMatches].where((match) {
      final categoryMatches = _category == 'All Sports' ||
          (_category == 'Cricket' && _isCricket(match)) ||
          (_category == 'Football' && _isFootball(match));
      final filterMatches = _matchFilter == 'All' ||
          (_matchFilter == 'Live' && match.isLive && !match.isFinished) ||
          (_matchFilter == 'Upcoming' && match.isUpcoming) ||
          (_matchFilter == 'Today' && _isToday(match)) ||
          (_matchFilter == 'Finished' && match.isFinished);
      final searchMatches = _searchText.isEmpty ||
          match.title.toLowerCase().contains(_searchText.toLowerCase()) ||
          match.team1.toLowerCase().contains(_searchText.toLowerCase()) ||
          match.team2.toLowerCase().contains(_searchText.toLowerCase());
      return categoryMatches && filterMatches && searchMatches;
    }).toList();
  }

  Future<void> _search() async {
    final controller = TextEditingController(text: _searchText);
    final result = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: panel,
        title: const Text('Search matches', style: TextStyle(color: Colors.white)),
        content: TextField(
          controller: controller,
          autofocus: true,
          style: const TextStyle(color: Colors.white),
          decoration: const InputDecoration(
            hintText: 'Team or tournament name',
            hintStyle: TextStyle(color: Colors.white54),
          ),
          onSubmitted: (value) => Navigator.pop(dialogContext, value),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, ''),
            child: const Text('Clear'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text),
            child: const Text('Search'),
          ),
        ],
      ),
    );
    controller.dispose();
    if (result != null) setState(() => _searchText = result.trim());
  }

  void _openChannels() {
    Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => const ChannelManagerScreen()),
    );
  }

  Future<void> _openFloatingPlayer() async {
    final unique = <String, MatchModel>{};
    for (final match in matches) {
      if (match.isLive && match.externalData.isEmpty) {
        unique.putIfAbsent(match.id, () => match);
      }
    }
    final available = <MatchModel>[];
    for (final match in unique.values) {
      try {
        final sources = await StreamSourceService.fetchHealthySourceRecords(match.id);
        if (sources.isNotEmpty) available.add(match);
      } catch (_) {
        // Skip matches whose approved live sources cannot be verified right now.
      }
    }
    if (available.isEmpty) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text(
            'এখন চালু থাকা কোনো যাচাইকৃত ভিডিও স্ট্রিম পাওয়া যায়নি।')),
        );
      }
      return;
    }
    final selected = await showModalBottomSheet<MatchModel>(
      context: context,
      backgroundColor: panel,
      builder: (sheetContext) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            const Padding(
              padding: EdgeInsets.all(16),
              child: Text('Floating Player — Live Matches',
                style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
            ),
            for (final match in available)
              ListTile(
                leading: const Icon(Icons.play_circle_fill, color: orange),
                title: Text(match.title, style: const TextStyle(color: Colors.white)),
                subtitle: const Text('Verified approved live source',
                  style: TextStyle(color: Colors.white60)),
                onTap: () => Navigator.pop(sheetContext, match),
              ),
          ],
        ),
      ),
    );
    if (!mounted || selected == null) return;
    Navigator.push(context, MaterialPageRoute(
      builder: (_) => PlayerScreen(match: selected, relatedMatches: matches),
    ));
  }

  Widget _filterChip(String label, IconData? icon) {
    final selected = _matchFilter == label;
    return Padding(
      padding: const EdgeInsets.only(right: 8),
      child: ChoiceChip(
        selected: selected,
        onSelected: (_) => setState(() => _matchFilter = label),
        avatar: icon == null
            ? null
            : Icon(icon, size: 16, color: selected ? Colors.white : Colors.white70),
        label: Text(label),
        labelStyle: TextStyle(
          color: selected ? Colors.white : Colors.white70,
          fontWeight: FontWeight.bold,
        ),
        selectedColor: orange,
        backgroundColor: panel,
        side: BorderSide(color: selected ? orange : Colors.white24),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(13)),
      ),
    );
  }

  Widget _sectionTitle(String title, IconData icon) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 18, 4, 10),
      child: Row(
        children: [
          Icon(icon, color: orange, size: 25),
          const SizedBox(width: 8),
          Text(title, style: const TextStyle(
            color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold)),
          const Spacer(),
          TextButton(
            onPressed: () => setState(() {
              if (title.startsWith('Live')) {
                _matchFilter = 'Live';
              } else if (title.startsWith('Finished')) {
                _matchFilter = 'Finished';
              } else {
                _matchFilter = 'Upcoming';
              }
            }),
            child: const Text('View All  →',
                style: TextStyle(color: orange, fontWeight: FontWeight.bold)),
          ),
        ],
      ),
    );
  }

  String _twoDigits(int value) => value.toString().padLeft(2, '0');

  String _formatMatchDate(DateTime value) =>
      '${_twoDigits(value.day)}/${_twoDigits(value.month)}/${value.year}';

  String _formatMatchTime(DateTime value) {
    final hour = value.hour % 12 == 0 ? 12 : value.hour % 12;
    return '${_twoDigits(hour)}:${_twoDigits(value.minute)} ${value.hour >= 12 ? 'PM' : 'AM'}';
  }

  String _formatDuration(Duration value) {
    final seconds = value.inSeconds < 0 ? 0 : value.inSeconds;
    final hours = seconds ~/ 3600;
    final minutes = (seconds % 3600) ~/ 60;
    final remaining = seconds % 60;
    return '${_twoDigits(hours)}:${_twoDigits(minutes)}:${_twoDigits(remaining)}';
  }

  Widget _teamIdentity(String name, String logoUrl, String flagUrl, {required bool alignEnd}) {
    final flag = _teamCountryFlag(name);
    final logo = logoUrl.trim().isNotEmpty
        ? Image(
            image: _matchLogoProvider(logoUrl),
            width: 48,
            height: 48,
            fit: BoxFit.contain,
            errorBuilder: (_, __, ___) =>
                const Icon(Icons.shield_outlined, color: Colors.white54, size: 42),
          )
        : const Icon(Icons.shield_outlined, color: Colors.white54, size: 42);
    final flagUri = Uri.tryParse(flagUrl.trim());
    final hasFlagImage = flagUri != null &&
        (flagUri.scheme == 'https' || flagUri.scheme == 'http') &&
        flagUri.host.isNotEmpty;
    final fallbackFlag = flag.isEmpty
        ? const SizedBox.shrink()
        : Text(flag, style: const TextStyle(fontSize: 21));
    final flagWidget = Padding(
      padding: const EdgeInsets.symmetric(horizontal: 2),
      child: hasFlagImage
          ? Image(
              image: _matchLogoProvider(flagUrl.trim()),
              width: 28,
              height: 19,
              fit: BoxFit.contain,
              errorBuilder: (_, __, ___) => fallbackFlag,
            )
          : fallbackFlag,
    );
    final label = Flexible(
      child: Text(
        name,
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
        textAlign: alignEnd ? TextAlign.right : TextAlign.left,
        style: const TextStyle(
          color: Colors.white,
          fontWeight: FontWeight.w700,
          fontSize: 13,
        ),
      ),
    );
    return Row(
      mainAxisAlignment: alignEnd ? MainAxisAlignment.end : MainAxisAlignment.start,
      children: alignEnd
          ? [label, const SizedBox(width: 7), flagWidget, logo]
          : [logo, flagWidget, const SizedBox(width: 7), label],
    );
  }

  Widget _matchCard(MatchModel match) {
    final live = match.isLive && !match.isFinished;
    final scheduled = match.scheduledAt;
    final now = DateTime.now();
    final remaining = scheduled == null ? null : scheduled.difference(now);
    final actualStarted = match.startedAt;
    final elapsed = actualStarted == null ? null : now.difference(actualStarted);
    final liveElapsed = elapsed == null || elapsed.isNegative
        ? Duration.zero
        : elapsed;
    final upcomingTime = scheduled == null ? 'TIME TBA' : _formatMatchTime(scheduled);
    final countdown = remaining == null
        ? 'Kick-off time to be announced'
        : remaining.inSeconds <= 0
            ? 'Starting soon'
            : 'Starts in ${_formatDuration(remaining)}';

    return GestureDetector(
      onTap: () {
        unawaited(StreamSourceService.trackViewerEvent(
          eventName: 'match_open', matchId: match.id,
        ));
        // Every live match card opens the player directly.
        // The player resolves approved, healthy stream sources for this match.
        final canPlayDirectly = live; 
        if (canPlayDirectly) {
          unawaited(StreamSourceService.trackViewerEvent(
            eventName: 'player_open', matchId: match.id,
          ));
          Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => PlayerScreen(match: match, relatedMatches: matches)),
          );
        } else {
          Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => MatchDetailsScreen(match: match)),
          );
        }
      },
      child: Container(
        margin: const EdgeInsets.only(bottom: 13),
        padding: const EdgeInsets.all(2),
        decoration: BoxDecoration(
          gradient: LinearGradient(
            colors: live
                ? [const Color(0xFFFF4757), const Color(0xFFFF6B00)]
                : [const Color(0xFFFF6B00), const Color(0xFFFF3D35)],
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
          ),
          borderRadius: BorderRadius.circular(25),
        ),
        child: Container(
          padding: const EdgeInsets.fromLTRB(11, 11, 11, 12),
          decoration: BoxDecoration(
            color: const Color(0xFF192331),
            borderRadius: BorderRadius.circular(23),
          ),
          child: Column(
            children: [
              Row(
                children: [
                  if (match.tournamentLogoUrl.trim().isNotEmpty)
                    Image(
                      image: _matchLogoProvider(match.tournamentLogoUrl),
                      height: 25,
                      width: 28,
                      fit: BoxFit.contain,
                      errorBuilder: (_, __, ___) =>
                          const Icon(Icons.emoji_events, color: orange, size: 22),
                    )
                  else
                    Icon(
                      match.sport.toLowerCase().contains('football')
                          ? Icons.sports_soccer
                          : Icons.sports_cricket,
                      color: orange,
                      size: 22,
                    ),
                  const SizedBox(width: 7),
                  Expanded(
                    child: Text(
                      match.tournamentName.trim().isNotEmpty
                          ? match.tournamentName
                          : match.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                        color: Colors.white,
                        fontWeight: FontWeight.w800,
                        fontSize: 15,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 13),
              Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Expanded(
                    flex: 4,
                    child: _teamIdentity(match.team1, match.team1LogoUrl, match.team1FlagUrl, alignEnd: false),
                  ),
                  const SizedBox(width: 5),
                  Expanded(
                    flex: 3,
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (live) ...[
                          AnimatedOpacity(
                            opacity: _clockTick.isEven ? 1 : 0.35,
                            duration: const Duration(milliseconds: 450),
                            child: const Text(
                              '● LIVE',
                              style: TextStyle(
                                color: Color(0xFFFF5265),
                                fontSize: 14,
                                fontWeight: FontWeight.w900,
                                letterSpacing: 1.2,
                              ),
                            ),
                          ),
                          const SizedBox(height: 5),
                          Text(
                            match.scoreText.isNotEmpty
                                ? match.scoreText
                                : actualStarted == null
                                    ? 'TIME UNVERIFIED'
                                    : _formatDuration(liveElapsed),
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              color: actualStarted == null ? Colors.white70 : Colors.white,
                              fontSize: actualStarted == null ? 10 : 21,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                        ] else if (match.isFinished) ...[
                          Text(
                            match.scoreText.isNotEmpty ? match.scoreText : 'FULL TIME',
                            style: TextStyle(
                              color: Colors.white70,
                              fontSize: 13,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                        ] else ...[
                          Text(
                            upcomingTime,
                            textAlign: TextAlign.center,
                            style: const TextStyle(
                              color: Color(0xFF43C8FF),
                              fontSize: 19,
                              fontWeight: FontWeight.w900,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            scheduled == null ? 'Date TBA' : _formatMatchDate(scheduled),
                            textAlign: TextAlign.center,
                            style: const TextStyle(
                              color: Colors.white70,
                              fontSize: 12,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  const SizedBox(width: 5),
                  Expanded(
                    flex: 4,
                    child: _teamIdentity(match.team2, match.team2LogoUrl, match.team2FlagUrl, alignEnd: true),
                  ),
                ],
              ),
              if (match.logoCredits.trim().isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 5, bottom: 2),
                  child: Text('Logo credits: ${match.logoCredits}',
                    textAlign: TextAlign.center,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(color: Colors.white38, fontSize: 8)),
                ),
              const SizedBox(height: 12),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 6),
                decoration: BoxDecoration(
                  color: const Color(0xFF101923),
                  borderRadius: BorderRadius.circular(18),
                ),
                child: Text(
                  live
                      ? (match.scoreText.isNotEmpty ? 'LIVE • ${match.scoreText}' : actualStarted == null ? 'LIVE • START TIME NOT VERIFIED' : 'MATCH IN PROGRESS')
                      : match.isFinished
                          ? (match.scoreText.isNotEmpty ? 'MATCH COMPLETED • ${match.scoreText}' : 'MATCH COMPLETED')
                          : countdown,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    color: live
                        ? const Color(0xFFFF6574)
                        : match.isFinished
                            ? Colors.white60
                            : Colors.white,
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _bottomItem(String label, IconData icon) {
    final selected = _category == label;
    return Expanded(
      child: GestureDetector(
        onTap: () {
          if (label == 'Channel') {
            _openChannels();
          } else {
            setState(() {
              _category = label;
              _matchFilter = 'All';
            });
          }
        },
        child: Container(
          margin: const EdgeInsets.symmetric(horizontal: 3),
          padding: const EdgeInsets.symmetric(vertical: 9, horizontal: 2),
          decoration: BoxDecoration(
            color: selected ? const Color(0xFF21170F) : panel,
            border: Border.all(color: orange, width: selected ? 2.2 : 1.4),
            borderRadius: BorderRadius.circular(17),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, color: selected ? orange : Colors.white, size: 25),
              const SizedBox(height: 3),
              FittedBox(
                child: Text(label, style: const TextStyle(
                  color: Colors.white, fontWeight: FontWeight.bold, fontSize: 11)),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final visibleMatches = _visibleMatches;
    final liveMatches = visibleMatches.where((m) => m.isLive && !m.isFinished).toList();
    final upcomingMatches = visibleMatches.where((m) => m.isUpcoming).toList();
    final finishedMatches = visibleMatches.where((m) => m.isFinished).toList();
    final catalogueItems = <Widget>[
      if (liveMatches.isNotEmpty) ...[
        _sectionTitle('Live Matches', Icons.local_fire_department),
        ...liveMatches.map(_matchCard),
      ],
      if (upcomingMatches.isNotEmpty) ...[
        _sectionTitle('Upcoming Matches', Icons.local_fire_department),
        ...upcomingMatches.map(_matchCard),
      ],
      if (finishedMatches.isNotEmpty) ...[
        _sectionTitle('Finished Matches', Icons.check_circle),
        ...finishedMatches.map(_matchCard),
      ],
      if (visibleMatches.isEmpty)
        const Padding(
          padding: EdgeInsets.only(top: 60),
          child: Center(child: Text('No matches found.',
            style: TextStyle(color: Colors.white60, fontSize: 15))),
        ),
    ];

    return Scaffold(
      backgroundColor: background,
      appBar: AppBar(
        backgroundColor: background,
        leading: Builder(
          builder: (context) => IconButton(
            icon: const Icon(Icons.menu, color: Colors.white),
            onPressed: () => Scaffold.of(context).openDrawer(),
          ),
        ),
        title: Text(_appName, maxLines: 1, overflow: TextOverflow.ellipsis,
          style: const TextStyle(color: Colors.white,
            fontWeight: FontWeight.w900, fontSize: 21)),
        actions: [
          IconButton(
            tooltip: 'Notifications',
            icon: const Icon(Icons.notifications_none, color: Colors.white),
            onPressed: () => Navigator.push(
              context,
              MaterialPageRoute(builder: (_) => const NotificationCenterScreen()),
            ),
          ),
          IconButton(
            tooltip: 'Refresh',
            icon: const Icon(Icons.refresh, color: Colors.white),
            onPressed: () {
              setState(() {
                _matchFilter = 'All';
                _category = 'All Sports';
                _searchText = '';
              });
              _loadMatches();
              _loadProviderMatches();
            },
          ),
          IconButton(
            tooltip: 'Search',
            icon: const Icon(Icons.search, color: Colors.white),
            onPressed: _search,
          ),
          IconButton(
            tooltip: 'Multi screen',
            icon: const Icon(Icons.grid_view, color: orange),
            onPressed: () => Navigator.push(context,
              MaterialPageRoute(builder: (_) => MultiScreen(liveMatches: matches.where((match) => match.isLive && !match.isFinished && match.externalData.isEmpty).toList(growable: false)))),
          ),
        ],
      ),
      drawer: SideDrawer(
        onSelectSport: (sport) {
          setState(() {
            _category = sport;
            _matchFilter = 'All';
            _searchText = '';
          });
          unawaited(_loadProviderMatches());
        },
        onOpenChannels: _openChannels,
        onOpenFloatingPlayer: _openFloatingPlayer,
        onOpenMultiScreen: () => Navigator.push(context, MaterialPageRoute(
          builder: (_) => MultiScreen(liveMatches: matches.where((match) =>
            match.isLive && !match.isFinished && match.externalData.isEmpty).toList(growable: false)),
        )),
        telegramUrl: _telegramUrl,
        contactEmail: _contactEmail,
        updateUrl: _updateUrl,
        copyrightText: _copyrightText,
      ),
      body: Column(
        children: [
          if (_maintenanceEnabled && _maintenanceMessage.isNotEmpty)
            Container(
              width: double.infinity,
              margin: const EdgeInsets.fromLTRB(12, 8, 12, 6),
              padding: const EdgeInsets.all(11),
              decoration: BoxDecoration(
                color: Colors.redAccent.withOpacity(0.12),
                border: Border.all(color: Colors.redAccent.withOpacity(0.8)),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Row(children: [
                const Icon(Icons.build_circle_outlined, color: Colors.orangeAccent),
                const SizedBox(width: 9),
                Expanded(child: Text(_maintenanceMessage,
                  style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600))),
              ]),
            ),
          if (_homeMessage.isNotEmpty)
            Container(
              width: double.infinity,
              margin: const EdgeInsets.fromLTRB(12, 6, 12, 8),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: panel,
                borderRadius: BorderRadius.circular(9),
                border: Border.all(color: Colors.white12),
              ),
              child: Text(_homeMessage,
                style: const TextStyle(color: Colors.white70, fontSize: 12)),
            ),
          if (_announcementEnabled)
            InkWell(
              onTap: _announcementLink.isEmpty ? null : () async {
                final uri = Uri.tryParse(_announcementLink);
                if (uri != null) await launchUrl(uri, mode: LaunchMode.externalApplication);
              },
              borderRadius: BorderRadius.circular(13),
              child: Container(
                margin: const EdgeInsets.fromLTRB(12, 8, 12, 10),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
                decoration: BoxDecoration(
                  color: orange.withOpacity(0.08),
                  border: Border.all(color: orange, width: 1.6),
                  borderRadius: BorderRadius.circular(13),
                  boxShadow: [BoxShadow(color: orange.withOpacity(0.18), blurRadius: 9)],
                ),
                child: Row(children: [
                  const Icon(Icons.campaign, color: orange, size: 22),
                  const SizedBox(width: 10),
                  Expanded(child: _AnnouncementMarquee(
                    text: _announcementText,
                    style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
                  )),
                  if (_announcementLink.isNotEmpty)
                    const Icon(Icons.chevron_right, color: Colors.white),
                ]),
              ),
            ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10),
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(children: [
                _filterChip('All', null),
                _filterChip('Live', Icons.circle),
                _filterChip('Upcoming', Icons.calendar_month),
                _filterChip('Today', Icons.today),
                _filterChip('Finished', Icons.check_circle),
              ]),
            ),
          ),
          Expanded(
            child: _category == 'Channel'
                ? const Center(child: Text('Open Channel to manage your channels.',
                    style: TextStyle(color: Colors.white70)))
                : _isLoadingMatches && matches.isEmpty
                    ? const Center(child: CircularProgressIndicator(color: orange))
                    : _matchLoadError != null && matches.isEmpty
                        ? Center(
                            child: Padding(
                              padding: const EdgeInsets.all(24),
                              child: Column(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  const Icon(Icons.cloud_off, color: Colors.white54, size: 42),
                                  const SizedBox(height: 12),
                                  Text(_matchLoadError!, textAlign: TextAlign.center,
                                    style: const TextStyle(color: Colors.white70)),
                                  const SizedBox(height: 12),
                                  ElevatedButton.icon(
                                    onPressed: _loadMatches,
                                    icon: const Icon(Icons.refresh),
                                    label: const Text('Try Again'),
                                  ),
                                ],
                              ),
                            ),
                          )
                        : RefreshIndicator(
                            onRefresh: _loadMatches,
                            color: orange,
                            backgroundColor: panel,
                            child: ListView.builder(
                              controller: _matchScrollController,
                              physics: const AlwaysScrollableScrollPhysics(),
                              padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
                              itemCount: catalogueItems.length +
                                  ((_isLoadingMoreMatches || _loadMoreError != null) ? 1 : 0),
                              itemBuilder: (context, index) {
                                if (index < catalogueItems.length) {
                                  return catalogueItems[index];
                                }
                                if (_loadMoreError != null) {
                                  return Padding(
                                    padding: const EdgeInsets.symmetric(vertical: 18),
                                    child: Center(
                                      child: TextButton.icon(
                                        onPressed: _loadMoreMatches,
                                        icon: const Icon(Icons.refresh),
                                        label: const Text('Could not load more. Tap to retry.'),
                                      ),
                                    ),
                                  );
                                }
                                return const Padding(
                                  padding: EdgeInsets.symmetric(vertical: 22),
                                  child: Center(
                                    child: CircularProgressIndicator(color: orange),
                                  ),
                                );
                              },
                            ),
                          ),
          ),
          SafeArea(
            top: false,
            child: Container(
              padding: const EdgeInsets.fromLTRB(5, 5, 5, 7),
              decoration: const BoxDecoration(
                color: background,
                border: Border(top: BorderSide(color: Colors.white10)),
              ),
              child: Row(children: [
                _bottomItem('All Sports', Icons.emoji_events),
                _bottomItem('Cricket', Icons.sports_cricket),
                _bottomItem('Football', Icons.sports_soccer),
                _bottomItem('Channel', Icons.live_tv),
              ]),
            ),
          ),
        ],
      ),
    );
  }
}


/// Automatically scrolls long announcement text from right to left.
class _AnnouncementMarquee extends StatefulWidget {
  const _AnnouncementMarquee({required this.text, required this.style});

  final String text;
  final TextStyle style;

  @override
  State<_AnnouncementMarquee> createState() => _AnnouncementMarqueeState();
}

class _AnnouncementMarqueeState extends State<_AnnouncementMarquee>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: const Duration(seconds: 12),
  )..repeat();

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final painter = TextPainter(
          text: TextSpan(text: widget.text, style: widget.style),
          maxLines: 1,
          textDirection: Directionality.of(context),
        )..layout();
        final textWidth = painter.width;

        const gap = 48.0;
        final loopWidth = textWidth + gap;
        return ClipRect(
          child: SizedBox(
            height: painter.height,
            child: AnimatedBuilder(
              animation: _controller,
              builder: (context, child) => Transform.translate(
                offset: Offset(-_controller.value * loopWidth, 0),
                child: child,
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox(
                    width: textWidth,
                    child: Text(widget.text, maxLines: 1, style: widget.style),
                  ),
                  const SizedBox(width: gap),
                  SizedBox(
                    width: textWidth,
                    child: Text(widget.text, maxLines: 1, style: widget.style),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}
