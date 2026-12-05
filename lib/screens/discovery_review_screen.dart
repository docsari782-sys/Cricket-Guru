import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';

class DiscoveryReviewScreen extends StatefulWidget {
  final String adminToken;
  const DiscoveryReviewScreen({super.key, this.adminToken = ''});

  @override
  State<DiscoveryReviewScreen> createState() => _DiscoveryReviewScreenState();
}

class _DiscoveryReviewScreenState extends State<DiscoveryReviewScreen> {
  final _token = TextEditingController();
  final _note = TextEditingController();
  final _matchId = TextEditingController();
  Map<String, dynamic>? _readiness;
  String _status = 'pending';
  List<Map<String, dynamic>> _items = [];
  bool _busy = false;
  String? _error;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _token.text = widget.adminToken;
    if (_token.text.isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  @override
  void dispose() {
    _token.dispose();
    _note.dispose();
    _matchId.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() task) async {
    if (_busy) return;
    setState(() { _busy = true; _error = null; _notice = null; });
    try {
      await task();
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _load() => _run(() async {
    final token = _token.text.trim();
    if (token.isEmpty) throw Exception('Owner Bearer Token দিন।');
    final result = await StreamSourceService.fetchDiscoveredSources(
      adminToken: token, status: _status, limit: 200,
    );
    if (!mounted) return;
    setState(() { _items = result; _notice = 'Discovery queue refreshed.'; });
  });

  Future<void> _checkReadiness() => _run(() async {
    final matchId = _matchId.text.trim();
    if (matchId.isEmpty) throw Exception('Exact Match ID দিন।');
    final result = await StreamSourceService.fetchMatchSourceReadiness(
      adminToken: _token.text.trim(),
      matchId: matchId,
      target: 5,
    );
    if (!mounted) return;
    setState(() => _readiness = result);
  });

  Future<void> _review(Map<String, dynamic> item, String decision) => _run(() async {
    await StreamSourceService.reviewDiscoveredSource(
      adminToken: _token.text.trim(),
      discoveryId: item['discovery_id'].toString(),
      decision: decision,
      note: _note.text.trim(),
    );
    final result = await StreamSourceService.fetchDiscoveredSources(
      adminToken: _token.text.trim(), status: _status, limit: 200,
    );
    if (!mounted) return;
    setState(() {
      _items = result;
      _note.clear();
      _notice = decision == 'accept'
          ? 'Candidate accepted. এখন চাইলে pending stream registry-তে register করুন।'
          : 'Candidate rejected.';
    });
  });

  Future<void> _register(Map<String, dynamic> item) => _run(() async {
    final result = await StreamSourceService.registerAcceptedDiscoverySource(
      adminToken: _token.text.trim(),
      discoveryId: item['discovery_id'].toString(),
    );
    final refreshed = await StreamSourceService.fetchDiscoveredSources(
      adminToken: _token.text.trim(), status: _status, limit: 200,
    );
    if (!mounted) return;
    setState(() {
      _items = refreshed;
      _notice = 'Registered as ${result['source_id']} — Health: pending, playback approval: OFF.';
    });
  });

  InputDecoration _decoration(String label) => InputDecoration(
    labelText: label,
    labelStyle: const TextStyle(color: Colors.white60),
    filled: true,
    fillColor: const Color(0xFF10151e),
    border: OutlineInputBorder(borderRadius: BorderRadius.circular(9)),
  );

  Widget _action(String label, IconData icon, VoidCallback action, {bool danger = false}) =>
      OutlinedButton.icon(
        onPressed: _busy ? null : action,
        icon: Icon(icon, size: 17, color: danger ? Colors.redAccent : Colors.amber),
        label: Text(label, style: TextStyle(color: danger ? Colors.redAccent : Colors.amber, fontSize: 12)),
        style: OutlinedButton.styleFrom(side: BorderSide(color: danger ? Colors.redAccent : Colors.amber)),
      );

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Discovered Sports Sources',
            style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
        actions: [
          IconButton(onPressed: _busy ? null : _load,
              icon: const Icon(Icons.refresh, color: Colors.white)),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12), border: Border.all(color: Colors.white12)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('Owner Authentication',
                  style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              TextField(controller: _token, obscureText: true,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Owner Bearer Token')),
              const SizedBox(height: 6),
              const Text('Token এই স্ক্রিনের মেমোরিতে থাকবে; সংরক্ষণ করা হবে না।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
              const SizedBox(height: 10),
              DropdownButtonFormField<String>(
                value: _status,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Review Status'),
                items: const [
                  DropdownMenuItem(value: 'pending', child: Text('Pending review')),
                  DropdownMenuItem(value: 'accepted', child: Text('Accepted')),
                  DropdownMenuItem(value: 'rejected', child: Text('Rejected')),
                  DropdownMenuItem(value: 'all', child: Text('All candidates')),
                ],
                onChanged: _busy ? null : (value) {
                  if (value != null) setState(() { _status = value; _items = []; });
                },
              ),
              const SizedBox(height: 10),
              SizedBox(height: 44, child: ElevatedButton.icon(
                onPressed: _busy ? null : _load,
                icon: const Icon(Icons.search, color: Colors.black),
                label: const Text('Load Discovery Queue',
                    style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
                style: ElevatedButton.styleFrom(backgroundColor: Colors.amber),
              )),
              const SizedBox(height: 14),
              const Divider(color: Colors.white12),
              const Text('Five-source match readiness',
                  style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              TextField(controller: _matchId,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Exact Match ID')),
              const SizedBox(height: 8),
              SizedBox(height: 42, child: OutlinedButton.icon(
                onPressed: _busy ? null : _checkReadiness,
                icon: const Icon(Icons.health_and_safety, color: Colors.amber),
                label: const Text('Check 5-source readiness',
                    style: TextStyle(color: Colors.amber)),
              )),
              if (_readiness != null) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(11),
                  decoration: BoxDecoration(
                    color: const Color(0xFF10151e),
                    borderRadius: BorderRadius.circular(9),
                    border: Border.all(color: (_readiness!['ready'] == true)
                        ? Colors.greenAccent : Colors.orangeAccent),
                  ),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text('${_readiness!['match_title'] ?? _readiness!['match_id']}',
                        style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                    const SizedBox(height: 4),
                    Text('Ready: ${_readiness!['ready_sources']}/${_readiness!['target_sources']} • Missing: ${_readiness!['missing_sources']}',
                        style: const TextStyle(color: Colors.white, fontSize: 13)),
                    Text('Pending review candidates: ${_readiness!['pending_review_candidates']} (not counted)',
                        style: const TextStyle(color: Colors.white60, fontSize: 11)),
                    Text(_readiness!['ready'] == true
                        ? '৫টি সোর্স প্রস্তুত।'
                        : 'লক্ষ্য পূরণ হয়নি। বাকি সোর্স Owner review ও health approval ছাড়া ব্যবহারযোগ্য হবে না।',
                        style: TextStyle(color: _readiness!['ready'] == true
                            ? Colors.greenAccent : Colors.orangeAccent, fontSize: 11)),
                  ]),
                ),
              ],
            ]),
          ),
          const SizedBox(height: 12),
          if (_items.isEmpty)
            Container(
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(color: const Color(0xFF1c222d),
                  borderRadius: BorderRadius.circular(10)),
              child: const Text('এখনো কোনো সোর্স লোড হয়নি। Owner token দিয়ে Queue Load করুন।',
                  style: TextStyle(color: Colors.white54, fontSize: 12)),
            ),
          ..._items.map((item) {
            final status = (item['status'] ?? '').toString();
            final registered = (item['registered_source_id'] ?? '').toString().isNotEmpty;
            final accepted = status == 'accepted';
            return Container(
              margin: const EdgeInsets.only(top: 10),
              padding: const EdgeInsets.all(13),
              decoration: BoxDecoration(color: const Color(0xFF1c222d),
                  borderRadius: BorderRadius.circular(11), border: Border.all(color: Colors.white12)),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Expanded(child: Text((item['label'] ?? 'Discovered source').toString(),
                      style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold))),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    decoration: BoxDecoration(color: status == 'pending'
                        ? Colors.orange.withOpacity(0.16)
                        : status == 'accepted' ? Colors.green.withOpacity(0.16)
                        : Colors.red.withOpacity(0.16), borderRadius: BorderRadius.circular(20)),
                    child: Text(status.toUpperCase(),
                        style: TextStyle(fontSize: 10, color: status == 'pending'
                            ? Colors.orangeAccent : status == 'accepted'
                                ? Colors.greenAccent : Colors.redAccent)),
                  ),
                ]),
                const SizedBox(height: 6),
                Text('Match: ${item['match_id']} • ${item['source_country'] ?? 'Country unknown'} • ${item['quality'] ?? 'Quality unknown'}',
                    style: const TextStyle(color: Colors.white70, fontSize: 11)),
                const SizedBox(height: 4),
                Text((item['url'] ?? '').toString(),
                    style: const TextStyle(color: Colors.white60, fontSize: 10)),
                Text('Host: ${item['source_host'] ?? '-'} • Method: ${item['discovery_method'] ?? '-'}',
                    style: const TextStyle(color: Colors.white54, fontSize: 10)),
                if ((item['review_note'] ?? '').toString().isNotEmpty)
                  Padding(padding: const EdgeInsets.only(top: 5),
                    child: Text('Review note: ${item['review_note']}',
                      style: const TextStyle(color: Colors.white54, fontSize: 11))),
                if (registered)
                  Padding(padding: const EdgeInsets.only(top: 6),
                    child: Text('Registered: ${item['registered_source_id']} • Pending health • Not approved for playback',
                      style: const TextStyle(color: Colors.orangeAccent, fontSize: 11))),
                if (status == 'pending') ...[
                  const SizedBox(height: 8),
                  TextField(controller: _note, maxLength: 500,
                    style: const TextStyle(color: Colors.white),
                    decoration: _decoration('Optional review note')),
                  Wrap(spacing: 8, runSpacing: 4, children: [
                    _action('Accept candidate', Icons.check_circle_outline,
                        () => _review(item, 'accept')),
                    _action('Reject', Icons.cancel_outlined,
                        () => _review(item, 'reject'), danger: true),
                  ]),
                ],
                if (accepted && !registered)
                  SizedBox(width: double.infinity,
                    child: _action('Register as unapproved pending source',
                      Icons.playlist_add_check,
                      () => _register(item))),
              ]),
            );
          }),
          if (_notice != null)
            Padding(padding: const EdgeInsets.only(top: 10),
              child: Text(_notice!, style: const TextStyle(color: Colors.greenAccent, fontSize: 12))),
          if (_error != null)
            Padding(padding: const EdgeInsets.only(top: 10),
              child: Text(_error!, style: const TextStyle(color: Colors.redAccent, fontSize: 12))),
          if (_busy) const Padding(padding: EdgeInsets.all(14),
            child: Center(child: CircularProgressIndicator(color: Colors.amber))),
        ],
      ),
    );
  }
}
