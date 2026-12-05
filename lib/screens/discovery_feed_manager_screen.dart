import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';

class DiscoveryFeedManagerScreen extends StatefulWidget {
  const DiscoveryFeedManagerScreen({super.key});

  @override
  State<DiscoveryFeedManagerScreen> createState() => _DiscoveryFeedManagerScreenState();
}

class _DiscoveryFeedManagerScreenState extends State<DiscoveryFeedManagerScreen> {
  final _token = TextEditingController();
  final _url = TextEditingController();
  final _provider = TextEditingController();
  final _country = TextEditingController();
  String _type = 'auto';
  List<Map<String, dynamic>> _feeds = [];
  bool _busy = false;
  String? _error;
  String? _notice;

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

  Future<void> _delete(Map<String, dynamic> feed) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Delete discovery feed?', style: TextStyle(color: Colors.white)),
        content: Text((feed['provider'] ?? 'Feed').toString(),
            style: const TextStyle(color: Colors.white70)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(context, true),
              child: const Text('Delete', style: TextStyle(color: Colors.redAccent))),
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
        title: const Text('Global Sports Feed Manager',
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
              const Text('Owner Server Connection',
                  style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              const SizedBox(height: 10),
              TextField(controller: _token, obscureText: true,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Owner Bearer Token')),
              const SizedBox(height: 6),
              const Text('টোকেন শুধু এই স্ক্রিনের মেমোরিতে থাকবে; সংরক্ষণ করা হবে না।',
                  style: TextStyle(color: Colors.white54, fontSize: 11)),
              const SizedBox(height: 8),
              _button('Load Configured Feeds', Icons.sync, _load),
            ]),
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12), border: Border.all(color: Colors.white12)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('Add Public Sports Feed',
                  style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              TextField(controller: _url, keyboardType: TextInputType.url,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Public M3U / M3U8 / JSON API URL')),
              const SizedBox(height: 8),
              TextField(controller: _provider,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Provider / Source Name')),
              const SizedBox(height: 8),
              TextField(controller: _country,
                  style: const TextStyle(color: Colors.white),
                  decoration: _decoration('Country (optional, e.g. BD / GB / SG)')),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                value: _type,
                dropdownColor: const Color(0xFF1c222d),
                style: const TextStyle(color: Colors.white),
                decoration: _decoration('Feed Format'),
                items: const [
                  DropdownMenuItem(value: 'auto', child: Text('Auto detect')),
                  DropdownMenuItem(value: 'm3u', child: Text('M3U / M3U8')),
                  DropdownMenuItem(value: 'json', child: Text('JSON API')),
                ],
                onChanged: _busy ? null : (value) { if (value != null) setState(() => _type = value); },
              ),
              const SizedBox(height: 10),
              _button('Add Feed', Icons.add_link, _add),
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
              Text('Configured Feeds (${_feeds.length}/10)',
                  style: const TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
              if (_feeds.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 12),
                  child: Text('কোনো Feed লোড হয়নি। Owner token দিয়ে Load চাপুন।',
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
                    Text('${feed['feed_type']} • ${(feed['country'] ?? '').toString().isEmpty ? 'Country unspecified' : feed['country']} • ${enabled ? 'Enabled' : 'Paused'}',
                        style: TextStyle(color: enabled ? Colors.greenAccent : Colors.orangeAccent, fontSize: 10)),
                  ]),
                );
              }),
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
