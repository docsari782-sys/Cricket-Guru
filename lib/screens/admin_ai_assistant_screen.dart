import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_markdown/flutter_markdown.dart';

class AdminAiAssistantScreen extends StatefulWidget {
  final String adminToken;
  const AdminAiAssistantScreen({super.key, this.adminToken = ''});

  @override
  State<AdminAiAssistantScreen> createState() => _AdminAiAssistantScreenState();
}

class _AdminAiAssistantScreenState extends State<AdminAiAssistantScreen> {
  static const String _baseUrl = String.fromEnvironment(
    'CRICKET_GURU_API_BASE_URL',
    defaultValue: '',
  );
  final _token = TextEditingController();
  final _question = TextEditingController();
  final _agentInput = TextEditingController();
  final _reason = TextEditingController();
  final _confirmation = TextEditingController();
  final _matchId = TextEditingController();
  String _action = 'bot_start';
  String _answer = '';
  List<Map<String, String>> _agentMessages = [];
  Map<String, dynamic>? _agentDraft;
  bool _agentReady = false;
  String? _agentConfirmationId;
  Map<String, dynamic>? _agentStatusOperation;
  bool _agentStatusReady = false;
  String? _agentSnapshotLabel;
  String? _agentToolReceipt;
  String? _agentStatusConfirmationId;
String _streamAnalysis = '';
  List<Map<String, dynamic>> _streamCandidates = [];
  Map<String, dynamic>? _streamProposal;
  String? _error;
  bool _busy = false;
  bool _showTools = false;
  List<Map<String, dynamic>> _requests = [];
  List<Map<String, dynamic>> _pendingOwnerActions = [];
  List<Map<String, dynamic>> _sourceQueue = [];
  Map<String, dynamic>? _operations;
  Map<String, dynamic>? _proposal;
  Map<String, dynamic>? _providerStatus;
  Map<String, dynamic>? _providerHealth;

  String? _conversationId;
  String? _lastPersistedMessageKey;
  bool _historyAvailable = true;

