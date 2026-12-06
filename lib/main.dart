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

  runApp(const CricfyApp());
  // Show the first Flutter frame before optional Firebase/network setup.
  // Keep Firebase initialization sequential to avoid duplicate default-app races.
  unawaited(CrashReportingService.initialize().then((_) =>
      PushNotificationService.initialize()));
}

class CricfyApp extends StatelessWidget {
  const CricfyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'Cricket Guru',
      navigatorKey: cricfyNavigatorKey,
      scaffoldMessengerKey: cricfyMessengerKey,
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