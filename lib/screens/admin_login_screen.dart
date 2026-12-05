import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';
import 'admin_panel.dart';

class AdminLoginScreen extends StatefulWidget {
  const AdminLoginScreen({super.key});

  @override
  State<AdminLoginScreen> createState() => _AdminLoginScreenState();
}

class _AdminLoginScreenState extends State<AdminLoginScreen> {
  final TextEditingController _tokenController = TextEditingController();
  bool _busy = false;
  bool _obscureToken = true;
  String? _error;

  @override
  void dispose() {
    _tokenController.dispose();
    super.dispose();
  }

  Future<void> _login() async {
    final token = _tokenController.text.trim();
    if (token.isEmpty || _busy) {
      setState(() => _error = 'Owner access token দিন।');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      // Security status uses Owner authentication without the privileged-operation
      // lock gate, so the Owner can still sign in and deactivate Emergency Lock.
      // The token remains in memory for this app session only.
      await StreamSourceService.fetchSecurityStatus(adminToken: token);
      if (!mounted) return;
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(
          builder: (_) => AdminPanelScreen(adminToken: token),
        ),
      );
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = 'Login failed. Server connection অথবা Owner token যাচাই করুন।';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('CRICFY TV • Owner Login',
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
                    'শুধুমাত্র অনুমোদিত Owner-এর জন্য। Login সফল হলে Main Admin Panel খুলবে।',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.white60, fontSize: 12),
                  ),
                  const SizedBox(height: 20),
                  TextField(
                    controller: _tokenController,
                    obscureText: _obscureToken,
                    enabled: !_busy,
                    style: const TextStyle(color: Colors.white),
                    decoration: InputDecoration(
                      labelText: 'Owner Access Token',
                      labelStyle: const TextStyle(color: Colors.white60),
                      prefixIcon: const Icon(Icons.key, color: Colors.amber),
                      suffixIcon: IconButton(
                        onPressed: () => setState(() => _obscureToken = !_obscureToken),
                        icon: Icon(_obscureToken ? Icons.visibility : Icons.visibility_off,
                            color: Colors.white54),
                      ),
                      enabledBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: Colors.white24),
                      ),
                      focusedBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: Colors.amber),
                      ),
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
                  const Text('Token এই ডিভাইসে স্থায়ীভাবে সংরক্ষণ করা হয় না।',
                      style: TextStyle(color: Colors.white38, fontSize: 10)),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
