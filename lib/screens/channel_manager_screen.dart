import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

class ChannelManagerScreen extends StatefulWidget {
  const ChannelManagerScreen({super.key});

  @override
  State<ChannelManagerScreen> createState() => _ChannelManagerScreenState();
}

class _ChannelManagerScreenState extends State<ChannelManagerScreen> {
  static const _storageKey = 'cricfy_tv_channels_v1';
  final List<Map<String, String>> _channels = [];
  bool _loading = true;

  final _nameController = TextEditingController();
  final _categoryController = TextEditingController();
  final _logoController = TextEditingController();
  final _urlController = TextEditingController();
  final _playlistController = TextEditingController();

  @override
  void initState() {
    super.initState();
    _loadChannels();
  }

  @override
  void dispose() {
    _nameController.dispose();
    _categoryController.dispose();
    _logoController.dispose();
    _urlController.dispose();
    _playlistController.dispose();
    super.dispose();
  }

  Future<void> _loadChannels() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_storageKey);
    if (raw != null) {
      final decoded = jsonDecode(raw) as List<dynamic>;
      _channels.addAll(decoded.map((e) => Map<String, String>.from(e as Map)));
    }
    if (mounted) setState(() => _loading = false);
  }

  Future<void> _saveChannels() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_storageKey, jsonEncode(_channels));
  }

  Future<void> _showChannelForm({int? editIndex}) async {
    final old = editIndex == null ? null : _channels[editIndex];
    _nameController.text = old?['name'] ?? '';
    _categoryController.text = old?['category'] ?? 'Sports';
    _logoController.text = old?['logo'] ?? '';
    _urlController.text = old?['url'] ?? '';

    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: Text(old == null ? 'Add Channel' : 'Edit Channel',
            style: const TextStyle(color: Colors.white)),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              _field(_nameController, 'Channel name *'),
              _field(_categoryController, 'Category (Sports, News, Movies...)'),
              _field(_logoController, 'Logo image URL (optional)'),
              _field(_urlController, 'Stream URL (M3U8 / MPD / URL) *'),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, false),
            child: const Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () {
              if (_nameController.text.trim().isEmpty ||
                  _urlController.text.trim().isEmpty) return;
              Navigator.pop(dialogContext, true);
            },
            child: const Text('Save Channel'),
          ),
        ],
      ),
    );

    if (result == true) {
      final channel = <String, String>{
        'name': _nameController.text.trim(),
        'category': _categoryController.text.trim().isEmpty
            ? 'Other' : _categoryController.text.trim(),
        'logo': _logoController.text.trim(),
        'url': _urlController.text.trim(),
      };
      setState(() {
        if (editIndex == null) {
          _channels.add(channel);
        } else {
          _channels[editIndex] = channel;
        }
      });
      await _saveChannels();
    }
  }

  Widget _field(TextEditingController controller, String label) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: TextField(
        controller: controller,
        style: const TextStyle(color: Colors.white),
        decoration: InputDecoration(
          labelText: label,
          labelStyle: const TextStyle(color: Colors.white60),
          enabledBorder: const OutlineInputBorder(
              borderSide: BorderSide(color: Colors.white24)),
          focusedBorder: const OutlineInputBorder(
              borderSide: BorderSide(color: Color(0xFFff6b00))),
        ),
      ),
    );
  }

  Future<void> _importM3u() async {
    _playlistController.clear();
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Import M3U Playlist',
            style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: double.maxFinite,
          child: TextField(
            controller: _playlistController,
            maxLines: 10,
            style: const TextStyle(color: Colors.white, fontSize: 12),
            decoration: const InputDecoration(
              hintText: 'Paste your authorized M3U playlist here',
              hintStyle: TextStyle(color: Colors.white38),
              border: OutlineInputBorder(),
            ),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, false),
            child: const Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () => Navigator.pop(dialogContext, true),
            child: const Text('Import'),
          ),
        ],
      ),
    );

    if (result != true) return;
    final lines = _playlistController.text.split(RegExp(r'\r?\n'));
    String? name;
    String category = 'Other';
    final imported = <Map<String, String>>[];

    for (final rawLine in lines) {
      final line = rawLine.trim();
      if (line.startsWith('#EXTINF')) {
        final comma = line.lastIndexOf(',');
        name = comma >= 0 ? line.substring(comma + 1).trim() : 'Unnamed Channel';
        final group = RegExp(r'group-title="([^"]*)"').firstMatch(line);
        category = group?.group(1) ?? 'Other';
      } else if (line.isNotEmpty && !line.startsWith('#') &&
          (line.startsWith('http://') || line.startsWith('https://'))) {
        imported.add({
          'name': (name == null || name!.isEmpty) ? 'Unnamed Channel' : name!,
          'category': category,
          'logo': '',
          'url': line,
        });
        name = null;
        category = 'Other';
      }
    }

    if (imported.isEmpty) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('No valid M3U channels found.')),
        );
      }
      return;
    }
    setState(() => _channels.addAll(imported));
    await _saveChannels();
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('${imported.length} channels imported.')),
      );
    }
  }

  Future<void> _deleteChannel(int index) async {
    setState(() => _channels.removeAt(index));
    await _saveChannels();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        title: const Text('Channel Manager',
            style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
      ),
      floatingActionButton: FloatingActionButton.extended(
        backgroundColor: const Color(0xFFff6b00),
        onPressed: () => _showChannelForm(),
        icon: const Icon(Icons.add),
        label: const Text('Add Channel'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : Column(
              children: [
                Container(
                  width: double.infinity,
                  margin: const EdgeInsets.all(12),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFF1c222d),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: Colors.white12),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('${_channels.length} channels added',
                          style: const TextStyle(color: Colors.white,
                              fontWeight: FontWeight.bold)),
                      const SizedBox(height: 5),
                      const Text(
                        'Add channels one by one or import an M3U playlist.',
                        style: TextStyle(color: Colors.white60, fontSize: 12)),
                      const SizedBox(height: 10),
                      OutlinedButton.icon(
                        onPressed: _importM3u,
                        icon: const Icon(Icons.playlist_add),
                        label: const Text('Import M3U Playlist'),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  child: _channels.isEmpty
                      ? const Center(
                          child: Text('No channels added yet.',
                              style: TextStyle(color: Colors.white54)))
                      : ListView.builder(
                          itemCount: _channels.length,
                          itemBuilder: (context, index) {
                            final channel = _channels[index];
                            return Card(
                              color: const Color(0xFF1c222d),
                              margin: const EdgeInsets.symmetric(
                                  horizontal: 12, vertical: 4),
                              child: ListTile(
                                leading: const Icon(Icons.live_tv,
                                    color: Color(0xFFff6b00)),
                                title: Text(channel['name'] ?? '',
                                    style: const TextStyle(color: Colors.white)),
                                subtitle: Text(
                                  '${channel['category']} • ${channel['url']}',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(color: Colors.white54)),
                                trailing: PopupMenuButton<String>(
                                  onSelected: (value) {
                                    if (value == 'edit') {
                                      _showChannelForm(editIndex: index);
                                    } else if (value == 'delete') {
                                      _deleteChannel(index);
                                    }
                                  },
                                  itemBuilder: (_) => const [
                                    PopupMenuItem(value: 'edit', child: Text('Edit')),
                                    PopupMenuItem(value: 'delete', child: Text('Delete')),
                                  ],
                                ),
                              ),
                            );
                          },
                        ),
                ),
              ],
            ),
    );
  }
}
