// Dedicated Owner-only APK entrypoint; the public app uses lib/main.dart.
import 'package:flutter/material.dart';
import 'screens/admin_login_screen.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // Admin sign-in is handled by the Cricket Guru API using username/password.
  // No Firebase client authentication or user-supplied token is required.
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
