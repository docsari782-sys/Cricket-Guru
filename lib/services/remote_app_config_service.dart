import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_remote_config/firebase_remote_config.dart';
import 'package:flutter/foundation.dart';

/// Firebase Remote Config is a fallback only. The Owner-managed server
/// configuration remains authoritative whenever the CRICKET_GURU API is reachable.
class RemoteAppConfigService {
  RemoteAppConfigService._();

  static FirebaseRemoteConfig? _remoteConfig;
  static bool _initialized = false;

  static const Map<String, Object> _defaults = {
    'app_name': 'Cricket Guru',
    'home_message': '',
    'maintenance_enabled': false,
    'maintenance_message': '',
    'contact_email': '',
    'telegram_url': '',
    'update_url': '',
    'copyright_text': 'Cricket Guru. All rights reserved.',
  };

  static Future<void> initialize() async {
    if (_initialized) return;
    try {
      if (Firebase.apps.isEmpty) {
        await Firebase.initializeApp();
      }
      final remoteConfig = FirebaseRemoteConfig.instance;
      await remoteConfig.setConfigSettings(RemoteConfigSettings(
        fetchTimeout: const Duration(seconds: 8),
        minimumFetchInterval: kDebugMode
            ? const Duration(minutes: 1)
            : const Duration(hours: 1),
      ));
      await remoteConfig.setDefaults(_defaults);
      await remoteConfig.fetchAndActivate();
      _remoteConfig = remoteConfig;
      _initialized = true;
      debugPrint('CRICKET_GURU Firebase Remote Config initialized.');
    } catch (error) {
      // Missing Firebase project config must never prevent app startup.
      debugPrint('CRICKET_GURU Remote Config unavailable; server config remains primary: $error');
    }
  }

  static Map<String, dynamic>? getFallbackConfig() {
    final remoteConfig = _remoteConfig;
    if (remoteConfig == null) return null;
    final appName = remoteConfig.getString('app_name').trim();
    final homeMessage = remoteConfig.getString('home_message');
    final maintenanceMessage = remoteConfig.getString('maintenance_message');
    return {
      'app_name': appName.isEmpty || appName == 'CRICKET_GURU TV' ? 'Cricket Guru' : appName,
      'home_message': homeMessage,
      'maintenance_enabled': remoteConfig.getBool('maintenance_enabled'),
      'maintenance_message': maintenanceMessage,
      'contact_email': remoteConfig.getString('contact_email').trim(),
      'telegram_url': remoteConfig.getString('telegram_url').trim(),
      'update_url': remoteConfig.getString('update_url').trim(),
      'copyright_text': remoteConfig.getString('copyright_text').trim(),
    };
  }
}
