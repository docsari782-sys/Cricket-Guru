import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';

/// Owner view for the no-cost AI configuration and temporary developer access.
class AiZeroCostControlScreen extends StatefulWidget {
  final String ownerToken;
  const AiZeroCostControlScreen({super.key, required this.ownerToken});

  @override
  State<AiZeroCostControlScreen> createState() => _AiZeroCostControlScreenState();
}

class _AiZeroCostControlScreenState extends State<AiZeroCostControlScreen> {
  static const String _baseUrl = String.fromEnvironment(
    'CRICFY_API_BASE_URL',
    defaultValue: '',
  );
  Map<String, dynamic>? _aiStatus;
  Map<String, dynamic>? _developerStatus;
  List<dynamic> _proposals = const [];
  List<dynamic> _findings = const [];
  bool _busy = false;
  String? _error;

  Uri _uri(String path) {
    if (_baseUrl.isEmpty) {
      throw Exception('CRICFY_API_BASE_URL is not configured in this app build.');
    }
    final base = Uri.tryParse(_baseUrl);
    if (base == null || !base.hasAuthority ||
        (base.scheme != 'https' && base.scheme != 'http')) {
      throw Exception('Invalid server API URL.');
    }
    return base.replace(
      path: '${base.path.replaceFirst(RegExp(r'/+$'), '')}$path',
    );
  }

