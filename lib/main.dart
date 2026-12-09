import 'dart:async';
import 'package:flutter/material.dart';
import 'screens/home_screen.dart';
import 'services/push_notification_service.dart';
import 'services/crash_reporting_service.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  // Keep remote channel logos and UI images bounded in memory. Flutter's
  // ImageCache uses LRU eviction when either limit is reached.
  final imageCache = PaintingBinding.instance.imageCache;
  imageCache.maximumSize = 80;
  imageCache.maximumSizeBytes = 32 * 1024 * 1024;

  // Show the login-free Viewer immediately. Optional Firebase, Crashlytics,
  // Remote Config and push setup must not block the first screen.
  runApp(const CricketGuruApp());
  unawaited(_initializeOptionalServices());
}

Future<void> _initializeOptionalServices() async {
  // Keep initialization ordered: CrashReportingService installs the global
  // error handlers before awaiting Firebase; push setup follows it.
  await CrashReportingService.initialize();
  await PushNotificationService.initialize();
}

class CricketGuruApp extends StatelessWidget {
  const CricketGuruApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'Cricket Guru',
      navigatorKey: cricketGuruNavigatorKey,
      scaffoldMessengerKey: cricketGuruMessengerKey,
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF10141d),
        primaryColor: const Color(0xFFff6b00),
        useMaterial3: true,
      ),
      home: const HomeScreen(),
    );
  }
}
