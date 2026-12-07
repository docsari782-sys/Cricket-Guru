import 'dart:async';
import 'dart:ui';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_crashlytics/firebase_crashlytics.dart';
import 'package:flutter/foundation.dart';

import 'remote_app_config_service.dart';
import 'stream_source_service.dart';

/// Crashlytics is best-effort: its native component must never block Admin
/// startup, Firebase Authentication, or the independent Remote Config fallback.
class CrashReportingService {
  CrashReportingService._();

  static FirebaseCrashlytics? _crashlytics;
  static const String _appVersion = '1.0.0+1';

  static Future<void> initialize() async {
    FlutterError.onError = (details) {
      FlutterError.presentError(details);
      final crashlytics = _crashlytics;
      if (crashlytics != null) {
        unawaited(crashlytics.recordFlutterFatalError(details));
      }
      unawaited(_sendHealthEvent('flutter_fatal', 'uncaught_flutter_error'));
    };

    PlatformDispatcher.instance.onError = (error, stack) {
      final crashlytics = _crashlytics;
      if (crashlytics != null) {
        unawaited(crashlytics.recordError(error, stack, fatal: true));
      }
      unawaited(_sendHealthEvent('platform_fatal', 'uncaught_platform_error'));
      return false;
    };

    // Crashlytics is diagnostic only. Some Android builds may not contain
    // its native Firebase component; treat that as a disabled diagnostic
    // feature rather than allowing it to interrupt Admin startup.
    try {
      if (Firebase.apps.isNotEmpty) {
        final crashlytics = FirebaseCrashlytics.instance;
        await crashlytics.setCrashlyticsCollectionEnabled(true);
        _crashlytics = crashlytics;
      }
    } catch (error, stackTrace) {
      _crashlytics = null;
      debugPrint('Cricket Guru Admin: Crashlytics disabled: $error');
      debugPrintStack(stackTrace: stackTrace);
    }

    // Remote Config is independent of Crashlytics and must still initialize
    // when Crashlytics is unavailable. The Owner-managed API remains primary.
    try {
      await RemoteAppConfigService.initialize();
    } catch (error, stackTrace) {
      debugPrint('Cricket Guru Admin: Remote Config unavailable: $error');
      debugPrintStack(stackTrace: stackTrace);
    }

    unawaited(_sendHealthEvent('app_start', ''));
  }

  static Future<void> _sendHealthEvent(String eventType, String errorCode) async {
    await StreamSourceService.reportAppHealthEvent(
      eventType: eventType,
      errorCode: errorCode,
      appVersion: _appVersion,
    );
  }
}
