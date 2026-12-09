import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';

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
  String _streamAnalysis = '';
  List<Map<String, dynamic>> _streamCandidates = [];
  Map<String, dynamic>? _streamProposal;
  String? _error;
  bool _busy = false;
  List<Map<String, dynamic>> _requests = [];
  Map<String, dynamic>? _operations;
  Map<String, dynamic>? _proposal;

  @override
  void initState() {
    super.initState();
    _token.text = widget.adminToken;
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
    for (var attempt = 0; attempt < 3; attempt++) {
      try {
        return await _request('/v1/ai/agent/turn', method: 'POST', body: {
          'messages': history,
        });
      } catch (error) {
        lastError = error;
        if (!_isTransientAiError(error) || attempt == 2) rethrow;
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
    final result = await _requestAgentTurn(boundedHistory);
    if (!mounted) return;
    final reply = (result['reply'] ?? '').toString();
    final rawDraft = result['match_draft'];
    setState(() {
      _agentMessages = [
        ...boundedHistory,
        {'role': 'assistant', 'content': reply},
      ].take(16).toList();
      _agentDraft = rawDraft is Map
          ? Map<String, dynamic>.from(rawDraft)
          : null;
      _agentReady = result['ready_for_owner_review'] == true;
      _agentInput.clear();
    });
  });

  Future<void> _submitAgentMatchDraft() => _run(() async {
    final draft = _agentDraft;
    if (draft == null || !_agentReady) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Submit match for Owner Review?'),
        content: Text(
          'ম্যাচের তথ্য আবার যাচাই করুন। এটি শুধু Owner Review Queue-তে যাবে; এখনই Viewer-এ ম্যাচ তৈরি হবে না.\n\n'
          '${draft['title']}\nSport: ${draft['sport']}\nStatus: ${draft['status']}\n'
          'Kickoff (UTC): ${draft['scheduled_at'] ?? '—'}',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Edit / Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('Submit for Review')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final result = await _request('/v1/ai/developer-access/match-requests',
        method: 'POST', body: draft);
    if (!mounted) return;
    setState(() {
      _agentDraft = null;
      _agentReady = false;
      _agentMessages = [
        ..._agentMessages,
        {'role': 'assistant', 'content':
          'অনুরোধটি Owner Review Queue-তে পাঠানো হয়েছে। এখন AI Zero-Cost Control স্ক্রিনে গিয়ে তথ্য যাচাই করে Approve করতে হবে। এখনো কোনো ম্যাচ তৈরি হয়নি.'},
      ].take(16).toList();
    });
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Match request queued: ${result['request_id']}')));
  });

  void _clearAgentConversation() {
    setState(() {
      _agentMessages = [];
      _agentDraft = null;
      _agentReady = false;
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
        body: {'reason': 'Cancelled by Owner from Admin Panel'});
    await _loadRequests();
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
        title: const Text('AI Assistant & Approvals',
            style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
        actions: [
          IconButton(onPressed: _busy ? null : _loadRequests,
              icon: const Icon(Icons.refresh, color: Colors.white)),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          _panel(
            'Owner Server Connection',
            Column(children: [
              TextField(
                controller: _token,
                obscureText: true,
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Owner Bearer Token'),
              ),
              const SizedBox(height: 8),
              const Text('টোকেন শুধু এই স্ক্রিনের মেমোরিতে থাকে; অ্যাপে বা সার্ভারে সংরক্ষণ করা হয় না।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
              const SizedBox(height: 8),
              _button('Load Approval Requests', Icons.sync, _loadRequests),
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
                  child: Text('Owner token দিয়ে Load Approval Requests চাপলে operational summary আসবে।',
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
                'বলুন কী করতে চান। ম্যাচ যোগ করতে চাইলে AI একবারে একটি করে তথ্য জানতে চাইবে। তথ্য সম্পূর্ণ হলে আগে Preview দেখাবে; আপনার অনুমতি ছাড়া Queue-তেও পাঠাবে না.',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
              const SizedBox(height: 10),
              if (_agentMessages.isEmpty)
                const Text('উদাহরণ: “একটা ম্যাচ যোগ করতে হবে, আমাকে সাহায্য করো।”',
                    style: TextStyle(color: Colors.white54, fontSize: 12)),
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
                    child: Text(message['content'] ?? '',
                        style: const TextStyle(color: Colors.white, height: 1.35, fontSize: 12)),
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
                  child: const Text('New Chat'),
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
                  _button('Submit for Owner Review', Icons.pending_actions, _submitAgentMatchDraft)
                else
                  const Text('আরও তথ্য প্রয়োজন। AI-এর পরের প্রশ্নের উত্তর দিন।',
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
                      child: const Text('Cancel'),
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
                  Expanded(child: _button('Approve & Execute', Icons.verified, () => _approve((_proposal!['action_id']).toString()))),
                  const SizedBox(width: 8),
                  Expanded(child: OutlinedButton(
                    onPressed: _busy ? null : () => _cancel((_proposal!['action_id']).toString()),
                    child: const Text('Cancel'),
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
                            child: const Text('Cancel request'),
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
      ),
    );
  }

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
