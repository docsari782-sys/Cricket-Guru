import 'package:flutter/material.dart';
import '../services/channel_service.dart';

class XtreamManagerScreen extends StatefulWidget {
  final String adminToken;

  const XtreamManagerScreen({super.key, required this.adminToken});

  @override
  State<XtreamManagerScreen> createState() => _XtreamManagerScreenState();
}

class _XtreamManagerScreenState extends State<XtreamManagerScreen> {
  final _serverController = TextEditingController();
  final _usernameController = TextEditingController();
  final _passwordController = TextEditingController();
  bool _loading = true;
  bool _saving = false;
  bool _testing = false;
  bool _configured = false;
  bool _showPassword = false;
  String _savedServerUrl = '';
  String? _selectedCategory;
  String _status = '';
  Map<String, dynamic>? _account;
  List<Map<String, dynamic>> _categories = [];
  List<Map<String, dynamic>> _streams = [];
  final Set<String> _selectedStreamIds = <String>{};

  @override
  void initState() {
    super.initState();
    _loadAccount();
  }

  @override
  void dispose() {
    _serverController.dispose();
    _usernameController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  Future<void> _loadAccount() async {
    setState(() => _loading = true);
    try {
      final result = await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/account',
      );
      if (!mounted) return;
      setState(() {
        _account = result;
        _configured = result['configured'] == true;
        _serverController.text = (result['server_url'] ?? '').toString();
        _savedServerUrl = _serverController.text.trim();
        _status = _configured
            ? 'Provider তথ্য সংরক্ষিত আছে। পরিবর্তন না করলে আবার Username ও Password দিতে হবে না।'
            : 'এখনো কোনো Xtream Provider যোগ করা হয়নি।';
      });
    } catch (error) {
      if (mounted) setState(() => _status = 'Could not load account: $error');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _saveAccount() async {
    final serverUrl = _serverController.text.trim();
    final username = _usernameController.text.trim();
    final password = _passwordController.text;
    if (!_configured &&
        (serverUrl.isEmpty || username.isEmpty || password.isEmpty)) {
      setState(() => _status = 'প্রথমবার Server URL, Username ও Password দিন।');
      return;
    }
    final serverChanged = serverUrl != _savedServerUrl;
    if (_configured && username.isEmpty && password.isEmpty && !serverChanged) {
      setState(() => _status = 'কোনো পরিবর্তন করা হয়নি। আগের সংরক্ষিত তথ্য দিয়েই সংযোগ পরীক্ষা করতে পারেন।');
      return;
    }
    setState(() { _saving = true; _status = ''; });
    try {
      final body = <String, dynamic>{
        if (serverUrl.isNotEmpty && (!_configured || serverChanged)) 'server_url': serverUrl,
        if (username.isNotEmpty) 'username': username,
        if (password.isNotEmpty) 'password': password,
      };
      final result = await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/account',
        method: 'PUT',
        body: body,
      );
      if (!mounted) return;
      _passwordController.clear();
      _usernameController.clear();
      _savedServerUrl = serverUrl.isNotEmpty ? serverUrl : _savedServerUrl;
      setState(() {
        _configured = result['configured'] == true;
        _status = 'Provider তথ্য সংরক্ষিত হয়েছে। এখন সংযোগ পরীক্ষা করুন।';
      });
      await _loadAccount();
    } catch (error) {
      if (mounted) setState(() => _status = 'Save failed: $error');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _testConnection() async {
    setState(() { _testing = true; _status = 'Connecting to provider…'; });
    try {
      final result = await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/test',
        method: 'POST',
      );
      if (!mounted) return;
      final expiry = (result['expires_at'] ?? 'Not supplied').toString();
      setState(() {
        _account = {...?_account, ...result};
        _status = 'Connected • ${result['status'] ?? 'Unknown'} • Expires: $expiry';
      });
      await _loadCategories();
    } catch (error) {
      if (mounted) setState(() => _status = 'Connection test failed: $error');
    } finally {
      if (mounted) setState(() => _testing = false);
    }
  }

  Future<void> _loadCategories() async {
    try {
      final result = await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/categories',
      );
      final rows = (result['categories'] as List? ?? const [])
          .whereType<Map>()
          .map((item) => Map<String, dynamic>.from(item))
          .toList();
      if (mounted) setState(() { _categories = rows; _streams = []; _selectedStreamIds.clear(); });
    } catch (error) {
      if (mounted) setState(() => _status = 'Category load failed: $error');
    }
  }

  Future<void> _loadStreams(String categoryId) async {
    setState(() { _selectedCategory = categoryId; _streams = []; _selectedStreamIds.clear(); _status = 'Loading channels…'; });
    try {
      final result = await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/streams?category_id=${Uri.encodeQueryComponent(categoryId)}',
      );
      final rows = (result['streams'] as List? ?? const [])
          .whereType<Map>()
          .map((item) => Map<String, dynamic>.from(item))
          .toList();
      if (!mounted) return;
      setState(() {
        _streams = rows;
        _selectedStreamIds.clear();
        _status = '${rows.length} provider channels loaded. Select the channels you want to import.';
      });
    } catch (error) {
      if (mounted) setState(() => _status = 'Channel list failed: $error');
    }
  }