  Future<Map<String, dynamic>> _request(String path, {String method = 'GET', Map<String, dynamic>? body}) async {
    if (widget.ownerToken.trim().isEmpty) throw Exception('Owner/Admin token is required.');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 6);
    try {
      final uri = _uri(path);
      final request = method == 'POST'
          ? await client.postUrl(uri).timeout(const Duration(seconds: 8))
          : await client.getUrl(uri).timeout(const Duration(seconds: 8));
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer ${widget.ownerToken.trim()}');
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (body != null) {
        request.headers.contentType = ContentType.json;
        request.write(jsonEncode(body));
      }
      final response = await request.close().timeout(const Duration(seconds: 15));
      final raw = await response.transform(utf8.decoder).join();
      final decoded = raw.isEmpty ? <String, dynamic>{} : jsonDecode(raw);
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

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    if (_busy) return;
    setState(() { _busy = true; _error = null; });
    try {
      final results = await Future.wait([
        _request('/v1/ai/status'),
        _request('/v1/ai/developer-access/status'),
        _request('/v1/ai/developer-access/proposals'),
        _request('/v1/ai/developer-access/findings'),
      ]);
      if (!mounted) return;
      setState(() {
        _aiStatus = results[0];
        _developerStatus = results[1];
        _proposals = results[2]['proposals'] is List ? results[2]['proposals'] as List : const [];
        _findings = results[3]['findings'] is List ? results[3]['findings'] as List : const [];
      });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }


  Future<void> _editPermissions() async {
    if (_busy || _developerStatus?['session'] is! Map) return;
    final availableScopes = ((_developerStatus?['available_scopes'] as List?) ?? const [])
        .map((value) => value.toString()).toSet();
    final options = <String, String>{
      'diagnostics_read': 'Read sanitized diagnostics',
      'change_proposals': 'Submit change proposals',
      if (availableScopes.contains('repository_review'))
        'repository_review': 'Read-only public GitHub repository review',
    }..removeWhere((key, value) => !availableScopes.contains(key));
    final session = _developerStatus!['session'] as Map;
    final current = ((session['scopes'] as List?) ?? const [])
        .map((value) => value.toString())
        .where(availableScopes.contains)
        .toSet();
    final selected = await showDialog<Set<String>>(
      context: context,
      builder: (dialogContext) {
        final draft = Set<String>.from(current);
        return StatefulBuilder(builder: (context, setDialogState) {
          return AlertDialog(
            title: const Text('Manage AI Developer Permissions'),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              children: options.entries.map((entry) => CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                value: draft.contains(entry.key),
                title: Text(entry.value, style: const TextStyle(fontSize: 13)),
                onChanged: (checked) => setDialogState(() {
                  if (checked == true) {
                    draft.add(entry.key);
                  } else {
                    draft.remove(entry.key);
                  }
                }),
              )).toList(),
            ),
            actions: [
              TextButton(onPressed: () => Navigator.pop(dialogContext),
                  child: const Text('Cancel')),
              ElevatedButton(
                onPressed: draft.isEmpty ? null : () =>
                    Navigator.pop(dialogContext, Set<String>.from(draft)),
                child: const Text('Save permissions'),
              ),
            ],
          );
        });
      },
    );
    if (selected == null || !mounted) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Confirm permission change'),
        content: Text('The active AI session permissions will be replaced with: ${selected.join(', ')}. Removed permissions stop working immediately.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('Confirm')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() { _busy = true; _error = null; });
    try {
      await _request('/v1/ai/developer-access/permissions',
          method: 'POST', body: {'scopes': selected.toList()});
      await _refreshAfterAction();
      if (mounted) _message('AI Developer permissions updated.');
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _revoke() async {
    if (_busy) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Revoke AI Developer access?'),
        content: const Text('The active temporary AI Developer session will be revoked immediately.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true), child: const Text('Revoke')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() { _busy = true; _error = null; });
    try {
      await _request('/v1/ai/developer-access/revoke',
          method: 'POST', body: {'reason': 'Owner revoked from Admin Panel'});
      await _refreshAfterAction();
      if (mounted) _message('AI Developer access revoked.');
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _refreshAfterAction() async {
    final results = await Future.wait([
      _request('/v1/ai/status'),
      _request('/v1/ai/developer-access/status'),
      _request('/v1/ai/developer-access/proposals'),
      _request('/v1/ai/developer-access/findings'),
    ]);
    if (!mounted) return;
    setState(() {
      _aiStatus = results[0];
      _developerStatus = results[1];
      _proposals = results[2]['proposals'] is List ? results[2]['proposals'] as List : const [];
      _findings = results[3]['findings'] is List ? results[3]['findings'] as List : const [];
    });
  }

  void _message(String value) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(value)));
  }

  String _date(Object? value) {
    if (value == null) return '—';
    final seconds = value is num ? value.toDouble() : double.tryParse(value.toString());
    if (seconds == null) return value.toString();
    return DateTime.fromMillisecondsSinceEpoch((seconds * 1000).round()).toLocal().toString().split('.').first;
  }

  @override
  Widget build(BuildContext context) {
    final paidEnabled = _aiStatus?['paid_api_enabled'] == true;
    final accessEnabled = _developerStatus?['enabled'] == true;
    final paidStatus = _aiStatus == null ? 'UNKNOWN' : (paidEnabled ? 'ENABLED' : 'OFF');
    final accessStatus = _developerStatus == null ? 'UNKNOWN' : (accessEnabled ? 'ACTIVE' : 'OFF');
    final session = _developerStatus?['session'];
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        title: const Text('CRICFY AI • Zero-Cost Control'),
        backgroundColor: const Color(0xFF1c222d),
        actions: [IconButton(onPressed: _busy ? null : _refresh, icon: const Icon(Icons.refresh))],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          _panel(
            'Paid AI API',
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _statusLine('Operating mode', (_aiStatus?['billing_mode'] ?? 'Not connected').toString(),
                  paidEnabled ? Colors.orangeAccent : Colors.greenAccent),
              _statusLine('Paid API calls', paidStatus,
                  _aiStatus == null || paidEnabled ? Colors.orangeAccent : Colors.greenAccent),
              const SizedBox(height: 8),
              const Text(
                'Zero-Cost Mode-এ Paid API কল বন্ধ থাকে। শুধু API key থাকা মানেই বিল হবে না; server-এ Owner-এর আলাদা opt-in প্রয়োজন।',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
            ]),
          ),
          const SizedBox(height: 12),
          _panel(
            'Temporary AI Developer Access',
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _statusLine('Access', accessStatus,
                  _developerStatus == null || accessEnabled ? Colors.orangeAccent : Colors.greenAccent),
              if (session is Map) ...[
                _statusLine('Scopes', ((session['scopes'] as List?) ?? const []).join(', '), Colors.white70),
                _statusLine('Expires', _date(session['expires_at']), Colors.white70),
              ],
              const SizedBox(height: 8),
              const Text(
                'এই Zero-Cost ধাপে নতুন AI session চালু করা হচ্ছে না। কোনো Runtime/connector যুক্ত না থাকায় Access OFF রাখুন। বিদ্যমান session থাকলে এখান থেকে revoke করা যাবে।',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
              if (accessEnabled) ...[
                const SizedBox(height: 10),
                SizedBox(width: double.infinity, child: OutlinedButton.icon(
                  onPressed: _busy ? null : _editPermissions,
                  icon: const Icon(Icons.tune, color: Colors.amber),
                  label: const Text('Manage AI Developer Permissions',
                      style: TextStyle(color: Colors.amber)),
                )),
                const SizedBox(height: 8),
                SizedBox(width: double.infinity, child: OutlinedButton.icon(
                  onPressed: _busy ? null : _revoke,
                  icon: const Icon(Icons.lock, color: Colors.redAccent),
                  label: const Text('Revoke AI Developer Access', style: TextStyle(color: Colors.redAccent)),
                )),
              ],
            ]),
          ),
          const SizedBox(height: 12),
          _panel(
            'Recent Access Audit',
            _buildAuditList(),
          ),
          const SizedBox(height: 12),
          _panel(
            'Repository Review Findings • Owner Review',
            _buildFindingList(),
          ),
          const SizedBox(height: 12),
          _panel(
            'AI Change Proposals • Owner Review',
            _buildProposalList(),
          ),
          const SizedBox(height: 12),
          _panel(
            'Safety Rules',
            const Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _Bullet('No paid API calls by default'),
              _Bullet('No automatic recharge or paid service activation'),
              _Bullet('Temporary access remains Owner-controlled'),
              _Bullet('Changes remain proposals until Owner approval'),
              _Bullet('Emergency Lock blocks AI Developer access'),
            ]),
          ),
          if (_error != null) Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(_error!, style: const TextStyle(color: Colors.redAccent)),
          ),
          if (_busy) const Padding(
            padding: EdgeInsets.all(16),
            child: Center(child: CircularProgressIndicator(color: Colors.amber)),
          ),
          if (_aiStatus == null && _developerStatus == null && !_busy)
            const Padding(
              padding: EdgeInsets.only(top: 12),
              child: Text('Server status is unavailable. Check API URL, deployment, and Owner token.',
                  style: TextStyle(color: Colors.white54)),
            ),
        ],
      ),
    );
  }



  Future<void> _reviewProposal(Map item, bool approve) async {
    if (_busy) return;
    final decision = approve ? 'approve_for_implementation' : 'reject';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(approve ? 'Approve for implementation?' : 'Reject proposal?'),
        content: Text(approve
            ? 'This records Owner approval for planning/implementation. It does NOT execute code or change the app.'
            : 'This will mark the proposal as rejected.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: Text(approve ? 'Approve' : 'Reject')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() { _busy = true; _error = null; });
    try {
      final id = Uri.encodeComponent((item['proposal_id'] ?? '').toString());
      if (id.isEmpty) throw Exception('Proposal ID is missing.');
      await _request('/v1/ai/developer-access/proposals/$id/review',
          method: 'POST',
          body: {
            'decision': decision,
            'reason': approve
                ? 'Owner approved for implementation review from Admin Panel'
                : 'Owner rejected from Admin Panel',
          });
      await _refreshAfterAction();
      if (mounted) _message(approve
          ? 'Owner review recorded. No changes were executed.'
          : 'Proposal rejected.');
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _reviewFinding(Map item, String decision) async {
    if (_busy) return;
    final label = decision == 'resolved'
        ? 'Mark as resolved'
        : decision == 'dismissed' ? 'Dismiss finding' : 'Acknowledge finding';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('$label?'),
        content: const Text('This records the Owner review only. It does not modify repository files or execute any code.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('Confirm')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() { _busy = true; _error = null; });
    try {
      final id = Uri.encodeComponent((item['finding_id'] ?? '').toString());
      if (id.isEmpty) throw Exception('Finding ID is missing.');
      await _request('/v1/ai/developer-access/findings/$id/review',
          method: 'POST',
          body: {
            'decision': decision,
            'reason': 'Owner $decision from CRICFY TV Admin Panel',
          });
      await _refreshAfterAction();
      if (mounted) _message('Repository finding status updated: $decision');
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _buildFindingList() {
    if (_developerStatus == null) {
      return const Text('Repository findings unavailable until the server responds.',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    if (_findings.isEmpty) {
      return const Text('এখনো কোনো Repository Review Finding জমা হয়নি।',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    return Column(children: _findings.take(100).map((item) {
      if (item is! Map) return const SizedBox.shrink();
      final severity = (item['severity'] ?? 'info').toString();
      final status = (item['status'] ?? 'unknown').toString();
      final color = severity == 'critical' || severity == 'high'
          ? Colors.redAccent
          : severity == 'medium' ? Colors.orangeAccent : Colors.lightBlueAccent;
      final lineStart = item['line_start'];
      final lineEnd = item['line_end'];
      final lineText = lineStart == null ? '—' :
          lineEnd == null || lineEnd == lineStart ? '$lineStart' : '$lineStart-$lineEnd';
      return Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: const Color(0xFF10151e),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: color.withOpacity(0.35)),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(child: Text((item['title'] ?? 'Untitled finding').toString(),
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600, fontSize: 12))),
            Text(severity.toUpperCase(), style: TextStyle(
                color: color, fontSize: 10, fontWeight: FontWeight.bold)),
          ]),
          const SizedBox(height: 5),
          Text('${item['path'] ?? '—'}  •  Lines: $lineText',
              style: const TextStyle(color: Colors.lightBlueAccent, fontSize: 10)),
          Text('Category: ${item['category'] ?? 'other'}  •  Status: ${status.toUpperCase()}',
              style: const TextStyle(color: Colors.white54, fontSize: 10)),
          const SizedBox(height: 6),
          Text((item['description'] ?? '').toString(),
              style: const TextStyle(color: Colors.white70, fontSize: 11)),
          const SizedBox(height: 6),
          const Text('Recommendation', style: TextStyle(
              color: Colors.amber, fontWeight: FontWeight.bold, fontSize: 10)),
          Text((item['recommendation'] ?? '').toString(),
              style: const TextStyle(color: Colors.white70, fontSize: 11)),
          Text('Finding: ${item['finding_id'] ?? '—'}  •  ${_date(item['created_at'])}',
              style: const TextStyle(color: Colors.white38, fontSize: 9)),
          if (status == 'pending_owner_review') ...[
            const SizedBox(height: 8),
            Wrap(spacing: 6, children: [
              OutlinedButton(
                onPressed: _busy ? null : () => _reviewFinding(item, 'acknowledged'),
                child: const Text('Acknowledge'),
              ),
              OutlinedButton(
                onPressed: _busy ? null : () => _reviewFinding(item, 'resolved'),
                child: const Text('Resolved'),
              ),
              OutlinedButton(
                onPressed: _busy ? null : () => _reviewFinding(item, 'dismissed'),
                child: const Text('Dismiss'),
              ),
            ]),
          ],
        ]),
      );
    }).toList());
  }

  Widget _buildAuditList() {
    final items = (_developerStatus?['recent_audit'] as List?) ?? const [];
    if (_developerStatus == null) {
      return const Text('Audit data unavailable until the server responds.',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    if (items.isEmpty) {
      return const Text('No recent AI Developer access events.',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    return Column(children: items.take(20).map((item) {
      if (item is! Map) return const SizedBox.shrink();
      final event = (item['event'] ?? 'event').toString();
      final detail = (item['detail'] ?? '').toString();
      return ListTile(
        dense: true,
        contentPadding: EdgeInsets.zero,
        leading: Icon(
          event == 'revoked' || event == 'scope_denied'
              ? Icons.security : Icons.history,
          color: event == 'revoked' || event == 'scope_denied'
              ? Colors.orangeAccent : Colors.white54,
          size: 18,
        ),
        title: Text(event, style: const TextStyle(color: Colors.white, fontSize: 12)),
        subtitle: Text(detail.isEmpty ? '—' : detail,
            style: const TextStyle(color: Colors.white54, fontSize: 10)),
        trailing: Text(_date(item['created_at']),
            style: const TextStyle(color: Colors.white38, fontSize: 9)),
      );
    }).toList());
  }

  Widget _buildProposalList() {
    if (_developerStatus == null) {
      return const Text('Proposal queue unavailable until the server responds.',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    if (_proposals.isEmpty) {
      return const Text('কোনো AI change proposal নেই।',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    return Column(children: _proposals.take(50).map((item) {
      if (item is! Map) return const SizedBox.shrink();
      final status = (item['status'] ?? 'unknown').toString();
      final risk = (item['risk'] ?? 'unknown').toString();
      return Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: const Color(0xFF10151e),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: Colors.white12),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(child: Text((item['title'] ?? 'Untitled proposal').toString(),
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600, fontSize: 12))),
            Text(status.toUpperCase(), style: TextStyle(
                color: status == 'pending_owner_review' ? Colors.orangeAccent : Colors.greenAccent,
                fontSize: 9, fontWeight: FontWeight.bold)),
          ]),
          const SizedBox(height: 5),
          Text((item['description'] ?? '').toString(),
              style: const TextStyle(color: Colors.white70, fontSize: 11)),
          const SizedBox(height: 5),
          Text('Area: ${item['affected_area'] ?? '—'}  •  Risk: $risk',
              style: const TextStyle(color: Colors.white54, fontSize: 10)),
          Text('ID: ${item['proposal_id'] ?? '—'}  •  ${_date(item['created_at'])}',
              style: const TextStyle(color: Colors.white38, fontSize: 9)),
          if (status == 'pending_owner_review') ...[
            const Padding(
              padding: EdgeInsets.only(top: 5),
              child: Text('Owner review required • Not executed',
                  style: TextStyle(color: Colors.orangeAccent, fontSize: 10)),
            ),
            const SizedBox(height: 8),
            Wrap(spacing: 8, children: [
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _reviewProposal(item, true),
                icon: const Icon(Icons.check, size: 14),
                label: const Text('Approve for implementation'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _reviewProposal(item, false),
                icon: const Icon(Icons.close, size: 14),
                label: const Text('Reject'),
              ),
            ]),
          ],
        ]),
      );
    }).toList());
  }

  Widget _panel(String title, Widget child) => Container(
    margin: const EdgeInsets.only(bottom: 2),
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

  Widget _statusLine(String label, String value, Color color) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 4),
    child: Row(children: [
      Expanded(child: Text(label, style: const TextStyle(color: Colors.white70, fontSize: 12))),
      Flexible(child: Text(value, textAlign: TextAlign.end,
          style: TextStyle(color: color, fontWeight: FontWeight.bold, fontSize: 12))),
    ]),
  );
}

class _Bullet extends StatelessWidget {
  final String text;
  const _Bullet(this.text);
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 3),
    child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const Icon(Icons.check_circle_outline, color: Colors.greenAccent, size: 16),
      const SizedBox(width: 8),
      Expanded(child: Text(text, style: const TextStyle(color: Colors.white70, fontSize: 12))),
    ]),
  );
}
