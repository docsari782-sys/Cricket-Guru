import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';
import 'admin_panel.dart';

class AdminLoginScreen extends StatefulWidget {
  const AdminLoginScreen({super.key});

  @override
  State<AdminLoginScreen> createState() => _AdminLoginScreenState();
}

class _AdminLoginScreenState extends State<AdminLoginScreen> {
  final TextEditingController _usernameController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  bool _busy = false;
  bool _obscureপাসওয়ার্ড = true;
  String? _error;

  @override
  void dispose() {
    _usernameController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  Future<void> _login() async {
    final username = _usernameController.text.trim();
    final password = _passwordController.text;

    if (username.isEmpty || password.isEmpty || _busy) {
      setState(() => _error = 'ইউজারনেম এবং পাসওয়ার্ড দিন।');
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });

    try {
      final adminSession = await StreamSourceService.loginAdmin(
        username: username,
        password: password,
      );
      await StreamSourceService.fetchSecurityStatus(adminToken: adminSession);

      if (!mounted) return;
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(
          builder: (_) => AdminPanelScreen(adminToken: adminSession),
        ),
      );
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        final diagnostic = error.toString().replaceFirst('Exception: ', '').trim();
        _error = diagnostic.isEmpty ? 'Login ব্যর্থ হয়েছে।' : diagnostic;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Cricket Guru • অ্যাডমিন লগইন',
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
                  const Text('অ্যাডমিন পরিচয় যাচাই',
                      style: TextStyle(color: Colors.white, fontSize: 20,
                          fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  const Text(
                    'আপনার অ্যাডমিন ইউজারনেম ও পাসওয়ার্ড দিয়ে প্রবেশ করুন।',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.white60, fontSize: 12),
                  ),
                  const SizedBox(height: 20),
                  _buildField(
                    controller: _usernameController,
                    label: 'ইউজারনেম',
                    icon: Icons.person_outline,
                  ),
                  const SizedBox(height: 12),
                  _buildField(
                    controller: _passwordController,
                    label: 'পাসওয়ার্ড',
                    icon: Icons.lock_outline,
                    obscureText: _obscureপাসওয়ার্ড,
                    suffix: IconButton(
                      onPressed: () => setState(() => _obscureপাসওয়ার্ড = !_obscureপাসওয়ার্ড),
                      icon: Icon(_obscureপাসওয়ার্ড ? Icons.visibility : Icons.visibility_off,
                          color: Colors.white54),
                    ),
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
                      label: Text(_busy ? 'যাচাই হচ্ছে...' : 'অ্যাডমিন প্যানেলে প্রবেশ',
                          style: const TextStyle(color: Colors.black,
                              fontWeight: FontWeight.bold)),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 14),
                      ),
                    ),
                  ),
                  const SizedBox(height: 10),
                  const Text('পাসওয়ার্ড ও Token এই ডিভাইসে স্থায়ীভাবে সংরক্ষণ করা হয় না।',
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