  Future<void> _importSelected() async {
    final categoryId = _selectedCategory;
    if (categoryId == null || _selectedStreamIds.isEmpty) {
      setState(() => _status = 'আগে অন্তত একটি চ্যানেল নির্বাচন করুন।');
      return;
    }
    setState(() { _saving = true; _status = 'Importing selected channels…'; });
    try {
      final result = await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/import',
        method: 'POST',
        body: {
          'stream_ids': _selectedStreamIds.toList(),
          'category_id': categoryId,
          'country': 'International',
        },
      );
      if (!mounted) return;
      final count = (result['imported'] as num?)?.toInt() ?? 0;
      setState(() {
        _status = '$count channels imported into the Cricket Guru server directory.';
        _selectedStreamIds.clear();
      });
    } catch (error) {
      if (mounted) setState(() => _status = 'Channel import failed: $error');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _removeAccount() async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('এই Provider অ্যাকাউন্ট মুছে ফেলবেন?'),
        content: const Text('Provider-এর সংরক্ষিত তথ্য Cricket Guru সার্ভার থেকে মুছে যাবে।'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('বাতিল')),
          TextButton(onPressed: () => Navigator.pop(context, true), child: const Text('মুছে ফেলুন')),
        ],
      ),
    );
    if (confirm != true) return;
    try {
      await ChannelService.xtreamRequest(
        token: widget.adminToken,
        path: '/account',
        method: 'DELETE',
      );
      if (!mounted) return;
      setState(() {
        _configured = false;
        _account = null;
        _categories = [];
        _streams = [];
        _selectedCategory = null;
        _serverController.clear();
        _usernameController.clear();
        _passwordController.clear();
        _status = 'Provider account removed.';
      });
    } catch (error) {
      if (mounted) setState(() => _status = 'মুছে ফেলুন failed: $error');
    }
  }

  Widget _field(TextEditingController controller, String label, {bool password = false}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: TextField(
        controller: controller,
        obscureText: password && !_showPassword,
        autocorrect: false,
        enableSuggestions: !password,
        style: const TextStyle(color: Colors.white),
        decoration: InputDecoration(
          labelText: label,
          labelStyle: const TextStyle(color: Colors.white60),
          suffixIcon: password
              ? IconButton(
                  onPressed: () => setState(() => _showPassword = !_showPassword),
                  icon: Icon(_showPassword ? Icons.visibility_off : Icons.visibility),
                )
              : null,
          border: const OutlineInputBorder(),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final secure = _account?['transport_security'] == 'encrypted';
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Xtream সংযোগ', style: TextStyle(color: Colors.white)),
        actions: [
          if (_configured)
            IconButton(
              tooltip: 'মুছে ফেলুন provider',
              onPressed: _saving ? null : _removeAccount,
              icon: const Icon(Icons.delete_outline),
            ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(16),
              children: [
                const Text('Provider সংযোগ',
                    style: TextStyle(color: Colors.orangeAccent, fontSize: 18, fontWeight: FontWeight.bold)),
                const SizedBox(height: 6),
                const Text('Provider-এর Server URL, Username ও Password দিন। এরপর সংযোগ পরীক্ষা করে চ্যানেল আনুন।',
                    style: TextStyle(color: Colors.white60, fontSize: 12)),
                const SizedBox(height: 14),
                _field(_serverController, _configured ? 'Server URL (আগেরটি রাখা আছে)' : 'Server URL *'),
                _field(_usernameController, _configured ? 'নতুন Username (ঐচ্ছিক)' : 'Provider Username *'),
                _field(_passwordController, _configured ? 'নতুন Password (ঐচ্ছিক)' : 'Provider Password *', password: true),
                SizedBox(
                  height: 46,
                  child: ElevatedButton.icon(
                    onPressed: _saving ? null : _saveAccount,
                    icon: const Icon(Icons.lock),
                    label: Text(_saving ? 'Saving…' : 'Provider তথ্য সংরক্ষণ করুন'),
                  ),
                ),
                const SizedBox(height: 10),
                OutlinedButton.icon(
                  onPressed: !_configured || _testing ? null : _testConnection,
                  icon: const Icon(Icons.wifi_tethering),
                  label: Text(_testing ? 'Testing…' : 'সংযোগ পরীক্ষা ও চ্যানেল আনুন'),
                ),
                if (_configured && !secure)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: Text('সতর্কতা: এই Provider HTTP ব্যবহার করছে। এতে তথ্য এনক্রিপ্ট না হয়ে যেতে পারে। HTTPS ব্যবহার করুন।',
                        style: TextStyle(color: Colors.orangeAccent, fontSize: 12)),
                  ),
                if (_status.isNotEmpty)
                  Container(
                    margin: const EdgeInsets.only(top: 12, bottom: 12),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFF1c222d),
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Text(_status, style: const TextStyle(color: Colors.white70, fontSize: 12)),
                  ),
                if (_categories.isNotEmpty) ...[
                  const Divider(color: Colors.white24, height: 28),
                  const Text('লাইভ টিভির বিভাগ',
                      style: TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  for (final category in _categories)
                    ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text((category['category_name'] ?? '').toString(),
                          style: const TextStyle(color: Colors.white)),
                      trailing: const Icon(Icons.chevron_right, color: Colors.white54),
                      selected: _selectedCategory == category['category_id']?.toString(),
                      onTap: () => _loadStreams(category['category_id'].toString()),
                    ),
                ],
                if (_streams.isNotEmpty) ...[
                  const Divider(color: Colors.white24, height: 28),
                  const Text('Provider-এর চ্যানেল',
                      style: TextStyle(color: Colors.orangeAccent, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  Align(
                    alignment: Alignment.centerRight,
                    child: ElevatedButton.icon(
                      onPressed: _saving || _selectedStreamIds.isEmpty ? null : _importSelected,
                      icon: const Icon(Icons.download),
                      label: Text(_saving ? 'Importing…' : 'Import selected (${_selectedStreamIds.length})'),
                    ),
                  ),
                  for (final stream in _streams)
                    Builder(builder: (context) {
                      final id = (stream['stream_id'] ?? '').toString();
                      return CheckboxListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        value: _selectedStreamIds.contains(id),
                        onChanged: _saving || id.isEmpty ? null : (selected) => setState(() {
                          if (selected == true) { _selectedStreamIds.add(id); }
                          else { _selectedStreamIds.remove(id); }
                        }),
                        secondary: const Icon(Icons.live_tv, color: Colors.orangeAccent),
                        title: Text((stream['name'] ?? '').toString(),
                            style: const TextStyle(color: Colors.white)),
                        subtitle: Text('ID: $id • ${stream['stream_type']}',
                            style: const TextStyle(color: Colors.white38, fontSize: 11)),
                      );
                    }),
                ],
                const SizedBox(height: 12),
                const Text('নির্বাচিত Xtream চ্যানেল সার্ভারের চ্যানেল তালিকায় যোগ হবে। Viewer-এ চালানোর সময় Provider-এর গোপন তথ্য প্রকাশ করা হবে না।',
                    style: TextStyle(color: Colors.white38, fontSize: 11)),
              ],
            ),
    );
  }
}
