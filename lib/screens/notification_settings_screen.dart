import 'package:flutter/material.dart';

import '../services/push_notification_service.dart';

class NotificationSettingsScreen extends StatefulWidget {
  const NotificationSettingsScreen({super.key});

  @override
  State<NotificationSettingsScreen> createState() => _NotificationSettingsScreenState();
}

class _NotificationSettingsScreenState extends State<NotificationSettingsScreen> {
  static const Color _background = Color(0xFF080B11);
  static const Color _panel = Color(0xFF151B26);
  static const Color _orange = Color(0xFFFF6B00);

  Map<String, bool> _preferences = {};
  bool _loading = true;
  String? _error;
  final Set<String> _saving = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final values = await PushNotificationService.loadPreferences();
      if (!mounted) return;
      setState(() {
        _preferences = values;
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error.toString();
      });
    }
  }

  Future<void> _change(String key, bool value) async {
    final previous = _preferences[key] ?? true;
    setState(() {
      _preferences[key] = value;
      _saving.add(key);
    });
    try {
      await PushNotificationService.updatePreference(key, value);
    } catch (error) {
      if (!mounted) return;
      setState(() => _preferences[key] = previous);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Could not save preference: $error')),
      );
    } finally {
      if (mounted) setState(() => _saving.remove(key));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: _background,
      appBar: AppBar(
        backgroundColor: _background,
        foregroundColor: Colors.white,
        title: const Text('Notification Settings',
            style: TextStyle(fontWeight: FontWeight.bold)),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: _orange))
          : _error != null
              ? Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(_error!, style: const TextStyle(color: Colors.white70)),
                      TextButton(onPressed: _load,
                          child: const Text('Retry', style: TextStyle(color: _orange))),
                    ],
                  ),
                )
              : ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    const Text(
                      'Choose which push alerts you want to receive. Your choices are saved on this device.',
                      style: TextStyle(color: Colors.white70, height: 1.5),
                    ),
                    const SizedBox(height: 14),
                    ...PushNotificationService.preferenceLabels.entries.map((entry) {
                      final enabled = _preferences[entry.key] ?? true;
                      final saving = _saving.contains(entry.key);
                      return Card(
                        color: _panel,
                        margin: const EdgeInsets.only(bottom: 10),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                        ),
                        child: SwitchListTile(
                          value: enabled,
                          onChanged: saving ? null : (value) => _change(entry.key, value),
                          activeThumbColor: _orange,
                          title: Text(entry.value,
                              style: const TextStyle(color: Colors.white,
                                  fontWeight: FontWeight.w600)),
                          subtitle: saving
                              ? const Text('Saving…', style: TextStyle(color: Colors.white54))
                              : Text(enabled ? 'Enabled' : 'Disabled',
                                  style: const TextStyle(color: Colors.white54)),
                        ),
                      );
                    }),
                    const SizedBox(height: 8),
                    const Text(
                      'This controls push notifications only. The in-app notification inbox may still show announcements sent to all viewers. Device-level notification permission must also be enabled.',
                      style: TextStyle(color: Colors.white38, fontSize: 12, height: 1.5),
                    ),
                  ],
                ),
    );
  }
}
