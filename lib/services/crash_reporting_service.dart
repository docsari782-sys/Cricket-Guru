import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_crashlytics/firebase_crashlytics.dart';
import 'package:flutter/foundation.dart';

import 'remote_app_config_service.dart';
import 'stream_source_service.dart';

/// Captures fatal Flutter errors in Firebase Crashlytics and sends only
/// coarse, privacy-safe error categories to the CRICFY server.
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

    try {
      if (Firebase.apps.isEmpty) await Firebase.initializeApp();
      final crashlytics = FirebaseCrashlytics.instance;
      await crashlytics.setCrashlyticsCollectionEnabled(true);
      _crashlytics = crashlytics;
      await RemoteAppConfigService.initialize();
    } catch (error) {
      // Firebase is optional until its Android app config is provided.
      debugPrint('CRICFY Crashlytics unavailable: $error');
    }

    unawaited(_sendHealthEvent('app_start', ''));
  }

  static Future<void> _sendHealthEvent(String eventType, String errorCode) async {
    try {
      final uri = Uri.parse(
        '${StreamSourceService.apiBaseUrl}/v1/app-health/events',
      );
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 3);
      try {
        final request = await client.postUrl(uri).timeout(const Duration(seconds: 4));
        request.headers.contentType = ContentType.json;
        request.headers.set(HttpHeaders.acceptHeader, 'application/json');
        request.write(jsonEncode({
          'event_type': eventType,
          'error_code': errorCode,
          'app_version': _appVersion,
        }));
        final response = await request.close().timeout(const Duration(seconds: 5));
        await response.drain<void>();
      } finally {
        client.close(force: true);
      }
    } catch (_) {
      // Diagnostics are best-effort and must not affect app availability.
    }
  }
}
