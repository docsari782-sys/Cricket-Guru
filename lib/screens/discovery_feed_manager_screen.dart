import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';

class DiscoveryFeedManagerScreen extends StatefulWidget {
  final String adminToken;
  const DiscoveryFeedManagerScreen({super.key, this.adminToken = ''});

  @override
  State<DiscoveryFeedManagerScreen> createState() => _DiscoveryFeedManagerScreenState();
}

class _DiscoveryFeedManagerScreenState extends State<DiscoveryFeedManagerScreen> {
  final _token = TextEditingController();
  final _url = TextEditingController();
  final _provider = TextEditingController();
  final _country = TextEditingController();
  String _type = 'auto';
  int _scanInterval = 5;
  int _retryAttempts = 1;
  bool _autoPauseEnabled = true;
  int _failureThreshold = 3;
  List<Map<String, dynamic>> _feeds = [];
  String? _historyFeedId;
  List<Map<String, dynamic>> _history = [];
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
    _url.dispose();
    _provider.dispose();
    _country.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() { _busy = true; _error = null; _notice = null; });
    try {
      await action();
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _load() => _run(() async {
    final token = _token.text.trim();
    if (token.isEmpty) throw Exception('Owner Bearer Token দিন।');
    final feeds = await StreamSourceService.fetchDiscoveryFeeds(adminToken: token);
    if (!mounted) return;
    setState(() { _feeds = feeds; _notice = 'Feed list refreshed.'; });
  });

  Future<void> _add() => _run(() async {
    if (_token.text.trim().isEmpty) throw Exception('Owner Bearer Token দিন।');
    if (_url.text.trim().isEmpty || _provider.text.trim().isEmpty) {
      throw Exception('Feed URL এবং Provider Name প্রয়োজন।');
    }
    await StreamSourceService.createDiscoveryFeed(
      adminToken: _token.text.trim(),
      url: _url.text.trim(),
      feedType: _type,
      provider: _provider.text.trim(),
      country: _country.text.trim(),
      scanIntervalMinutes: _scanInterval,
      retryAttempts: _retryAttempts,
      autoPauseEnabled: _autoPauseEnabled,
      failureThreshold: _failureThreshold,
    );
    _url.clear();
    _provider.clear();
    _country.clear();
    final feeds = await StreamSourceService.fetchDiscoveryFeeds(adminToken: _token.text.trim());
    if (!mounted) return;
    setState(() { _feeds = feeds; _notice = 'নতুন Feed নিরাপদে যোগ হয়েছে।'; });
  });

  Future<void> _toggle(Map<String, dynamic> feed, bool enabled) => _run(() async {
    await StreamSourceService.updateDiscoveryFeed(
      adminToken: _token.text.trim(),
      feedId: feed['feed_id'].toString(),
      changes: {'enabled': enabled},
    );
    final feeds = await StreamSourceService.fetchDiscoveryFeeds(adminToken: _token.text.trim());
    if (!mounted) return;
    setState(() { _feeds = feeds; _notice = enabled ? 'Feed enabled.' : 'Feed paused.'; });
  });

  Future<void> _scanNow(Map<String, dynamic> feed) => _run(() async {
    final feedId = feed['feed_id'].toString();
    final result = await StreamSourceService.scanDiscoveryFeedNow(
      adminToken: _token.text.trim(), feedId: feedId,
    );
    final runs = await StreamSourceService.fetchDiscoveryFeedHistory(
      adminToken: _token.text.trim(), feedId: feedId, limit: 30,
    );
    if (!mounted) return;
    setState(() {
      _historyFeedId = feedId;
      _history = runs;
      _notice = 'Scan complete: new ${result['submitted'] ?? 0}, '
          'duplicates ${result['duplicates'] ?? 0}, rejected ${result['rejected'] ?? 0}.';
    });
  });

  Future<void> _showHistory(Map<String, dynamic> feed) => _run(() async {
    final feedId = feed['feed_id'].toString();
    final runs = await StreamSourceService.fetchDiscoveryFeedHistory(
      adminToken: _token.text.trim(), feedId: feedId, limit: 30,
    );
    if (!mounted) return;
    setState(() { _historyFeedId = feedId; _history = runs; _notice = 'Scan history loaded.'; });
  });

  String _formatStamp(dynamic value) {
    final parsed = DateTime.tryParse((value ?? '').toString());
    if (parsed == null) return (value ?? 'Time unavailable').toString();
    final local = parsed.toLocal();
    final date = '${local.year}-${local.month.toString().padLeft(2, '0')}-${local.day.toString().padLeft(2, '0')}';
    final time = '${local.hour.toString().padLeft(2, '0')}:${local.minute.toString().padLeft(2, '0')}';
    return '$date $time';
  }
  Future<void> _delete(Map<String, dynamic> feed) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('এই Feed মুছে ফেলবেন?', style: TextStyle(color: Colors.white)),
        content: Text((feed['provider'] ?? 'Feed').toString(),
            style: const TextStyle(color: Colors.white70)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('মুছে ফেলুন', style: TextStyle(color: Colors.redAccent))),
        ],
      ),
    );
    if (accepted != true) return;
    await _run(() async {
      await StreamSourceService.deleteDiscoveryFeed(
        adminToken: _token.text.trim(), feedId: feed['feed_id'].toString(),
      );
      final feeds = await StreamSourceService.fetchDiscoveryFeeds(adminToken: _token.text.trim());
      if (!mounted) return;
      setState(() { _feeds = feeds; _notice = 'Feed deleted.'; });
    });
  }

  InputDecoration _decoration(String label) => InputDecoration(
    labelText: label,
    labelStyle: const TextStyle(color: Colors.white60),
    filled: true,
    fillColor: const Color(0xFF10151e),
    border: OutlineInputBorder(borderRadius: BorderRadius.circular(9)),
  );

  Widget _button(String label, IconData icon, VoidCallback action) => SizedBox(
    width: double.infinity,
    child: ElevatedButton.icon(
      onPressed: _busy ? null : action,
      icon: Icon(icon, color: Colors.black),
      label: Text(label, style: const TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
      style: ElevatedButton.styleFrom(backgroundColor: Colors.amber,
          padding: const EdgeInsets.symmetric(vertical: 12)),
    ),
  );

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('লাইভ ম্যাচ খোঁজার Feed',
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
              const Text('আপনার Admin লগইন স্বয়ংক্রিয়ভাবে ব্যবহার হবে। আলাদা Token দিতে হবে না।',
                  style: TextStyle(color: Colors.white70, fontSize: 12)),
              _button('Feed তালিকা দেখুন', Icons.sync, _load),
            ]),
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12), border: Border.all(color: Colors.white12)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('নতুন খেলার Feed যোগ করুন',
                  style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              TextField(controller: _url, keyboardType: TextInputType.url,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('ম্যাচ/লাইভ লিংকের Feed URL')),
              const SizedBox(height: 8),
              TextField(controller: _provider,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Feed-এর নাম *')),
              const SizedBox(height: 8),
              TextField(controller: _country,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('দেশ (ঐচ্ছিক, যেমন BD)')),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                value: _type,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Feed-এর ধরন'),
                items: const [
                  DropdownMenuItem(value: 'auto', child: Text('স্বয়ংক্রিয়ভাবে চিনুন')),
                  DropdownMenuItem(value: 'm3u', child: Text('M3U / M3U8 তালিকা')),
                  DropdownMenuItem(value: 'json', child: Text('JSON API (উন্নত)')),
                ],
                onChanged: _busy ? null : (value) { if (value != null) setState(() => _type = value); },
              ),
              Theme(
                data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  title: const Text('উন্নত সেটিংস (ঐচ্ছিক)',
                      style: TextStyle(color: Colors.white70, fontSize: 13)),
                  children: [
              const SizedBox(height: 8),
              DropdownButtonFormField<int>(
                value: _scanInterval,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('কতক্ষণ পরপর পরীক্ষা হবে'),
                items: const [
                  DropdownMenuItem(value: 1, child: Text('প্রতি ১ মিনিটে')),
                  DropdownMenuItem(value: 5, child: Text('প্রতি ৫ মিনিটে')),
                  DropdownMenuItem(value: 15, child: Text('প্রতি ১৫ মিনিটে')),
                  DropdownMenuItem(value: 30, child: Text('প্রতি ৩০ মিনিটে')),
                  DropdownMenuItem(value: 60, child: Text('প্রতি ১ ঘণ্টায়')),
                  DropdownMenuItem(value: 360, child: Text('প্রতি ৬ ঘণ্টায়')),
                  DropdownMenuItem(value: 1440, child: Text('প্রতি ২৪ ঘণ্টায়')),
                ],
                onChanged: _busy ? null : (value) { if (value != null) setState(() => _scanInterval = value); },
              ),
              const SizedBox(height: 8),
              DropdownButtonFormField<int>(
                value: _retryAttempts,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('ব্যর্থ হলে কতবার আবার চেষ্টা করবে'),
                items: const [
                  DropdownMenuItem(value: 0, child: Text('আবার চেষ্টা নয়')),
                  DropdownMenuItem(value: 1, child: Text('১ বার চেষ্টা')),
                  DropdownMenuItem(value: 2, child: Text('২ বার চেষ্টা')),
                  DropdownMenuItem(value: 3, child: Text('৩ বার চেষ্টা')),
                ],
                onChanged: _busy ? null : (value) { if (value != null) setState(() => _retryAttempts = value); },
              ),
              const SizedBox(height: 8),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                value: _autoPauseEnabled,
                activeColor: Colors.amber,
                title: const Text('সমস্যা হলে Feed বন্ধ রাখুন', style: TextStyle(color: Colors.white, fontSize: 13)),
                subtitle: const Text('পরপর ব্যর্থ হলে Feed স্বয়ংক্রিয়ভাবে Pause হবে।', style: TextStyle(color: Colors.white54, fontSize: 10)),
                onChanged: _busy ? null : (value) => setState(() => _autoPauseEnabled = value),
              ),
              DropdownButtonFormField<int>(
                value: _failureThreshold,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('কতবার ব্যর্থ হলে বন্ধ হবে'),
                items: const [
                  DropdownMenuItem(value: 1, child: Text('১ বার ব্যর্থ হলে')),
                  DropdownMenuItem(value: 2, child: Text('২ বার ব্যর্থ হলে')),
                  DropdownMenuItem(value: 3, child: Text('৩ বার ব্যর্থ হলে')),
                  DropdownMenuItem(value: 5, child: Text('৫ বার ব্যর্থ হলে')),
                  DropdownMenuItem(value: 10, child: Text('১০ বার ব্যর্থ হলে')),
                ],
                onChanged: _busy ? null : (value) { if (value != null) setState(() => _failureThreshold = value); },
              ),
                  ],
                ),
              ),
              const SizedBox(height: 10),
              _button('Feed যোগ করুন', Icons.add_link, _add),
              const SizedBox(height: 6),
              const Text('সর্বোচ্চ ১০টি Feed। URL-এ API key, password বা secret query token দেওয়া যাবে না।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12), border: Border.all(color: Colors.white12)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Text('যোগ করা Feed (${_feeds.length}/10)',
                  style: const TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              if (_feeds.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 12),
                  child: Text('কোনো Feed লোড হয়নি। Admin লগইন দিয়ে তালিকা হালনাগাদ করুন।',
                      style: TextStyle(color: Colors.white54, fontSize: 12)),
                ),
              ..._feeds.map((feed) {
                final enabled = feed['enabled'] == true;
                return Container(
                  margin: const EdgeInsets.only(top: 9),
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(color: const Color(0xFF10151e),
                      borderRadius: BorderRadius.circular(9), border: Border.all(color: Colors.white10)),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Row(children: [
                      Expanded(child: Text((feed['provider'] ?? 'Feed').toString(),
                          style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold))),
                      Switch(value: enabled, activeColor: Colors.amber,
                          onChanged: _busy ? null : (value) => _toggle(feed, value)),
                      IconButton(onPressed: _busy ? null : () => _delete(feed),
                          icon: const Icon(Icons.delete_outline, color: Colors.redAccent)),
                    ]),
                    Text((feed['url'] ?? '').toString(),
                        style: const TextStyle(color: Colors.white60, fontSize: 10)),
                    Text('${feed['feed_type']} • ${(feed['country'] ?? '').toString().isEmpty ? 'Country unspecified' : feed['country']} • every ${feed['scan_interval_minutes'] ?? 5} min • retries ${feed['retry_attempts'] ?? 1} • ${enabled ? 'Enabled' : 'Paused'}',
                        style: TextStyle(color: enabled ? Colors.greenAccent : Colors.orangeAccent, fontSize: 10)),
                    const SizedBox(height: 5),
                    Text(
                      'Health: ${(feed['last_status'] ?? 'unknown').toString().toUpperCase()} • consecutive failures: ${feed['consecutive_failures'] ?? 0}/${feed['failure_threshold'] ?? 3}',
                      style: const TextStyle(color: Colors.white70, fontSize: 10),
                    ),
                    if ((feed['last_checked_at'] ?? '').toString().isNotEmpty)
                      Text('সর্বশেষ পরীক্ষা: ${_formatStamp(feed['last_checked_at'])}',
                          style: const TextStyle(color: Colors.white54, fontSize: 10)),
                    if ((feed['last_error_code'] ?? '').toString().isNotEmpty)
                      Text('সর্বশেষ সমস্যা: ${feed['last_error_code']}',
                          style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
                    if ((feed['auto_paused_at'] ?? '').toString().isNotEmpty)
                      const Text('স্বয়ংক্রিয়ভাবে বন্ধ: বারবার ব্যর্থ হওয়ায় Feed বন্ধ। Switch দিয়ে Owner পুনরায় চালু করতে পারবেন।',
                          style: TextStyle(color: Colors.redAccent, fontSize: 10)),
                    Wrap(alignment: WrapAlignment.end, spacing: 4, children: [
                      TextButton.icon(
                        onPressed: _busy || !enabled ? null : () => _scanNow(feed),
                        icon: const Icon(Icons.play_arrow, color: Colors.greenAccent, size: 17),
                        label: const Text('এখন পরীক্ষা করুন', style: TextStyle(color: Colors.greenAccent, fontSize: 12)),
                      ),
                      TextButton.icon(
                        onPressed: _busy ? null : () => _showHistory(feed),
                        icon: const Icon(Icons.history, color: Colors.amber, size: 17),
                        label: const Text('পরীক্ষার ইতিহাস', style: TextStyle(color: Colors.amber, fontSize: 12)),
                      ),
                    ]),
                  ]),
                );
              }),
            ]),
          ),
          if (_historyFeedId != null)
            Container(
              margin: const EdgeInsets.only(top: 14), padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(color: const Color(0xFF1c222d), borderRadius: BorderRadius.circular(12), border: Border.all(color: Colors.amber.withOpacity(0.35))),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  const Expanded(child: Text('Feed পরীক্ষার ইতিহাস • Last 12 Hours', style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold))),
                  IconButton(onPressed: _busy ? null : () => setState(() { _historyFeedId = null; _history = []; }), icon: const Icon(Icons.close, color: Colors.white60)),
                ]),
                if (_history.isEmpty) const Text('এই Feed-এর গত ১২ ঘণ্টায় কোনো scan record নেই।', style: TextStyle(color: Colors.white54, fontSize: 12)),
                ..._history.map((run) {
                  final status = (run['status'] ?? 'unknown').toString();
                  final statusColor = status == 'success' ? Colors.greenAccent : status == 'partial' ? Colors.orangeAccent : status == 'blocked' ? Colors.deepOrangeAccent : Colors.redAccent;
                  return Container(margin: const EdgeInsets.only(top: 8), padding: const EdgeInsets.all(10), decoration: BoxDecoration(color: const Color(0xFF10151e), borderRadius: BorderRadius.circular(8)),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Row(children: [Expanded(child: Text(_formatStamp(run['completed_at']), style: const TextStyle(color: Colors.white70, fontSize: 11))), Text(status.toUpperCase(), style: TextStyle(color: statusColor, fontWeight: FontWeight.bold, fontSize: 10))]),
                      const SizedBox(height: 5),
                      Text('Entries: ${run['entries_seen']} • New: ${run['submitted']} • Duplicate: ${run['duplicates']} • Rejected: ${run['rejected']}', style: const TextStyle(color: Colors.white70, fontSize: 10)),
                      if ((run['error_code'] ?? '').toString().isNotEmpty) Text('Error: ${run['error_code']}', style: const TextStyle(color: Colors.redAccent, fontSize: 10)),
                    ]));
                }),
                const Padding(padding: EdgeInsets.only(top: 8), child: Text('Feed URL ও private data history-তে রাখা হয় না। পুরোনো scan record ১২ ঘণ্টা পর মুছে যায়।', style: TextStyle(color: Colors.white54, fontSize: 10))),
              ]),
            ),
          if (_notice != null)
            Padding(padding: const EdgeInsets.only(top: 10),
                child: Text(_notice!, style: const TextStyle(color: Colors.greenAccent))),
          if (_error != null)
            Padding(padding: const EdgeInsets.only(top: 10),
                child: Text(_error!, style: const TextStyle(color: Colors.redAccent))),
          if (_busy) const Padding(padding: EdgeInsets.all(12),
              child: Center(child: CircularProgressIndicator(color: Colors.amber))),
        ],
      ),
    );
  }
}
