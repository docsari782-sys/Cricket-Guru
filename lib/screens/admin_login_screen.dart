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
  final TextEditingController _otpController = TextEditingController();
  bool _busy = false;
  bool _obscurePassword = true;
  bool _otpSent = false;
  String? _emailHint;
  String? _error;

  @override
  void dispose() {
    _emailController.dispose();
    _passwordController.dispose();
    _otpController.dispose();
    super.dispose();
  }

  Future<void> _requestOtp() async {
    final email = _emailController.text.trim();
    final password = _passwordController.text;
    if (email.isEmpty || password.isEmpty || _busy) {
      setState(() => _error = 'Firebase Email ও Password দিন।');
      return;
    }
    setState(() { _busy = true; _error = null; });
    var signedInHere = false;
    try {
      if (FirebaseAuth.instance.currentUser != null) {
        await FirebaseAuth.instance.signOut();
      }
      await FirebaseAuth.instance.signInWithEmailAndPassword(
        email: email, password: password,
      );
      signedInHere = true;
      final result = await StreamSourceService.requestOwnerEmailOtp();
      if (!mounted) return;
      setState(() {
        _otpSent = true;
        _emailHint = result['email_hint'] as String?;
        _busy = false;
      });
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
          _ => 'Firebase Login ব্যর্থ হয়েছে।',
        };
      });
    } catch (error) {
      if (signedInHere) {
        try { await FirebaseAuth.instance.signOut(); } catch (_) {}
      }
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error.toString().replaceFirst('Exception: ', '');
      });
    }
  }

  Future<void> _verifyOtp() async {
    final code = _otpController.text.trim();
    if (!RegExp(r'^\d{6}.hasMatch(code) || _busy) {
      setState(() => _error = 'ইমেইলে পাঠানো ৬ সংখ্যার OTP দিন।');
      return;
    }
    setState(() { _busy = true; _error = null; });
    try {
      final session = await StreamSourceService.verifyOwnerEmailOtp(code);
      await StreamSourceService.fetchSecurityStatus(adminToken: session);
      if (!mounted) return;
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(builder: (_) => AdminPanelScreen(adminToken: session)),
      );
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error.toString().replaceFirst('Exception: ', '');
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
                  const Icon(Icons.admin_panel_settings, color: Colors.amber, size: 54),
                  const SizedBox(height: 14),
                  const Text('Owner Authentication',
                      style: TextStyle(color: Colors.white, fontSize: 20,
                          fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  Text(
                    _otpSent
                        ? 'Owner ইমেইলে পাঠানো OTP দিয়ে যাচাই সম্পন্ন করুন।'
                        : 'Firebase Admin account দিয়ে প্রবেশ করুন। এরপর Owner ইমেইলে OTP পাঠানো হবে।',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: Colors.white60, fontSize: 12),
                  ),
                  const SizedBox(height: 20),
                  if (!_otpSent) ...[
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
                  ] else ...[
                    if (_emailHint != null)
                      Text('OTP পাঠানো হয়েছে: $_emailHint',
                          style: const TextStyle(color: Colors.white70, fontSize: 12)),
                    const SizedBox(height: 12),
                    _buildField(
                      controller: _otpController,
                      label: '6-digit Email OTP',
                      icon: Icons.mark_email_read_outlined,
                      keyboardType: TextInputType.number,
                      onSubmitted: (_) => _verifyOtp(),
                    ),
                  ],
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(_error!, textAlign: TextAlign.center,
                        style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                  ],
                  const SizedBox(height: 18),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _busy ? null : (_otpSent ? _verifyOtp : _requestOtp),
                      icon: _busy
                          ? const SizedBox(width: 18, height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black))
                          : Icon(_otpSent ? Icons.verified_user : Icons.mark_email_unread,
                              color: Colors.black),
                      label: Text(
                        _busy ? 'Verifying...' : (_otpSent ? 'Verify OTP & Login' : 'Send Owner Email OTP'),
                        style: const TextStyle(color: Colors.black, fontWeight: FontWeight.bold),
                      ),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 14),
                      ),
                    ),
                  ),
                  if (_otpSent) ...[
                    const SizedBox(height: 8),
                    TextButton(
                      onPressed: _busy ? null : () {
                        setState(() { _otpSent = false; _otpController.clear(); _error = null; });
                        _requestOtp();
                      },
                      child: const Text('Send OTP again', style: TextStyle(color: Colors.amber)),
                    ),
                  ],
                  const SizedBox(height: 8),
                  const Text('OTP ৫ মিনিট কার্যকর থাকবে এবং একবারই ব্যবহার করা যাবে।',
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
).hasMatch(code) || _busy) {
      setState(() => _error = 'ইমেইলে পাঠানো ৬ সংখ্যার OTP দিন।');
      return;
    }
    setState(() { _busy = true; _error = null; });
    try {
      final session = await StreamSourceService.verifyOwnerEmailOtp(code);
      await StreamSourceService.fetchSecurityStatus(adminToken: session);
      if (!mounted) return;
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(builder: (_) => AdminPanelScreen(adminToken: session)),
      );
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error.toString().replaceFirst('Exception: ', '');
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
                  const Icon(Icons.admin_panel_settings, color: Colors.amber, size: 54),
                  const SizedBox(height: 14),
                  const Text('Owner Authentication',
                      style: TextStyle(color: Colors.white, fontSize: 20,
                          fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  Text(
                    _otpSent
                        ? 'Owner ইমেইলে পাঠানো OTP দিয়ে যাচাই সম্পন্ন করুন।'
                        : 'Firebase Admin account দিয়ে প্রবেশ করুন। এরপর Owner ইমেইলে OTP পাঠানো হবে।',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: Colors.white60, fontSize: 12),
                  ),
                  const SizedBox(height: 20),
                  if (!_otpSent) ...[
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
                  ] else ...[
                    if (_emailHint != null)
                      Text('OTP পাঠানো হয়েছে: $_emailHint',
                          style: const TextStyle(color: Colors.white70, fontSize: 12)),
                    const SizedBox(height: 12),
                    _buildField(
                      controller: _otpController,
                      label: '6-digit Email OTP',
                      icon: Icons.mark_email_read_outlined,
                      keyboardType: TextInputType.number,
                      onSubmitted: (_) => _verifyOtp(),
                    ),
                  ],
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(_error!, textAlign: TextAlign.center,
                        style: const TextStyle(color: Colors.redAccent, fontSize: 12)),
                  ],
                  const SizedBox(height: 18),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: _busy ? null : (_otpSent ? _verifyOtp : _requestOtp),
                      icon: _busy
                          ? const SizedBox(width: 18, height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black))
                          : Icon(_otpSent ? Icons.verified_user : Icons.mark_email_unread,
                              color: Colors.black),
                      label: Text(
                        _busy ? 'Verifying...' : (_otpSent ? 'Verify OTP & Login' : 'Send Owner Email OTP'),
                        style: const TextStyle(color: Colors.black, fontWeight: FontWeight.bold),
                      ),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.amber,
                        padding: const EdgeInsets.symmetric(vertical: 14),
                      ),
                    ),
                  ),
                  if (_otpSent) ...[
                    const SizedBox(height: 8),
                    TextButton(
                      onPressed: _busy ? null : () {
                        setState(() { _otpSent = false; _otpController.clear(); _error = null; });
                        _requestOtp();
                      },
                      child: const Text('Send OTP again', style: TextStyle(color: Colors.amber)),
                    ),
                  ],
                  const SizedBox(height: 8),
                  const Text('OTP ৫ মিনিট কার্যকর থাকবে এবং একবারই ব্যবহার করা যাবে।',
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