  @override
  void initState() {
    super.initState();
    _token.text = widget.adminToken;
    if (_token.text.trim().isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _restoreLatestConversation();
        _refreshOwnerActions();
      });
    }
  }

  String _messageKey(String role, String content) => '$role|$content';

  Future<String> _ensureConversation() async {
    if (_conversationId != null) return _conversationId!;
    final result = await _request('/v1/ai/conversations', method: 'POST');
    _conversationId = (result['conversation_id'] ?? '').toString();
    if (_conversationId!.isEmpty) throw Exception('Could not create AI conversation.');
    return _conversationId!;
  }

  Future<void> _persistConversationMessage(String role, String content) async {
    final trimmed = content.trim();
    if (trimmed.isEmpty) return;
    if (!_historyAvailable) return;
    final key = _messageKey(role, trimmed);
    if (_lastPersistedMessageKey == key) return;
    try {
      final id = await _ensureConversation();
      await _request('/v1/ai/platform/conversations/$id/messages',
          method: 'POST', body: {'role': role, 'content': trimmed});
      _lastPersistedMessageKey = key;
    } catch (_) {
      // Keep the live AI chat usable while an isolated test backend is not deployed.
      // History automatically resumes when the persistence API is available.
      _historyAvailable = false;
      if (mounted) {
        setState(() => _error = 'Chat history service is not available on this server yet. You can continue chatting; history will resume when the updated backend is connected.');
      }
    }
  }

  Future<void> _restoreLatestConversation() async {
    if (!mounted || _token.text.trim().isEmpty) return;
    try {
      final list = await _request('/v1/ai/conversations');
      final items = list['conversations'];
      if (items is! List || items.isEmpty) return;
      final latest = items.first;
      if (latest is! Map) return;
      final id = (latest['conversation_id'] ?? '').toString();
      if (id.isEmpty) return;
      final detail = await _request('/v1/ai/conversations/$id/messages');
      final rawMessages = detail['messages'];
      final restored = rawMessages is List
          ? rawMessages.whereType<Map>().map((item) => <String, String>{
                'role': (item['role'] ?? 'assistant').toString(),
                'content': (item['content'] ?? '').toString(),
              }).where((item) => item['content']!.isNotEmpty).toList()
          : <Map<String, String>>[];
      if (!mounted) return;
      setState(() {
        _conversationId = id;
        _agentMessages = restored.take(100).toList();
        _lastPersistedMessageKey = restored.isEmpty
            ? null
            : _messageKey(restored.last['role']!, restored.last['content']!);
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _historyAvailable = false;
        _error = 'Chat history is not enabled on the connected server yet. Live AI chat remains available.';
      });
    }
  }

  @override
  void dispose() {
    _token.dispose();
    _question.dispose();
    _agentInput.dispose();
    _reason.dispose();
    _confirmation.dispose();
    _matchId.dispose();
    super.dispose();
  }

  Uri _uri(String path) {
    if (_baseUrl.isEmpty) {
      throw Exception('CRICKET_GURU_API_BASE_URL is not configured in the app build.');
    }
    final base = Uri.tryParse(_baseUrl);
    if (base == null || !base.hasAuthority ||
        (base.scheme != 'https' && base.scheme != 'http')) {
      throw Exception('Invalid server API URL.');
    }
    return base.replace(path: '${base.path.replaceFirst(RegExp(r'/+$'), '')}$path');
  }

  Future<Map<String, dynamic>> _request(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? body,
  }) async {
    if (_token.text.trim().isEmpty) throw Exception('Owner token is required.');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 6);
    try {
      final uri = _uri(path);
      final request = method == 'POST'
          ? await client.postUrl(uri).timeout(const Duration(seconds: 8))
          : await client.getUrl(uri).timeout(const Duration(seconds: 8));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer ${_token.text.trim()}');
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (body != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(body));
      }
      final response = await request.close().timeout(const Duration(seconds: 50));
      final text = await response.transform(utf8.decoder).join();
      final decoded = text.isEmpty ? <String, dynamic>{} : jsonDecode(text);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final detail = decoded is Map ? decoded['detail'] : null;
        throw Exception(detail ?? 'Server request failed (${response.statusCode}).');
      }
      if (decoded is! Map<String, dynamic>) throw const FormatException('Invalid server response.');
      return decoded;
    } finally {
      client.close(force: true);
    }
  }

  Future<void> _run(Future<void> Function() task) async {
    if (_busy) return;
    setState(() { _busy = true; _error = null; });
    try {
      await task();
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _ask() => _run(() async {
    if (_question.text.trim().isEmpty) return;
    final result = await _request('/v1/ai/ask', method: 'POST',
        body: {'message': _question.text.trim()});
    if (!mounted) return;
    setState(() => _answer = (result['answer'] ?? '').toString());
  });

  bool _isTransientAiError(Object error) {
    final message = error.toString().toLowerCase();
    return message.contains('temporarily unavailable') ||
        message.contains('temporarily rate limited') ||
        message.contains('rate limit') ||
        message.contains('too many requests') ||
        message.contains('timeoutexception') ||
        message.contains('timed out') ||
        message.contains('connection failed') ||
        message.contains('socketexception') ||
        message.contains('connection reset') ||
        message.contains('network is unreachable');
  }

  Future<Map<String, dynamic>> _requestAgentTurn(
      List<Map<String, String>> history) async {
    Object? lastError;
    for (var attempt = 0; attempt < 2; attempt++) {
      try {
        return await _request('/v1/ai/agent/turn', method: 'POST', body: {
          'messages': history,
        });
      } catch (error) {
        lastError = error;
        if (!_isTransientAiError(error) || attempt == 1) rethrow;
        await Future.delayed(Duration(milliseconds: 800 * (1 << attempt)));
      }
    }
    throw lastError ?? Exception('AI request failed. Please try again.');
  }

  Future<void> _agentTurn() => _run(() async {
    final message = _agentInput.text.trim();
    if (message.isEmpty) return;
    final history = [..._agentMessages];
    // Keep the last unsent user message visible and avoid duplicating it on retry.
    if (history.isEmpty ||
        history.last['role'] != 'user' ||
        history.last['content'] != message) {
      history.add({'role': 'user', 'content': message});
    }
    final boundedHistory = history.take(16).toList();
    if (mounted) setState(() => _agentMessages = boundedHistory);
    final conversationId = await _ensureConversation();
    final result = await _request('/v1/ai/conversations/$conversationId/turn',
        method: 'POST', body: {'message': message});
    if (!mounted) return;
    final reply = (result['reply'] ?? '').toString();
    final rawDraft = result['match_draft'];
    final rawOperation = result['match_operation'];
    final mode = (result['analysis_mode'] ?? '').toString();
    final retrievedAt = (result['data_retrieved_at'] ?? '').toString();
    final rawToolExecution = result['tool_execution'];
    final rawToolExecutions = result['tool_executions'];
    final toolExecutions = rawToolExecutions is List
        ? rawToolExecutions.whereType<Map>().toList()
        : rawToolExecution is Map
            ? [rawToolExecution]
            : <Map>[];
    final toolNames = toolExecutions
        .map((item) => (item['tool'] ?? '').toString())
        .where((name) => name.isNotEmpty)
        .toSet()
        .join(', ');
    final hasPendingProposal = toolExecutions.any((item) {
      final proposal = item['proposal'];
      return proposal is Map &&
          proposal['status'] == 'pending_owner_approval';
    });
    final toolCallCount = (result['tool_calls_executed'] is int)
        ? result['tool_calls_executed'] as int
        : toolExecutions.length;
    setState(() {
      _agentMessages = [
        ...boundedHistory,
        {'role': 'assistant', 'content': reply},
      ].take(16).toList();
      _agentDraft = rawDraft is Map
          ? Map<String, dynamic>.from(rawDraft)
          : null;
      _agentReady = result['ready_for_owner_review'] == true;
      _agentConfirmationId = _agentReady ? DateTime.now().microsecondsSinceEpoch.toString() : null;
      _agentStatusOperation = rawOperation is Map
          ? Map<String, dynamic>.from(rawOperation)
          : null;
      _agentStatusReady = result['operation_ready'] == true;
      _agentStatusConfirmationId = _agentStatusReady
          ? DateTime.now().microsecondsSinceEpoch.toString()
          : null;
      _agentSnapshotLabel = mode == 'match_monitoring'
          ? 'Read-only match monitoring snapshot • $retrievedAt'
          : mode == 'live_match_analysis' || mode == 'live_match_selection'
              ? 'Live match data • $retrievedAt'
              : null;
      _agentToolReceipt = toolNames.isEmpty
          ? null
          : hasPendingProposal
              ? 'Approval requested • $toolNames • No change executed'
              : 'Tools executed • $toolNames • $toolCallCount calls';
      _agentInput.clear();
    });
    if (hasPendingProposal) await _refreshOwnerActions();
  });

  Future<void> _refreshOwnerActions() async {
    if (_token.text.trim().isEmpty) return;
    try {
      final result = await _request('/v1/ai/platform/actions');
      final raw = result['actions'];
      if (!mounted) return;
      setState(() => _pendingOwnerActions = raw is List
          ? raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e))
              .where((e) => e['status'] == 'pending_owner_approval').toList()
          : []);
    } catch (_) {
      // The AI chat remains usable if the isolated approval API is not deployed.
    }
  }

  Future<void> _reviewOwnerAction(Map<String, dynamic> action, String decision) => _run(() async {
    final id = (action['action_id'] ?? '').toString();
    final phrase = (action['confirmation'] ?? '').toString();
    if (id.isEmpty || phrase.isEmpty) throw Exception('Action confirmation details are missing.');
    if (decision == 'approve') {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('AI-এর কাজ অনুমোদন করবেন?'),
          content: Text(
            'এই পরিবর্তনটি Backend-এ বাস্তবায়িত হবে। আগে তথ্য যাচাই করুন।\n\n'
            '${action['summary']}\n\nConfirmation: $phrase',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(context, false),
                child: const Text('বাতিল')),
            ElevatedButton(onPressed: () => Navigator.pop(context, true),
                child: const Text('অনুমোদন ও চালু')),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }
    final result = await _request('/v1/ai/platform/actions/$id/review', method: 'POST',
        body: {'decision': decision, 'confirmation': phrase});
    if (!mounted) return;
    final status = (result['status'] ?? '').toString();
    final resultData = result['result'];
    final receipt = resultData is Map
        ? '\nResult: ${jsonEncode(resultData)}'
        : '';
    setState(() {
      _agentMessages = [
        ..._agentMessages,
        {'role': 'assistant', 'content':
          decision == 'approve'
              ? 'Owner approval result: $status.$receipt'
              : 'AI action rejected. No changes were made.'},
      ].take(16).toList();
    });
    await _refreshOwnerActions();
  });

  Future<void> _submitAgentMatchDraft() => _run(() async {
    final draft = _agentDraft;
    if (draft == null || !_agentReady) return;
    final confirmationId = _agentConfirmationId ??
        DateTime.now().microsecondsSinceEpoch.toString();
    _agentConfirmationId = confirmationId;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('ম্যাচ যোগ নিশ্চিত করবেন?'),
        content: Text(
          'তথ্যগুলো যাচাই করুন। Confirm করলে ম্যাচটি সরাসরি Cricket Guru Backend-এ যোগ হবে এবং Viewer catalogue-এ যাচাই করা হবে.\n\n'
          '${draft['title']}\nSport: ${draft['sport']}\nStatus: ${draft['status']}\n'
          'Kickoff (UTC): ${draft['scheduled_at'] ?? '—'}',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Edit / বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('নিশ্চিত করে ম্যাচ যোগ')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final result = await _request('/v1/ai/agent/create-match',
        method: 'POST', body: {...draft, 'confirmation_id': confirmationId});
    if (!mounted) return;
    setState(() {
      _agentDraft = null;
      _agentReady = false;
      _agentConfirmationId = null;
      _agentMessages = [
        ..._agentMessages,
        {'role': 'assistant', 'content':
          'ম্যাচটি সফলভাবে Backend-এ যোগ হয়েছে এবং Viewer catalogue-এ যাচাই করা হয়েছে। Match ID: ${result['match_id']}।'},
      ].take(16).toList();
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('Match added and verified: ${result['match_id']}')),
    );
  });

  Future<void> _confirmAgentMatchStatus() => _run(() async {
    final operation = _agentStatusOperation;
    if (operation == null || !_agentStatusReady) return;
    final matchId = (operation['match_id'] ?? '').toString();
    final targetStatus = (operation['target_status'] ?? '').toString();
    final confirmationId = _agentStatusConfirmationId ??
        DateTime.now().microsecondsSinceEpoch.toString();
    _agentStatusConfirmationId = confirmationId;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('ম্যাচের অবস্থা পরিবর্তন করবেন?'),
        content: Text(
          'নির্দিষ্ট ম্যাচের স্ট্যাটাস পরিবর্তন করবেন?\n\n'
          'Match ID: $matchId\n'
          'Current status: ${targetStatus == 'live' ? 'Upcoming' : 'Live'}\n'
          'New status: ${targetStatus.toUpperCase()}\n\n'
          'পরিবর্তনের আগে Backend বর্তমান স্ট্যাটাস যাচাই করবে এবং পরে Viewer catalogue-এ মিলিয়ে দেখবে।',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('পরিবর্তন নিশ্চিত করুন')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final result = await _request('/v1/ai/agent/update-match-status',
        method: 'POST', body: {
          'confirmation_id': confirmationId,
          'match_id': matchId,
          'target_status': targetStatus,
        });
    if (!mounted) return;
    setState(() {
      _agentStatusOperation = null;
      _agentStatusReady = false;
      _agentStatusConfirmationId = null;
      _agentMessages = [
        ..._agentMessages,
        {'role': 'assistant', 'content':
          'ম্যাচের স্ট্যাটাস সফলভাবে ${result['status']} করা হয়েছে। Backend ও Viewer catalogue যাচাই সফল। Match ID: ${result['match_id']}।'},
      ].take(16).toList();
    });
  });

  void _clearAgentConversation() {
    setState(() {
      _conversationId = null;
      _lastPersistedMessageKey = null;
      _agentMessages = [];
      _agentDraft = null;
      _agentReady = false;
      _agentConfirmationId = null;
      _agentStatusOperation = null;
      _agentStatusReady = false;
      _agentStatusConfirmationId = null;
      _agentSnapshotLabel = null;
      _agentInput.clear();
    });
  }

  Future<void> _analyzeStreams() => _run(() async {
    final id = _matchId.text.trim();
    if (id.isEmpty) throw Exception('যে ম্যাচ বিশ্লেষণ করতে চান তার Match ID লিখুন।');
    final result = await _request('/v1/ai/stream-analysis', method: 'POST',
        body: {'match_id': id});
    if (!mounted) return;
    final raw = result['recommendations'];
    setState(() {
      _streamAnalysis = (result['analysis'] ?? '').toString();
      _streamCandidates = raw is List
          ? raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList()
          : [];
      _streamProposal = null;
      _confirmation.clear();
    });
  });

  Future<void> _proposeStreamPriority(Map<String, dynamic> candidate) => _run(() async {
    final id = _matchId.text.trim();
    final sourceId = (candidate['source_id'] ?? '').toString();
    if (id.isEmpty || sourceId.isEmpty) throw Exception('Match ID বা Source ID পাওয়া যায়নি।');
    final result = await _request('/v1/ai/actions/propose', method: 'POST', body: {
      'action': 'stream_priority_set',
      'match_id': id,
      'source_id': sourceId,
      'target_priority': 1,
      'reason': 'Owner review: promote eligible same-match backup source ${sourceId}',
    });
    if (!mounted) return;
    setState(() {
      _streamProposal = result;
      _confirmation.clear();
    });
    await _refreshRequests();
  });

  Future<void> _approveStreamPriority() => _run(() async {
    final proposal = _streamProposal;
    if (proposal == null) return;
    final code = _confirmation.text.trim();
    if (code.isEmpty) throw Exception('Confirmation Code লিখুন।');
    await _request('/v1/ai/actions/${proposal['action_id']}/approve',
        method: 'POST', body: {'confirmation': code});
    if (!mounted) return;
    setState(() { _streamProposal = null; _confirmation.clear(); });
    await _loadRequests();
  });

  Future<void> _refreshRequests() async {
    final result = await _request('/v1/ai/actions');
    final raw = result['actions'];
    if (!mounted) return;
    setState(() => _requests = raw is List
        ? raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList()
        : []);
  }

  Future<void> _refreshOperations() async {
    final results = await Future.wait([
      _request('/v1/bot/status'),
      _request('/v1/streams/health-summary'),
      _request('/v1/streams/recovery-performance?hours=12'),
      _request('/v1/streams/reliability-alerts?status=open&limit=20'),
      _request('/v1/telegram/status'),
    ]);
    if (!mounted) return;
    setState(() => _operations = {
      'bot': results[0],
      'streams': results[1],
      'recovery': results[2],
      'alerts': results[3],
      'telegram': results[4],
    });
  }

  Future<void> _loadRequests() => _run(() async {
    await _refreshRequests();
    await _refreshOperations();
  });

  Future<void> _propose() => _run(() async {
    if (_reason.text.trim().length < 5) {
      throw Exception('কারণ কমপক্ষে ৫ অক্ষরের লিখুন।');
    }
    final result = await _request('/v1/ai/actions/propose', method: 'POST',
        body: {'action': _action, 'reason': _reason.text.trim()});
    if (!mounted) return;
    setState(() {
      _proposal = result;
      _confirmation.clear();
    });
    await _refreshRequests();
  });

  Future<void> _approve(String id) => _run(() async {
    final code = _confirmation.text.trim();
    if (code.isEmpty) throw Exception('Confirmation Code লিখুন।');
    await _request('/v1/ai/actions/$id/approve', method: 'POST',
        body: {'confirmation': code});
    if (!mounted) return;
    setState(() { _proposal = null; _confirmation.clear(); });
    await _loadRequests();
  });

  Future<void> _cancel(String id) => _run(() async {
    await _request('/v1/ai/actions/$id/cancel', method: 'POST',
        body: {'reason': 'অ্যাডমিন প্যানেল থেকে মালিক বাতিল করেছেন'});
    await _loadRequests();
  });

  Future<void> _loadProviderStatus() => _run(() async {
    final result = await _request('/v1/ai/providers');
    if (!mounted) return;
    setState(() => _providerStatus = result);
  });

  Future<void> _checkProviderHealth() => _run(() async {
    final result = await _request('/v1/ai/providers/health-check', method: 'POST');
    if (!mounted) return;
    setState(() => _providerHealth = result);
  });

  Future<void> _loadSourceQueue() => _run(() async {
    final result = await _request('/v1/ai/agent/source-candidates?status=pending_review&limit=100');
    final items = result['items'];
    setState(() => _sourceQueue = items is List
        ? items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList()
        : []);
  });

  Future<void> _importM3uPlaylist() => _run(() async {
    final controller = TextEditingController();
    final content = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('M3U তালিকা যোগ করুন'),
        content: SizedBox(
          width: double.maxFinite,
          child: TextField(
            controller: controller,
            minLines: 8,
            maxLines: 16,
            autofocus: true,
            decoration: const InputDecoration(
              hintText: '#EXTM3U\\n#EXTINF:-1, Channel name\\nhttps://example.com/live.m3u8',
              border: OutlineInputBorder(),
            ),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context),
              child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(context, controller.text),
              child: const Text('যাচাইয়ের জন্য যোগ')),
        ],
      ),
    );
    final playlist = (content ?? '').trim();
    controller.dispose();
    if (playlist.isEmpty) return;
    final result = await _request('/v1/ai/agent/source-playlist-import',
        method: 'POST', body: {'content': playlist, 'sport': 'Cricket'});
    final loaded = await _request('/v1/ai/agent/source-candidates?status=pending_review&limit=100');
    final items = loaded['items'];
    if (!mounted) return;
    setState(() {
      _sourceQueue = items is List
          ? items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList()
          : [];
      _streamAnalysis = 'Playlist parsed: ${result['parsed_count'] ?? 0}; '
          'new: ${result['stored_count'] ?? 0}; duplicates: ${result['duplicates'] ?? 0}; '
          'rejected: ${result['rejected'] ?? 0}. Nothing was fetched or activated.';
    });
  });

  Future<void> _probeSource(Map<String, dynamic> source) => _run(() async {
    final result = await _request('/v1/ai/agent/source-probe', method: 'POST',
        body: {'source_id': source['source_id']});
    final refreshed = await _request('/v1/ai/agent/source-candidates?status=pending_review&limit=100');
    final items = refreshed['items'];
    if (!mounted) return;
    setState(() {
      _sourceQueue = items is List
          ? items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList()
          : [];
      _streamAnalysis = 'HLS health: ${result['technical_status']}; '
          'HTTP: ${result['http_status'] ?? '—'}; '
          'Playlist valid: ${result['playlist_valid'] == true ? 'Yes' : 'No'}. '
          'Rights remain unverified; source was not activated.';
    });
  });

  Future<void> _reviewSource(Map<String, dynamic> source, String decision) => _run(() async {
    await _request('/v1/ai/agent/source-review', method: 'POST', body: {
      'source_id': source['source_id'],
      'decision': decision,
      'notes': decision == 'approved'
          ? 'Owner reviewed and approved; activation remains a separate action.'
          : 'Owner rejected this candidate.',
    });
    final refreshed = await _request('/v1/ai/agent/source-candidates?status=pending_review&limit=100');
    final items = refreshed['items'];
    setState(() => _sourceQueue = items is List
        ? items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList()
        : []);
  });

  Color _statusColor(String value) {
    if (value == 'executed') return Colors.greenAccent;
    if (value == 'pending') return Colors.orangeAccent;
    if (value == 'expired' || value == 'cancelled') return Colors.white54;
    return Colors.redAccent;
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(_showTools ? 'AI ও অনুমোদন' : 'Cricket Guru AI সহকারী',
            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
        actions: [
          IconButton(
            tooltip: _showTools ? 'Back to chat' : 'AI tools',
            onPressed: () => setState(() => _showTools = !_showTools),
            icon: Icon(_showTools ? Icons.chat_bubble_outline : Icons.tune,
                color: Colors.white),
          ),
          if (_showTools)
            IconButton(onPressed: _busy ? null : _loadRequests,
                icon: const Icon(Icons.refresh, color: Colors.white)),
          if (!_showTools)
            IconButton(
              tooltip: 'New chat',
              onPressed: _busy ? null : _clearAgentConversation,
              icon: const Icon(Icons.add_comment_outlined, color: Colors.white),
            ),
        ],
      ),
      body: _showTools ? ListView(
        padding: const EdgeInsets.all(16),
        children: [
          _panel(
            'Admin সংযোগ',
            Column(children: [
              const Text('আপনার Admin লগইন স্বয়ংক্রিয়ভাবে ব্যবহার হচ্ছে। আলাদা Token লিখতে হবে না।',
                  style: TextStyle(color: Colors.white70, fontSize: 12)),
              const SizedBox(height: 8),
              _button('অনুমোদনের কাজ দেখুন', Icons.sync, _loadRequests),
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'AI সংযোগের অবস্থা',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text(
                'Gemini, Groq ও ঐচ্ছিক OpenAI Provider-এর বর্তমান server configuration দেখুন। Connection Test করলে active provider-এ একটি ছোট test request যাবে; কোনো API key স্ক্রিনে দেখানো হবে না।',
                style: TextStyle(color: Colors.white60, fontSize: 12),
              ),
              const SizedBox(height: 8),
              Row(children: [
                Expanded(child: _button('AI সংযোগ দেখুন', Icons.hub, _loadProviderStatus)),
                const SizedBox(width: 8),
                Expanded(child: _button('Test Connection', Icons.network_check, _checkProviderHealth)),
              ]),
              if (_providerStatus != null) ...[
                const SizedBox(height: 10),
                _operationLine('Active AI',
                    '${_providerStatus!['active_provider'] ?? 'manual'} • ${_providerStatus!['active_model'] ?? '—'}'),
                _operationLine('Failover',
                    _providerStatus!['failover_enabled'] == true ? 'Enabled' : 'Disabled'),
                ...((_providerStatus!['providers'] is List)
                    ? (_providerStatus!['providers'] as List).whereType<Map>().map((item) =>
                        _operationLine(
                          '${item['name']}',
                          '${item['model']} • ${item['tier']}',
                        ))
                    : <Widget>[]),
              ],
              if (_providerHealth != null) ...[
                const SizedBox(height: 8),
                _operationLine('Connection Test',
                    '${_providerHealth!['status'] ?? 'Unknown'} • ${_providerHealth!['latency_ms'] ?? '—'} ms'),
                _operationLine('Tested Provider',
                    '${_providerHealth!['provider'] ?? '—'} • ${_providerHealth!['model'] ?? '—'}'),
              ],
              const Text(
                'Groq account-এর plan ও model quota অনুযায়ী সীমা/খরচ প্রযোজ্য হতে পারে। নতুন Provider সক্রিয় করতে server-side secret ও explicit enable flag প্রয়োজন।',
                style: TextStyle(color: Colors.white54, fontSize: 11),
              ),
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'Sports Stream Source Review Queue',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('AI-সংগৃহীত ওয়েব, M3U ও M3U8 উৎস এখানে Review-এর জন্য আসে। Approve করলেও Stream চালু হবে না; Rights authorization আলাদাভাবে যাচাই করতে হবে।',
                  style: TextStyle(color: Colors.white60, fontSize: 12)),
              const SizedBox(height: 8),
              _button('Import M3U Playlist to Review', Icons.playlist_add,
                  _importM3uPlaylist),
              const SizedBox(height: 6),
              _button('Load Pending Sports Sources', Icons.playlist_add_check, _loadSourceQueue),
              if (_streamAnalysis.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(_streamAnalysis,
                      style: const TextStyle(color: Colors.lightGreenAccent, fontSize: 11)),
                ),
              if (_sourceQueue.isEmpty)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: Text('এখনো কোনো Pending source লোড করা হয়নি।',
                      style: TextStyle(color: Colors.white54, fontSize: 12)),
                ),
              ..._sourceQueue.map((source) => Container(
                margin: const EdgeInsets.only(top: 10),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: const Color(0xFF141b27),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.white12),
                ),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text((source['source_name'] ?? 'Unnamed source').toString(),
                      style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 4),
                  SelectableText((source['url'] ?? '').toString(),
                      style: const TextStyle(color: Colors.lightBlueAccent, fontSize: 11)),
                  Text('Type: ${source['source_type']} • Rights: ${source['authorization_status']} • Review: ${source['review_status']}',
                      style: const TextStyle(color: Colors.white54, fontSize: 11)),
                  Text('Sport: ${source['sport'] ?? 'Unknown'} • Match: ${source['match_reference'] ?? 'Unassigned'}',
                      style: const TextStyle(color: Colors.white54, fontSize: 11)),
                  Text('Technical: ${source['technical_status'] ?? 'Not checked'} • Discovered: ${source['discovered_from'] ?? 'Unknown'}',
                      style: const TextStyle(color: Colors.white54, fontSize: 10)),
                  const SizedBox(height: 8),
                  if (source['source_type'] == 'hls_m3u8' && source['review_status'] != 'rejected')
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: _button('Test HLS Health', Icons.network_check,
                          () => _probeSource(source)),
                    ),
                  Row(children: [
                    Expanded(child: _button('Approve', Icons.verified, () => _reviewSource(source, 'approved'))),
                    const SizedBox(width: 8),
                    Expanded(child: _button('বাতিল করুন', Icons.block, () => _reviewSource(source, 'rejected'))),
                  ]),
                ]),
              )),
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'Live Operations Overview (Read-only)',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              _button('Refresh Server, Stream & Telegram Status', Icons.monitor_heart,
                  _loadRequests),
              if (_operations == null)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: Text('Owner token দিয়ে অনুমোদনের কাজ দেখুন চাপলে operational summary আসবে।',
                      style: TextStyle(color: Colors.white54, fontSize: 12)),
                )
              else ...[
                const SizedBox(height: 10),
                _operationLine('Automation Bot',
                    (_operations!['bot']?['enabled'] == true ||
                     _operations!['bot']?['enabled'] == 1 ||
                     _operations!['bot']?['enabled'] == '1') ? 'Enabled' : 'Stopped'),
                _operationLine('Live stream sources',
                    '${_operations!['streams']?['live_source_count'] ?? 0}'),
                _operationLine('Stream reliability groups',
                    (_operations!['streams']?['by_reliability'] ?? {}).toString()),
                _operationLine('Playback recovery (12h)',
                    'Switch success: ${_operations!['recovery']?['player']?['source_switch_success'] ?? _operations!['recovery']?['player']?['source_switch_success'] ?? '—'}'
                    ' | Failed: ${_operations!['recovery']?['player']?['source_switch_failed'] ?? _operations!['recovery']?['player']?['source_switch_failed'] ?? '—'}'),
                _operationLine('Open reliability alerts',
                    '${_operations!['alerts']?['count'] ?? 0}'),
                _operationLine('Telegram',
                    (_operations!['telegram']?['configured'] == true ? 'Configured' : 'Not configured')
                    + ((_operations!['telegram']?['enabled'] == true) ? ' • Enabled' : ' • Disabled')),
                const Text('এগুলো সার্ভারের বর্তমান API response; এই Dashboard শুধু তথ্য পড়ে, কোনো source বা channel পরিবর্তন করে না।',
                    style: TextStyle(color: Colors.white54, fontSize: 11)),
              ],
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'Read-only AI Assistant',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              TextField(
                controller: _question,
                minLines: 2,
                maxLines: 5,
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Ask about Cricket Guru operations...'),
              ),
              const SizedBox(height: 8),
              _button('Ask AI', Icons.auto_awesome, _ask),
              if (_answer.isNotEmpty) ...[
                const SizedBox(height: 12),
                SelectableText(_answer, style: const TextStyle(color: Colors.white, height: 1.45)),
              ],
              const SizedBox(height: 8),
              const Text('AI কেবল পরামর্শ দেয়। এটি নিজে কোনো সার্ভার অ্যাকশন চালাতে পারে না।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'AI Match Assistant • Bengali Conversation',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text(
                'ম্যাচ যোগ, Upcoming থেকে Live, অথবা Live থেকে Finished পরিচালনার নির্দেশ দিন। AI প্রয়োজনীয় তথ্য ও exact Match ID সংগ্রহ করে Preview দেখাবে। Read-only টুল তথ্য যাচাই করতে পারে; পরিবর্তনের আগে আপনার Confirm প্রয়োজন।',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
              const SizedBox(height: 10),
              if (_agentMessages.isEmpty)
                const Text('উদাহরণ: “একটা ম্যাচ যোগ করতে হবে, আমাকে সাহায্য করো।”',
                    style: TextStyle(color: Colors.white54, fontSize: 12)),
              if (_agentSnapshotLabel != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Text(_agentSnapshotLabel!,
                      style: const TextStyle(color: Colors.lightBlueAccent, fontSize: 10)),
                ),
              if (_agentToolReceipt != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Text(_agentToolReceipt!,
                      style: const TextStyle(color: Colors.greenAccent, fontSize: 10)),
                ),
              if (_pendingOwnerActions.isNotEmpty) ...[
                const SizedBox(height: 10),
                const Text('AI-এর কাজ অনুমোদন তালিকা',
                    style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                ..._pendingOwnerActions.map((action) => Container(
                  margin: const EdgeInsets.only(top: 8, bottom: 6),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFF2B2B22),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: Colors.amber.withOpacity(0.35)),
                  ),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text((action['summary'] ?? '').toString(),
                        style: const TextStyle(color: Colors.white, fontSize: 13)),
                    const SizedBox(height: 6),
                    Text('Expires: ${action['expires_at'] ?? '—'}',
                        style: const TextStyle(color: Colors.white54, fontSize: 10)),
                    Text('Type: ${action['action_type'] ?? '—'}',
                        style: const TextStyle(color: Colors.white54, fontSize: 10)),
                    const SizedBox(height: 8),
                    Wrap(spacing: 8, children: [
                      ElevatedButton(
                        onPressed: _busy ? null : () => _reviewOwnerAction(action, 'approve'),
                        child: const Text('যাচাই ও অনুমোদন'),
                      ),
                      OutlinedButton(
                        onPressed: _busy ? null : () => _reviewOwnerAction(action, 'reject'),
                        child: const Text('বাতিল করুন'),
                      ),
                    ]),
                  ]),
                )),
              ],
              ..._agentMessages.map((message) {
                final isUser = message['role'] == 'user';
                return Align(
                  alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
                  child: Container(
                    constraints: const BoxConstraints(maxWidth: 320),
                    margin: const EdgeInsets.only(bottom: 7),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: isUser ? const Color(0xFF26384d) : const Color(0xFF1c222d),
                      borderRadius: BorderRadius.circular(9),
                    ),
                    child: isUser
                        ? Text(message['content'] ?? '',
                            style: const TextStyle(color: Colors.white, height: 1.35, fontSize: 12))
                        : MarkdownBody(
                            data: message['content'] ?? '',
                            selectable: true,
                            styleSheet: MarkdownStyleSheet(
                              p: const TextStyle(color: Colors.white, height: 1.4, fontSize: 12),
                              h1: const TextStyle(color: Colors.white, fontSize: 17, fontWeight: FontWeight.bold),
                              h2: const TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.bold),
                              h3: const TextStyle(color: Colors.white, fontSize: 13, fontWeight: FontWeight.bold),
                              strong: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold),
                              em: const TextStyle(color: Colors.white70, fontStyle: FontStyle.italic),
                              code: const TextStyle(color: Colors.orangeAccent, fontSize: 11),
                              tableHead: const TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold, fontSize: 11),
                              tableBody: const TextStyle(color: Colors.white, fontSize: 11),
                              blockquote: const TextStyle(color: Colors.white70, fontSize: 12),
                              horizontalRuleDecoration: const BoxDecoration(border: Border(top: BorderSide(color: Colors.white24))),
                            ),
                          ),
                  ),
                );
              }),
              TextField(
                controller: _agentInput,
                minLines: 2,
                maxLines: 4,
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('এখানে বাংলায় বা English-এ লিখুন...'),
                onSubmitted: (_) => _agentTurn(),
              ),
              const SizedBox(height: 8),
              Row(children: [
                Expanded(child: _button(_error == null ? 'Send' : 'Retry Send', Icons.send, _agentTurn)),
                const SizedBox(width: 8),
                OutlinedButton(
                  onPressed: _busy ? null : _clearAgentConversation,
                  child: const Text('নতুন কথোপকথন'),
                ),
              ]),
              if (_agentDraft != null) ...[
                const Divider(color: Colors.white24, height: 22),
                const Text('Match Draft Preview',
                    style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                _operationLine('Title', (_agentDraft!['title'] ?? '—').toString()),
                _operationLine('Sport', (_agentDraft!['sport'] ?? '—').toString()),
                _operationLine('Status', (_agentDraft!['status'] ?? '—').toString()),
                _operationLine('Kickoff (UTC)', (_agentDraft!['scheduled_at'] ?? '—').toString()),
                if (_agentReady)
                  _button('নিশ্চিত করে ম্যাচ যোগ', Icons.add_circle, _submitAgentMatchDraft)
                else
                  const Text('আরও তথ্য প্রয়োজন। AI-এর পরের প্রশ্নের উত্তর দিন।',
                      style: TextStyle(color: Colors.orangeAccent, fontSize: 11)),
              ],
              if (_agentStatusOperation != null) ...[
                const Divider(color: Colors.white24, height: 22),
                const Text('Match Lifecycle Operation Preview',
                    style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                _operationLine('Exact Match ID', (_agentStatusOperation!['match_id'] ?? '—').toString()),
                _operationLine('Target status', (_agentStatusOperation!['target_status'] ?? '—').toString().toUpperCase()),
                if (_agentStatusReady)
                  _button('Confirm Match Status Change', Icons.sync_alt, _confirmAgentMatchStatus)
                else
                  const Text('সঠিক Match ID বা প্রয়োজনীয় তথ্য দিন।',
                      style: TextStyle(color: Colors.orangeAccent, fontSize: 11)),
              ],
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'AI Stream Failure Analysis (Exact Match Only)',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              TextField(
                controller: _matchId,
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Exact Match ID'),
              ),
              const SizedBox(height: 8),
              _button('Analyze Backup Sources', Icons.travel_explore, _analyzeStreams),
              if (_streamAnalysis.isNotEmpty) ...[
                const SizedBox(height: 12),
                SelectableText(_streamAnalysis,
                    style: const TextStyle(color: Colors.white, height: 1.45)),
                const SizedBox(height: 12),
                const Text('Eligible same-match sources (Owner approval required to change priority):',
                    style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold, fontSize: 12)),
                ..._streamCandidates.map((candidate) {
                  final eligible = candidate['viewer_eligible'] == true &&
                      candidate['approved'] == true && candidate['enabled'] == true &&
                      candidate['health'] == 'healthy';
                  return Container(
                    margin: const EdgeInsets.only(top: 8),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFF10151e),
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: Colors.white12),
                    ),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text((candidate['label'] ?? candidate['source_id'] ?? 'Source').toString(),
                          style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                      Text('ID: ${candidate['source_id']} • Health: ${candidate['health']} • Priority: ${candidate['priority']}',
                          style: const TextStyle(color: Colors.white60, fontSize: 10)),
                      if (eligible)
                        Align(alignment: Alignment.centerRight,
                          child: TextButton.icon(
                            onPressed: _busy ? null : () => _proposeStreamPriority(candidate),
                            icon: const Icon(Icons.approval, color: Colors.amber),
                            label: const Text('Propose priority 1', style: TextStyle(color: Colors.amber)),
                          ))
                      else
                        const Text('Not eligible for priority change',
                            style: TextStyle(color: Colors.white38, fontSize: 10)),
                    ]),
                  );
                }),
                if (_streamProposal != null) ...[
                  const SizedBox(height: 10),
                  Text('Pending source priority proposal: ${_streamProposal!['source_id']} → ${_streamProposal!['target_priority']}',
                      style: const TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold)),
                  SelectableText('Confirmation: ${_streamProposal!['confirmation']}',
                      style: const TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                  TextField(controller: _confirmation, obscureText: true,
                      style: const TextStyle(color: Colors.white),
                      decoration: _decoration('Enter code to approve source priority change')),
                  const SizedBox(height: 8),
                  Row(children: [
                    Expanded(child: _button('Approve Priority', Icons.verified, _approveStreamPriority)),
                    const SizedBox(width: 8),
                    Expanded(child: OutlinedButton(
                      onPressed: _busy ? null : () => _cancel((_streamProposal!['action_id']).toString()),
                      child: const Text('বাতিল'),
                    )),
                  ]),
                ],
              ],
              const SizedBox(height: 6),
              const Text('AI কেবল এই Match ID-এর অনুমোদিত ও সক্রিয় source-এর স্বাস্থ্য এবং গত ১২ ঘণ্টার recovery evidence বিশ্লেষণ করে। এটি URL দেখায় না, অন্য ম্যাচের source নেয় না এবং priority/approval পরিবর্তন করে না।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'Create Owner Approval Proposal',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              DropdownButtonFormField<String>(
                value: _action,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Allowed action'),
                items: const [
                  DropdownMenuItem(value: 'bot_start', child: Text('Start Automation Bot')),
                  DropdownMenuItem(value: 'bot_stop', child: Text('Stop Automation Bot')),
                  DropdownMenuItem(value: 'maintenance_on', child: Text('Enable Maintenance Mode')),
                  DropdownMenuItem(value: 'maintenance_off', child: Text('Disable Maintenance Mode')),
                ],
                onChanged: _busy ? null : (v) { if (v != null) setState(() => _action = v); },
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _reason,
                maxLength: 500,
                minLines: 2,
                maxLines: 3,
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('কেন এই কাজটি করতে চান?'),
              ),
              _button('Create Proposal (No action yet)', Icons.pending_actions, _propose),
              if (_proposal != null) ...[
                const Divider(color: Colors.white24, height: 24),
                Text('Pending: ${_proposal!['action']}', style: const TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold)),
                Text('Request ID: ${_proposal!['action_id']}', style: const TextStyle(color: Colors.white54, fontSize: 10)),
                SelectableText('Confirmation: ${_proposal!['confirmation']}',
                    style: const TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
                Text('মেয়াদ: ${_proposal!['expires_in_seconds']} সেকেন্ড। কোডটি গোপন রাখুন।',
                    style: const TextStyle(color: Colors.white54, fontSize: 11)),
                TextField(controller: _confirmation, obscureText: true,
                    style: const TextStyle(color: Colors.white),
                    decoration: _decoration('Enter confirmation code to approve')),
                const SizedBox(height: 8),
                Row(children: [
                  Expanded(child: _button('অনুমোদন ও চালু', Icons.verified, () => _approve((_proposal!['action_id']).toString()))),
                  const SizedBox(width: 8),
                  Expanded(child: OutlinedButton(
                    onPressed: _busy ? null : () => _cancel((_proposal!['action_id']).toString()),
                    child: const Text('বাতিল'),
                  )),
                ]),
              ],
            ]),
          ),
          const SizedBox(height: 14),
          _panel(
            'Approval History (12 hours)',
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              if (_requests.isEmpty)
                const Text('কোনো approval request লোড হয়নি।', style: TextStyle(color: Colors.white54))
              else
                ..._requests.map((item) {
                  final status = (item['status'] ?? 'unknown').toString();
                  return Container(
                    margin: const EdgeInsets.only(bottom: 8),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFF10151e),
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: _statusColor(status).withOpacity(0.35)),
                    ),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Row(children: [
                        Expanded(child: Text((item['action'] ?? '').toString(),
                            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold))),
                        Text(status.toUpperCase(), style: TextStyle(color: _statusColor(status), fontSize: 10)),
                      ]),
                      Text((item['reason'] ?? '').toString(),
                          style: const TextStyle(color: Colors.white70, fontSize: 12)),
                      Text('ID: ${item['action_id']}', style: const TextStyle(color: Colors.white38, fontSize: 9)),
                      if (status == 'pending')
                        Align(alignment: Alignment.centerRight,
                          child: TextButton(
                            onPressed: _busy ? null : () => _cancel(item['action_id'].toString()),
                            child: const Text('বাতিল request'),
                          )),
                    ]),
                  );
                }),
            ]),
          ),
          if (_error != null) Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(_error!, style: const TextStyle(color: Colors.redAccent)),
          ),
          if (_busy) const Padding(
            padding: EdgeInsets.all(12),
            child: Center(child: CircularProgressIndicator(color: Colors.amber)),
          ),
        ],
      ) : _buildSimpleChat(),
    );
  }

  Widget _buildSimpleChat() {
    return Column(
      children: [
        Expanded(
          child: ListView(
            padding: const EdgeInsets.fromLTRB(16, 20, 16, 16),
            children: [
              if (_agentMessages.isEmpty) ...[
                const SizedBox(height: 42),
                const Center(
                  child: CircleAvatar(
                    radius: 34,
                    backgroundColor: Color(0xFF243246),
                    child: Icon(Icons.auto_awesome, color: Color(0xFFFF8A24), size: 32),
                  ),
                ),
                const SizedBox(height: 18),
                const Center(
                  child: Text('আমি Cricket Guru AI সহকারী',
                    style: TextStyle(color: Colors.white, fontSize: 23,
                      fontWeight: FontWeight.w600)),
                ),
                const SizedBox(height: 8),
                const Center(
                  child: Text('ম্যাচ, লাইভ স্কোর, স্পোর্টস রিসার্চ ও Cricket Guru পরিচালনা নিয়ে স্বাভাবিকভাবে কথা বলুন।',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.white60, height: 1.5, fontSize: 13)),
                ),
                const SizedBox(height: 24),
                _suggestionTile('বাংলাদেশের পরবর্তী ম্যাচ কবে?', Icons.event),
                _suggestionTile('এখন কোন কোন ম্যাচ Live চলছে?', Icons.sports_cricket),
                _suggestionTile('Cricket Guru-এর বর্তমান অবস্থা পরীক্ষা করো', Icons.monitor_heart),
                _suggestionTile('একটি নতুন ম্যাচ যোগ করতে সাহায্য করো', Icons.add_circle_outline),
              ],
              if (_agentSnapshotLabel != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Text(_agentSnapshotLabel!,
                    style: const TextStyle(color: Colors.lightBlueAccent, fontSize: 11)),
                ),
              ..._agentMessages.map((message) {
                final isUser = message['role'] == 'user';
                return Padding(
                  padding: const EdgeInsets.only(bottom: 14),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisAlignment: isUser ? MainAxisAlignment.end : MainAxisAlignment.start,
                    children: [
                      if (!isUser) ...[
                        const CircleAvatar(radius: 15, backgroundColor: Color(0xFF243246),
                          child: Icon(Icons.auto_awesome, size: 16, color: Color(0xFFFF8A24))),
                        const SizedBox(width: 8),
                      ],
                      Flexible(
                        child: Container(
                          constraints: const BoxConstraints(maxWidth: 310),
                          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
                          decoration: BoxDecoration(
                            color: isUser ? const Color(0xFF244A70) : const Color(0xFF202733),
                            borderRadius: BorderRadius.circular(18),
                          ),
                          child: SelectableText(message['content'] ?? '',
                            style: const TextStyle(color: Colors.white, height: 1.5, fontSize: 14)),
                        ),
                      ),
                      if (isUser) const SizedBox(width: 4),
                    ],
                  ),
                );
              }),
              if (_agentDraft != null)
                Container(
                  margin: const EdgeInsets.only(top: 4, bottom: 12),
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(
                    color: const Color(0xFF202733),
                    borderRadius: BorderRadius.circular(16),
                    border: Border.all(color: Colors.white12),
                  ),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Text('ম্যাচের তথ্য', style: TextStyle(color: Colors.white,
                      fontWeight: FontWeight.w600)),
                    const SizedBox(height: 8),
                    _operationLine('Match', (_agentDraft!['title'] ?? '—').toString()),
                    _operationLine('Sport', (_agentDraft!['sport'] ?? '—').toString()),
                    _operationLine('Status', (_agentDraft!['status'] ?? '—').toString()),
                    _operationLine('Start time', (_agentDraft!['scheduled_at'] ?? '—').toString()),
                    if (_agentReady) ...[
                      const SizedBox(height: 8),
                      _button('নিশ্চিত করে ম্যাচ যোগ', Icons.add_circle, _submitAgentMatchDraft),
                    ],
                  ]),
                ),
              if (_agentStatusOperation != null)
                Container(
                  margin: const EdgeInsets.only(bottom: 12),
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(
                    color: const Color(0xFF202733),
                    borderRadius: BorderRadius.circular(16),
                    border: Border.all(color: Colors.white12),
                  ),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Text('ম্যাচের অবস্থা পরিবর্তন', style: TextStyle(color: Colors.white,
                      fontWeight: FontWeight.w600)),
                    _operationLine('Match ID', (_agentStatusOperation!['match_id'] ?? '—').toString()),
                    _operationLine('New status', (_agentStatusOperation!['target_status'] ?? '—').toString()),
                    if (_agentStatusReady) ...[
                      const SizedBox(height: 8),
                      _button('Confirm status change', Icons.sync_alt, _confirmAgentMatchStatus),
                    ],
                  ]),
                ),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 12),
                  child: Row(children: [
                    CircleAvatar(radius: 15, backgroundColor: Color(0xFF243246),
                      child: Icon(Icons.auto_awesome, size: 16, color: Color(0xFFFF8A24))),
                    SizedBox(width: 10),
                    SizedBox(width: 16, height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFFFF8A24))),
                    SizedBox(width: 10),
                    Text('উত্তর তৈরি হচ্ছে…', style: TextStyle(color: Colors.white60, fontSize: 12)),
                  ]),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(_error!, style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                ),
            ],
          ),
        ),
        if (_token.text.trim().isEmpty)
          Material(
            color: const Color(0xFF352B1C),
            child: InkWell(
              onTap: () => setState(() => _showTools = true),
              child: const Padding(
                padding: EdgeInsets.all(10),
                child: Row(children: [
                  Icon(Icons.lock_outline, color: Colors.orangeAccent, size: 18),
                  SizedBox(width: 8),
                  Expanded(child: Text('Admin সেশন সংযোগ করতে Tools খুলুন',
                    style: TextStyle(color: Colors.white70, fontSize: 12))),
                  Icon(Icons.chevron_right, color: Colors.white70),
                ]),
              ),
            ),
          ),
        SafeArea(
          top: false,
          child: Container(
            padding: const EdgeInsets.fromLTRB(12, 9, 8, 9),
            decoration: const BoxDecoration(
              color: Color(0xFF171D27),
              border: Border(top: BorderSide(color: Colors.white10)),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: TextField(
                    controller: _agentInput,
                    minLines: 1,
                    maxLines: 5,
                    enabled: !_busy,
                    textInputAction: TextInputAction.newline,
                    style: const TextStyle(color: Colors.white, fontSize: 14),
                    decoration: InputDecoration(
                      hintText: 'মেসেজ লিখুন…',
                      hintStyle: const TextStyle(color: Colors.white38),
                      filled: true,
                      fillColor: const Color(0xFF252D39),
                      contentPadding: const EdgeInsets.symmetric(horizontal: 17, vertical: 12),
                      border: OutlineInputBorder(borderRadius: BorderRadius.circular(24),
                        borderSide: BorderSide.none),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Material(
                  color: const Color(0xFFFF8A24),
                  shape: const CircleBorder(),
                  child: IconButton(
                    tooltip: 'বার্তা পাঠান',
                    onPressed: _busy ? null : _agentTurn,
                    icon: const Icon(Icons.arrow_upward, color: Colors.black),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _suggestionTile(String label, IconData icon) => Padding(
    padding: const EdgeInsets.only(bottom: 9),
    child: OutlinedButton.icon(
      onPressed: _busy ? null : () {
        _agentInput.text = label;
        _agentTurn();
      },
      icon: Icon(icon, size: 17, color: Colors.white70),
      label: Text(label, style: const TextStyle(color: Colors.white70, fontSize: 12)),
      style: OutlinedButton.styleFrom(
        alignment: Alignment.centerLeft,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 13),
        side: const BorderSide(color: Colors.white12),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      ),
    ),
  );

  Widget _operationLine(String label, String value) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 4),
    child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Expanded(child: Text(label, style: const TextStyle(color: Colors.white70, fontSize: 12))),
      const SizedBox(width: 8),
      Flexible(child: Text(value, textAlign: TextAlign.end,
          style: const TextStyle(color: Colors.amber, fontSize: 12, fontWeight: FontWeight.w600))),
    ]),
  );

  InputDecoration _decoration(String label) => InputDecoration(
    labelText: label,
    labelStyle: const TextStyle(color: Colors.white54),
    filled: true,
    fillColor: const Color(0xFF10151e),
    border: OutlineInputBorder(borderRadius: BorderRadius.circular(9)),
  );

  Widget _panel(String title, Widget child) => Container(
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: const Color(0xFF1c222d),
      borderRadius: BorderRadius.circular(12),
      border: Border.all(color: Colors.white12),
    ),
    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(title, style: const TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
      const SizedBox(height: 12),
      child,
    ]),
  );

  Widget _button(String label, IconData icon, VoidCallback action) =>
      SizedBox(width: double.infinity, child: ElevatedButton.icon(
        onPressed: _busy ? null : action,
        icon: Icon(icon, color: Colors.black),
        label: Text(label, style: const TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
        style: ElevatedButton.styleFrom(backgroundColor: Colors.amber,
            padding: const EdgeInsets.symmetric(vertical: 12)),
      ));
}
