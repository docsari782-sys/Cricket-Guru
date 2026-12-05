import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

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

      await messaging.subscribeToTopic('cricfy_tv_all');
      FirebaseMessaging.onMessage.listen(_showForegroundMessage);
      FirebaseMessaging.onMessageOpenedApp.listen((_) => _openInbox());
      final initialMessage = await messaging.getInitialMessage();
      if (initialMessage != null) _openInbox();
      _initialized = true;
      debugPrint('CRICFY Firebase Messaging initialized and topic subscribed.');
    } catch (error, stackTrace) {
      // Firebase is optional until the Firebase Android app config is supplied.
      debugPrint('CRICFY Firebase Messaging is not configured: $error');
      debugPrintStack(stackTrace: stackTrace);
    }
  }

  static void _showForegroundMessage(RemoteMessage message) {
    final title = message.notification?.title ?? 'CRICFY TV';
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
