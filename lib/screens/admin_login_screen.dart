import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';
import 'admin_panel.dart';

class AdminLoginScreen extends StatefulWidget {
  const AdminLoginScreen({super.key});

  @override
  State<AdminLoginScreen> createState() => _AdminLoginScreenState();
}

class _AdminLoginScreenState extends State<AdminLoginScreen> {
  final TextEditingController _emailController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final TextEditingController _tokenController = TextEditingController();
  bool _busy = false;
  bool _obscurePassword = true;
  bool _obscureToken = true;
  String? _error;

  @override
  void dispose() {
    _emailController.dispose();
    _passwordController.dispose();
    _tokenController.dispose();
    super.dispose();
  }

  Future<void> _login() async {
    final email = _emailController.text.trim();
    final password = _passwordController.text;
    final token = _tokenController.text.trim();

    if (email.isEmpty || password.isEmpty || token.isEmpty || _busy) {
      setState(() => _error = 'Firebase Email, Password এবং Owner Access Token—তিনটিই দিন।');
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });

    var firebaseSignedIn = false;
    try {
      // First factor: Firebase Email/Password authentication.
      await FirebaseAuth.instance.signInWithEmailAndPassword(
        email: email,
        password: password,
      );
      firebaseSignedIn = true;

      // Second factor: server-side Owner credential verification.
      // Firebase sign-in alone never grants access to the Admin Panel.
      await StreamSourceService.fetchSecurityStatus(adminToken: token);

      if (!mounted) return;
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(
          builder: (_) => AdminPanelScreen(adminToken: token),
        ),
      );
    } on FirebaseAuthException catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = switch (error.code) {
          'invalid-email' => 'সঠিক Email Address দিন।',
          'user-disabled' => 'এই Firebase Admin account নিষ্ক্রিয়।',
          'user-not-found' || 'wrong-password' || 'invalid-credential' =>
            'Firebase Email অথবা Password সঠিক নয়।',
          'too-many-requests' => 'অনেকবার চেষ্টা হয়েছে। কিছুক্ষণ পরে আবার চেষ্টা করুন।',
          'network-request-failed' => 'ইন্টারনেট সংযোগ পরীক্ষা করুন।',
          _ => 'Firebase Login ব্যর্থ হয়েছে। Account ও Firebase configuration পরীক্ষা করুন।',
        };
      });
    } catch (error) {
      if (firebaseSignedIn) {
        try {
          await FirebaseAuth.instance.signOut();
        } catch (_) {
          // Never keep a partial login after Owner verification fails.
        }
      }
      if (!mounted) return;
      setState(() {
        _busy = false;
        final diagnostic = error
            .toString()
            .replaceFirst('Exception: ', '')
            .replaceAll('\n', ' ')
            .replaceAll('\r', ' ')
            .trim();
        final safeDiagnostic = diagnostic.isEmpty
            ? 'অজানা সার্ভার সমস্যা'
            : diagnostic.length > 180
                ? diagnostic.substring(0, 180)
                : diagnostic;
        _error = 'Owner যাচাই ব্যর্থ: $safeDiagnostic';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Cricket Guru • Admin Login',
            style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold)),
      ),
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: Container(
              padding: const EdgeInsets.all(22),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: Colors.amber.withOpacity(0.35)),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.admin_panel_settings,
                      color: Colors.amber, size: 54),
                  const SizedBox(height: 14),
                  const Text('Owner Authentication',
                      style: TextStyle(color: Colors.white, fontSize: 20,
                          fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  const Text(
                    'প্রথমে Firebase Admin account, এরপর Server Owner Token যাচাই হবে। দুই ধাপ সফল হলেই Main Admin Panel খুলবে।',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.white60, fontSize: 12),
                  ),
                  const SizedBox(height: 20),
                  _buildField(
                    controller: _emailController,
                    label: 'Firebase Admin Email',
                    icon: Icons.email_outlined,
                    keyboardType: TextInputType.emailAddress,
                  ),
                  const SizedBox(height: 12),
                  _buildField(
                    controller: _passwordController,
                    label: 'Firebase Password',
                    icon: Icons.lock_outline,
                    obscureText: _obscurePassword,
                    suffix: IconButton(
                      onPressed: () => setState(() => _obscurePassword = !_obscurePassword),
                      icon: Icon(_obscurePassword ? Icons.visibility : Icons.visibility_off,
                          color: Colors.white54),
                    ),
                  ),
                  const SizedBox(height: 12),
                  _buildField(
                    controller: _tokenController,
                    label: 'Owner Access Token',
                    icon: Icons.key,
                    obscureText: _obscureToken,
                    suffix: IconButton(
                      onPressed: () => setState(() => _obscureToken = !_obscureToken),
                      icon: Icon(_obscureToken ? Icons.visibility : Icons.visibility_off,
                          color: Colors.white54),
                    ),
                    onSubmitted: (_) => _login(),
                  ),
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(_error!, textAlign: TextAlign.center,
                        style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                  ],
                  const SizedBox(height: 18),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _busy ? null : _login,
                      icon: _busy
                          ? const SizedBox(width: 18, height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2,
                                  color: Colors.black))
                          : const Icon(Icons.login, color: Colors.black),
                      label: Text(_busy ? 'Verifying...' : 'Login to Admin Panel',
                          style: const TextStyle(color: Colors.black,
                              fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 14),
                      ),
                    ),
                  ),
                  const SizedBox(height: 10),
                  const Text('Password ও Token এই ডিভাইসে স্থায়ীভাবে সংরক্ষণ করা হয় না।',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.white38, fontSize: 10)),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildField({
    required TextEditingController controller,
    required String label,
    required IconData icon,
    TextInputType? keyboardType,
    bool obscureText = false,
    Widget? suffix,
    ValueChanged<String>? onSubmitted,
  }) {
    return TextField(
      controller: controller,
      obscureText: obscureText,
      enabled: !_busy,
      keyboardType: keyboardType,
      autocorrect: false,
      enableSuggestions: false,
      style: const TextStyle(color: Colors.white),
      onSubmitted: onSubmitted,
      decoration: InputDecoration(
        labelText: label,
        labelStyle: const TextStyle(color: Colors.white60),
        prefixIcon: Icon(icon, color: Colors.amber),
        suffixIcon: suffix,
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: const BorderSide(color: Colors.white24),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: const BorderSide(color: Colors.amber),
        ),
      ),
    );
  }
}
