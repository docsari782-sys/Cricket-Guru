import 'dart:async';
// Dedicated Owner-only APK entrypoint; the public app uses lib/main.dart.
import 'package:flutter/material.dart';
import 'services/crash_reporting_service.dart';
import 'screens/admin_login_screen.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const CricfyAdminApp());
  // Optional telemetry must not delay the Admin login screen's first frame.
  unawaited(CrashReportingService.initialize());
}

class CricfyAdminApp extends StatelessWidget {
  const CricfyAdminApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'Cricket Guru Admin',
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF10141d),
        primaryColor: const Color(0xFFff6b00),
        useMaterial3: true,
      ),
      home: const AdminLoginScreen(),
    );
  }
}
