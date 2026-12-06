import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../screens/notification_center_screen.dart';
import 'remote_app_config_service.dart';

final GlobalKey<NavigatorState> cricfyNavigatorKey = GlobalKey<NavigatorState>();
final GlobalKey<ScaffoldMessengerState> cricfyMessengerKey =
    GlobalKey<ScaffoldMessengerState>();

@pragma('vm:entry-point')
Future<void> cricfyFirebaseBackgroundHandler(RemoteMessage message) async {
  try {
    await Firebase.initializeApp();
  } catch (error) {
    debugPrint('CRICFY background Firebase initialization unavailable: $error');
  }
}

class PushNotificationService {
  PushNotificationService._();

  static bool _initialized = false;
  static const Map<String, String> _topics = {
    'general': 'cricfy_tv_general',
    'score_updates': 'cricfy_tv_score_updates',
    'match_status': 'cricfy_tv_match_status',
    'schedule_changes': 'cricfy_tv_schedule_changes',
    'kickoff_reminders': 'cricfy_tv_kickoff_reminders',
  };
  static const Map<String, String> preferenceLabels = {
    'general': 'General announcements',
    'score_updates': 'Live score updates',
    'match_status': 'Match live / finished alerts',
    'schedule_changes': 'Schedule change alerts',
    'kickoff_reminders': 'Kickoff reminders (30 and 5 minutes)',
  };
  static const String _preferencePrefix = 'cricfy_tv_push_preference_';

  static Future<Map<String, bool>> loadPreferences() async {
    final prefs = await SharedPreferences.getInstance();
    return {
      for (final key in _topics.keys)
        key: prefs.getBool('$_preferencePrefix$key') ?? true,
    };
  }

  static Future<void> updatePreference(String key, bool enabled) async {
    final topic = _topics[key];
    if (topic == null) throw ArgumentError.value(key, 'key', 'Unknown notification category.');
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool('$_preferencePrefix$key', enabled);
    try {
      await Firebase.initializeApp();
      final messaging = FirebaseMessaging.instance;
      if (enabled) {
        await messaging.subscribeToTopic(topic);
      } else {
        await messaging.unsubscribeFromTopic(topic);
      }
    } catch (error) {
      debugPrint('CRICFY notification preference saved locally; topic sync pending: $error');
    }
  }

  static Future<void> initialize() async {
    if (_initialized) return;
    try {
      await Firebase.initializeApp();
      await RemoteAppConfigService.initialize();
      FirebaseMessaging.onBackgroundMessage(cricfyFirebaseBackgroundHandler);
      final messaging = FirebaseMessaging.instance;
      final settings = await messaging.requestPermission(
        alert: true,
        badge: true,
        sound: true,
        provisional: false,
      );
      if (settings.authorizationStatus == AuthorizationStatus.denied) {
        debugPrint('CRICFY notifications permission was denied by the user.');
        _initialized = true;
        return;
      }

      await messaging.unsubscribeFromTopic('cricfy_tv_all');
      final preferences = await loadPreferences();
      for (final entry in _topics.entries) {
        if (entry.key == 'general' && preferences[entry.key] == true) {
          await messaging.subscribeToTopic(entry.value);
        } else if (preferences[entry.key] == true) {
          await messaging.subscribeToTopic(entry.value);
        } else {
          await messaging.unsubscribeFromTopic(entry.value);
        }
      }
      FirebaseMessaging.onMessage.listen(_showForegroundMessage);
      FirebaseMessaging.onMessageOpenedApp.listen((_) => _openInbox());
      final initialMessage = await messaging.getInitialMessage();
      if (initialMessage != null) _openInbox();
      _initialized = true;
      debugPrint('CRICFY Firebase Messaging initialized with saved notification preferences.');
    } catch (error, stackTrace) {
      // Firebase is optional until the Firebase Android app config is supplied.
      debugPrint('CRICFY Firebase Messaging is not configured: $error');
      debugPrintStack(stackTrace: stackTrace);
    }
  }

  static void _showForegroundMessage(RemoteMessage message) {
    final title = message.notification?.title ?? 'Cricket Guru';
    final body = message.notification?.body ?? 'You have a new notification.';
    cricfyMessengerKey.currentState?.showSnackBar(
      SnackBar(
        content: Text('$title\n$body'),
        duration: const Duration(seconds: 5),
        action: SnackBarAction(
          label: 'OPEN',
          onPressed: _openInbox,
        ),
      ),
    );
  }

  static void _openInbox() {
    final navigator = cricfyNavigatorKey.currentState;
    if (navigator == null) return;
    navigator.push(
      MaterialPageRoute<void>(
        builder: (_) => const NotificationCenterScreen(),
      ),
    );
  }
}
