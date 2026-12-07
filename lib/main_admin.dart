// Dedicated Owner-only APK entrypoint; the public app uses lib/main.dart.
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';
import 'services/crash_reporting_service.dart';
import 'screens/admin_login_screen.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  // Firebase is mandatory for Admin authentication. Initialize it before any
  // service or screen can access FirebaseAuth. Never hide this failure behind
  // a later [core/no-app] exception from the login screen.
  try {
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp();
    }
  } catch (error, stackTrace) {
    debugPrint('Cricket Guru Admin Firebase initialization failed: $error');
    debugPrintStack(stackTrace: stackTrace);
    runApp(AdminFirebaseStartupError(error: error));
    return;
  }

  await CrashReportingService.initialize();
  runApp(const CricketGuruAdminApp());
}

class AdminFirebaseStartupError extends StatelessWidget {
  const AdminFirebaseStartupError({super.key, required this.error});

  final Object error;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      home: Scaffold(
        backgroundColor: const Color(0xFF10141d),
        body: SafeArea(
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.cloud_off, color: Color(0xFFff6b00), size: 48),
                  const SizedBox(height: 16),
                  const Text(
                    'Firebase চালু করা যায়নি',
                    style: TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold),
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 12),
                  const Text(
                    'Admin অ্যাপের Firebase configuration যাচাই করে আবার APK তৈরি করতে হবে।',
                    style: TextStyle(color: Colors.white70),
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 16),
                  SelectableText(
                    error.toString(),
                    style: const TextStyle(color: Colors.orangeAccent, fontSize: 12),
                    textAlign: TextAlign.center,
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class CricketGuruAdminApp extends StatelessWidget {
  const CricketGuruAdminApp({super.key});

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
