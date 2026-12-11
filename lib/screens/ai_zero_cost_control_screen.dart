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
    'CRICKET_GURU_API_BASE_URL',
    defaultValue: '',
  );
  Map<String, dynamic>? _aiStatus;
  Map<String, dynamic>? _developerStatus;
  Map<String, dynamic>? _oauthReadiness;
  List<dynamic> _proposals = const [];
  List<dynamic> _findings = const [];
  List<dynamic> _matchRequests = const [];
  bool _busy = false;
  String? _error;

  Uri _uri(String path) {
    if (_baseUrl.isEmpty) {
      throw Exception('CRICKET_GURU_API_BASE_URL is not configured in this app build.');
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
        _request('/v1/ai/developer-access/match-requests'),
        _request('/v1/ai/developer-access/oauth-readiness').catchError((Object _) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      setState(() {
        _aiStatus = results[0];
        _developerStatus = results[1];
        _proposals = results[2]['proposals'] is List ? results[2]['proposals'] as List : const [];
        _findings = results[3]['findings'] is List ? results[3]['findings'] as List : const [];
        _matchRequests = results[4]['requests'] is List ? results[4]['requests'] as List : const [];
        _oauthReadiness = results[5];
      });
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
        title: const Text('AI Developer-এর প্রবেশ বন্ধ করবেন?'),
        content: const Text('The active temporary AI Developer session will be revoked immediately.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true), child: const Text('প্রবেশ বন্ধ করুন')),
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
      _request('/v1/ai/developer-access/match-requests'),
      _request('/v1/ai/developer-access/oauth-readiness').catchError((Object _) => <String, dynamic>{}),
    ]);
    if (!mounted) return;
    setState(() {
      _aiStatus = results[0];
      _developerStatus = results[1];
      _proposals = results[2]['proposals'] is List ? results[2]['proposals'] as List : const [];
      _findings = results[3]['findings'] is List ? results[3]['findings'] as List : const [];
      _matchRequests = results[4]['requests'] is List ? results[4]['requests'] as List : const [];
      _oauthReadiness = results[5];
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
    final freeProviderEnabled = _aiStatus?['provider'] == 'gemini';
    final providerName = (_aiStatus?['provider'] ?? 'manual').toString();
    final providerNotice = (_aiStatus?['provider_data_notice'] ?? '').toString();
    final accessEnabled = _developerStatus?['enabled'] == true;
    final paidStatus = _aiStatus == null ? 'UNKNOWN' : (paidEnabled ? 'ENABLED' : 'OFF');
    final accessStatus = _developerStatus == null ? 'UNKNOWN' : (accessEnabled ? 'ACTIVE' : 'OFF');
    final session = _developerStatus?['session'];
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        title: const Text('Cricket Guru AI ও খরচ নিয়ন্ত্রণ'),
        backgroundColor: const Color(0xFF1c222d),
        actions: [IconButton(onPressed: _busy ? null : _refresh, icon: const Icon(Icons.refresh))],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          _panel(
            'AI Provider & Billing Mode',
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _statusLine('Operating mode', (_aiStatus?['billing_mode'] ?? 'Not connected').toString(),
                  paidEnabled ? Colors.orangeAccent : Colors.greenAccent),
              _statusLine('Selected provider', providerName,
                  freeProviderEnabled ? Colors.greenAccent : (paidEnabled ? Colors.orangeAccent : Colors.white70)),
              _statusLine('Free-tier API', freeProviderEnabled ? 'ENABLED' : 'OFF',
                  freeProviderEnabled ? Colors.greenAccent : Colors.white54),
              _statusLine('Paid API calls', paidStatus,
                  _aiStatus == null || paidEnabled ? Colors.orangeAccent : Colors.greenAccent),
              _statusLine('Model', (_aiStatus?['model'] ?? '—').toString(), Colors.white70),
              if (providerNotice.isNotEmpty) ...[
                const SizedBox(height: 8),
                Text(providerNotice,
                    style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
              ],
              const SizedBox(height: 8),
              const Text(
                'Free-tier API চালু করতে Owner-এর আলাদা অনুমতি ও server-side secret key লাগে। Free quota সীমিত; provider-এর data policy প্রযোজ্য। Paid API আলাদাভাবে বন্ধ রাখা যায়।',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
            ]),
          ),
          const SizedBox(height: 12),
          _panel(
            'Temporary AI Developer Access',
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _statusLine('Full Access Session', accessStatus,
                  _developerStatus == null || accessEnabled ? Colors.orangeAccent : Colors.greenAccent),
              if (session is Map) ...[
                _statusLine('Access mode', _developerStatus?['full_access'] == true ? 'FULL PROJECT ACCESS' : 'Legacy limited session', Colors.white70),
                _statusLine('Enabled project tools', ((session['scopes'] as List?) ?? const []).join(', '), Colors.white70),
                _statusLine('Expires', _date(session['expires_at']), Colors.white70),
              ],
              const SizedBox(height: 8),
              const Text(
                'একটি Owner grant-এই সংযুক্ত Cricket Guru project-এর সব বাস্তবায়িত developer tools চালু হবে—প্রতিটি permission আলাদা করে বাছাই করতে হবে না। Session সর্বোচ্চ ৬০ মিনিট; Owner যেকোনো সময় revoke করতে পারবেন। Runtime/connector ও deployed HTTPS backend এখনো যুক্ত না থাকায় এখানে নতুন grant চালু করা হয়নি।',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
              if (accessEnabled) ...[
                const SizedBox(height: 10),
                SizedBox(width: double.infinity, child: OutlinedButton.icon(
                  onPressed: _busy ? null : _revoke,
                  icon: const Icon(Icons.lock, color: Colors.redAccent),
                  label: const Text('প্রবেশ বন্ধ করুন AI Developer Access', style: TextStyle(color: Colors.redAccent)),
                )),
              ],
            ]),
          ),
          const SizedBox(height: 12),
          _panel(
            'OAuth / MCP Connection Readiness',
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _statusLine(
                'OAuth status',
                _oauthReadiness?['oauth_ready'] == true ? 'READY' : 'NOT READY',
                _oauthReadiness?['oauth_ready'] == true ? Colors.greenAccent : Colors.orangeAccent,
              ),
              _statusLine(
                'OAuth implementation',
                _oauthReadiness?['oauth_implemented'] == true ? 'IMPLEMENTED' : 'NOT IMPLEMENTED',
                Colors.orangeAccent,
              ),
              _statusLine(
                'HTTPS base URL',
                _oauthReadiness?['public_base_url'] is Map &&
                        (_oauthReadiness!['public_base_url'] as Map)['valid_https'] == true
                    ? 'CONFIGURED'
                    : 'NOT CONFIGURED / INVALID',
                Colors.orangeAccent,
              ),
              const SizedBox(height: 6),
              const Text(
                'এই অংশটি শুধু সংযোগের প্রস্তুতি দেখায়। OAuth প্রস্তুত না হওয়া পর্যন্ত কোনো Connect URL বা সক্রিয় সংযোগ দেখানো হবে না।',
                style: TextStyle(color: Colors.white70, fontSize: 12),
              ),
              if (_oauthReadiness?['blockers'] is List) ...[
                const SizedBox(height: 8),
                const Text('বাকি শর্তসমূহ', style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold, fontSize: 11)),
                ...((_oauthReadiness!['blockers'] as List).take(8).map((item) => Padding(
                  padding: const EdgeInsets.only(top: 5),
                  child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Icon(Icons.info_outline, size: 14, color: Colors.orangeAccent),
                    const SizedBox(width: 6),
                    Expanded(child: Text(item.toString(), style: const TextStyle(color: Colors.white70, fontSize: 11))),
                  ]),
                ))),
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
            'AI Match Requests • Owner Approval Required',
            _buildMatchRequestList(),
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
              child: Text('সার্ভারের অবস্থা পাওয়া যায়নি। Admin লগইন ও সার্ভার সংযোগ পরীক্ষা করুন।',
                  style: TextStyle(color: Colors.white54)),
            ),
        ],
      ),
    );
  }



  Future<void> _reviewMatchRequest(Map item, bool approve) async {
    if (_busy) return;
    final title = (item['title'] ?? '').toString();
    final sport = (item['sport'] ?? '').toString();
    final status = (item['match_status'] ?? '').toString();
    final scheduled = (item['scheduled_at'] ?? 'Not set').toString();
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(approve ? 'এই ম্যাচ তৈরি করবেন?' : 'ম্যাচের অনুরোধ বাতিল করবেন?'),
        content: Text(approve
            ? 'This will create a NEW match in Cricket Guru and make it available to the Viewer.\n\n$title\nSport: $sport\nStatus: $status\nKickoff (UTC): $scheduled\n\nA new server-generated ID will be used. Existing matches will not be overwritten.'
            : 'Reject this AI match request? No match will be created.\n\n$title'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('বাতিল')),
          ElevatedButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(approve ? 'নিশ্চিত করে ম্যাচ তৈরি' : 'Reject'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() { _busy = true; _error = null; });
    try {
      final id = Uri.encodeComponent((item['request_id'] ?? '').toString());
      if (id.isEmpty) throw Exception('Match request ID is missing.');
      final result = await _request('/v1/ai/developer-access/match-requests/$id/review',
          method: 'POST',
          body: {
            'decision': approve ? 'approve' : 'reject',
            'reason': approve ? 'Owner confirmed match details in Admin App' : 'Owner rejected in Admin App',
          });
      await _refreshAfterAction();
      if (mounted) {
        _message(approve
            ? 'Match created successfully. ID: ${result['match_id']}'
            : 'AI match request rejected.');
      }
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _reviewProposal(Map item, bool approve) async {
    if (_busy) return;
    final decision = approve ? 'approve_for_implementation' : 'reject';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(approve ? 'বাস্তবায়নের জন্য অনুমোদন করবেন?' : 'প্রস্তাব বাতিল করবেন?'),
        content: Text(approve
            ? 'This records Owner approval for planning/implementation. It does NOT execute code or change the app.'
            : 'This will mark the proposal as rejected.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('বাতিল')),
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
        : decision == 'dismissed' ? 'বাদ দিন finding' : 'দেখেছি finding';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('$label?'),
        content: const Text('This records the Owner review only. It does not modify repository files or execute any code.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('বাতিল')),
          ElevatedButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('নিশ্চিত করুন')),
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
            'reason': 'Owner $decision from Cricket Guru Admin Panel',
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
                child: const Text('দেখেছি'),
              ),
              OutlinedButton(
                onPressed: _busy ? null : () => _reviewFinding(item, 'resolved'),
                child: const Text('সমাধান হয়েছে'),
              ),
              OutlinedButton(
                onPressed: _busy ? null : () => _reviewFinding(item, 'dismissed'),
                child: const Text('বাদ দিন'),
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

  Widget _buildMatchRequestList() {
    if (_matchRequests.isEmpty) {
      return const Text('কোনো pending AI match request নেই।',
          style: TextStyle(color: Colors.white54, fontSize: 12));
    }
    return Column(children: _matchRequests.take(50).map((item) {
      if (item is! Map) return const SizedBox.shrink();
      final status = (item['request_status'] ?? 'unknown').toString();
      final pending = status == 'pending_owner_review';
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
          Text((item['title'] ?? 'Untitled match').toString(),
              style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600, fontSize: 13)),
          const SizedBox(height: 5),
          Text('Sport: ${item['sport']} • Status: ${item['match_status']}',
              style: const TextStyle(color: Colors.white70, fontSize: 11)),
          Text('Kickoff (UTC): ${item['scheduled_at'] ?? '—'}',
              style: const TextStyle(color: Colors.white70, fontSize: 11)),
          Text('Request: ${item['request_id']}',
              style: const TextStyle(color: Colors.white38, fontSize: 9)),
          Text('State: ${status.toUpperCase()} • Expires: ${_date(item['expires_at'])}',
              style: TextStyle(color: pending ? Colors.orangeAccent : Colors.white54, fontSize: 10)),
          if (pending) ...[
            const SizedBox(height: 8),
            const Text('শুধু Approve করলে নতুন Match ID দিয়ে ম্যাচ তৈরি হবে।',
                style: TextStyle(color: Colors.orangeAccent, fontSize: 10)),
            Wrap(spacing: 8, children: [
              ElevatedButton.icon(
                onPressed: _busy ? null : () => _reviewMatchRequest(item, true),
                icon: const Icon(Icons.check, size: 14),
                label: const Text('Review & Create'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _reviewMatchRequest(item, false),
                icon: const Icon(Icons.close, size: 14),
                label: const Text('Reject'),
              ),
            ]),
          ],
        ]),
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
