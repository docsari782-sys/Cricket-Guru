import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../services/stream_source_service.dart';
import 'notification_settings_screen.dart';

class NotificationCenterScreen extends StatefulWidget {
  const NotificationCenterScreen({super.key});

  @override
  State<NotificationCenterScreen> createState() => _NotificationCenterScreenState();
}

class _NotificationCenterScreenState extends State<NotificationCenterScreen> {
  static const Color _background = Color(0xFF080B11);
  static const Color _panel = Color(0xFF151B26);
  static const Color _orange = Color(0xFFFF6B00);
  static const String _readKey = 'cricket_guru_tv_read_notification_ids_v1';

  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _items = [];
  Set<String> _readIds = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() { _loading = true; _error = null; });
    try {
      final prefs = await SharedPreferences.getInstance();
      final read = prefs.getStringList(_readKey) ?? <String>[];
      final items = await StreamSourceService.fetchNotifications();
      if (!mounted) return;
      setState(() {
        _readIds = read.toSet();
        _items = items;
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

  Future<void> _markRead(String id) async {
    if (_readIds.contains(id)) return;
    final next = {..._readIds, id};
    final prefs = await SharedPreferences.getInstance();
    await prefs.setStringList(_readKey, next.toList());
    if (mounted) setState(() => _readIds = next);
  }

  String _dateLabel(String value) {
    final date = DateTime.tryParse(value)?.toLocal();
    if (date == null) return value;
    final local = date.toString();
    return local.length >= 16 ? local.substring(0, 16) : local;
  }

  @override
  Widget build(BuildContext context) {
    final unread = _items.where((item) => !_readIds.contains('${item['id']}')).length;
    return Scaffold(
      backgroundColor: _background,
      appBar: AppBar(
        backgroundColor: _background,
        foregroundColor: Colors.white,
        title: const Text('Notifications', style: TextStyle(fontWeight: FontWeight.bold)),
        actions: [
          IconButton(
            tooltip: 'Notification settings',
            onPressed: () => Navigator.push(
              context,
              MaterialPageRoute<void>(
                builder: (_) => const NotificationSettingsScreen(),
              ),
            ),
            icon: const Icon(Icons.settings_outlined),
          ),
          IconButton(
            tooltip: 'Refresh',
            onPressed: _load,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: RefreshIndicator(
        color: _orange,
        onRefresh: _load,
        child: _loading
            ? const Center(child: CircularProgressIndicator(color: _orange))
            : _error != null
                ? ListView(children: [
                    const SizedBox(height: 120),
                    const Icon(Icons.cloud_off, color: Colors.white54, size: 42),
                    const SizedBox(height: 12),
                    Center(child: Padding(
                      padding: const EdgeInsets.all(20),
                      child: Text(_error!, textAlign: TextAlign.center,
                          style: const TextStyle(color: Colors.white70)),
                    )),
                    Center(child: TextButton(onPressed: _load,
                        child: const Text('Try again', style: TextStyle(color: _orange)))),
                  ])
                : _items.isEmpty
                    ? ListView(children: const [
                        SizedBox(height: 140),
                        Icon(Icons.notifications_off_outlined, color: Colors.white38, size: 48),
                        SizedBox(height: 14),
                        Center(child: Text('No notifications yet',
                            style: TextStyle(color: Colors.white70, fontSize: 16))),
                        SizedBox(height: 6),
                        Center(child: Text('New updates from Cricket Guru will appear here.',
                            style: TextStyle(color: Colors.white38))),
                      ])
                    : ListView(
                        padding: const EdgeInsets.all(14),
                        children: [
                          Padding(
                            padding: const EdgeInsets.only(bottom: 12),
                            child: Text('$unread unread',
                                style: const TextStyle(color: _orange, fontWeight: FontWeight.bold)),
                          ),
                          ..._items.map((item) {
                            final id = '${item['id']}';
                            final isRead = _readIds.contains(id);
                            return Card(
                              color: _panel,
                              margin: const EdgeInsets.only(bottom: 10),
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(14),
                                side: BorderSide(color: isRead ? Colors.white12 : _orange.withValues(alpha: 0.7)),
                              ),
                              child: ListTile(
                                contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                                leading: Icon(
                                  isRead ? Icons.notifications_none : Icons.notifications_active,
                                  color: isRead ? Colors.white54 : _orange,
                                ),
                                title: Text(item['title'] as String,
                                    style: TextStyle(color: Colors.white,
                                        fontWeight: isRead ? FontWeight.w500 : FontWeight.bold)),
                                subtitle: Padding(
                                  padding: const EdgeInsets.only(top: 6),
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(item['body'] as String,
                                          style: const TextStyle(color: Colors.white70)),
                                      const SizedBox(height: 8),
                                      Text(_dateLabel(item['created_at'] as String),
                                          style: const TextStyle(color: Colors.white38, fontSize: 11)),
                                    ],
                                  ),
                                ),
                                onTap: () => _markRead(id),
                              ),
                            );
                          }),
                        ],
                      ),
      ),
    );
  }
}
