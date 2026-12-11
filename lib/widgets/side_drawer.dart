import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:share_plus/share_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

class SideDrawer extends StatelessWidget {
  final ValueChanged<String> onSelectSport;
  final VoidCallback onOpenChannels;
  final VoidCallback onOpenFloatingPlayer;
  final VoidCallback onOpenMultiScreen;
  final String telegramUrl;
  final String contactEmail;
  final String updateUrl;
  final String copyrightText;

  const SideDrawer({
    super.key,
    required this.onSelectSport,
    required this.onOpenChannels,
    required this.onOpenFloatingPlayer,
    required this.onOpenMultiScreen,
    this.telegramUrl = '',
    this.contactEmail = '',
    this.updateUrl = '',
    this.copyrightText = '',
  });

  static const Color _background = Color(0xFF10141D);
  static const Color _panel = Color(0xFF1C222D);
  static const Color _orange = Color(0xFFFF6B00);

  Future<void> _openConfiguredLink(BuildContext context, String value) async {
    final uri = Uri.tryParse(value.trim());
    if (uri == null || !{'https', 'http'}.contains(uri.scheme) || uri.host.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('This link has not been configured yet.')),
      );
      return;
    }
    final opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!opened && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Could not open this link.')),
      );
    }
  }

  Future<void> _contactByEmail(BuildContext context) async {
    final email = contactEmail.trim();
    if (email.isEmpty || !RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Contact email has not been configured yet.')),
      );
      return;
    }
    final uri = Uri(scheme: 'mailto', path: email, queryParameters: {'subject': 'Cricket Guru Support'});
    final opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!opened && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('No email app is available on this device.')),
      );
    }
  }

  Future<void> _shareApp(BuildContext context) async {
    final message = updateUrl.trim().isEmpty
        ? 'Cricket Guru — Live sports information and channels.'
        : 'Cricket Guru — Live sports information and channels.\\n$updateUrl';
    try {
      await Share.share(message, subject: 'Cricket Guru');
    } catch (_) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Sharing is not available on this device.')),
        );
      }
    }
  }

  Future<void> _chooseQuality(BuildContext context) async {
    const key = 'cricket_guru_preferred_quality_v1';
    final prefs = await SharedPreferences.getInstance();
    if (!context.mounted) return;
    final current = prefs.getString(key) ?? 'Auto';
    final selected = await showDialog<String>(
      context: context,
      builder: (dialogContext) => SimpleDialog(
        backgroundColor: _panel,
        title: const Text('Playback Quality', style: TextStyle(color: Colors.white)),
        children: [
          for (final option in const ['Auto', '240p', '360p', '480p'])
            SimpleDialogOption(
              onPressed: () => Navigator.pop(dialogContext, option),
              child: Row(children: [
                Expanded(child: Text(option, style: const TextStyle(color: Colors.white))),
                if (current == option) const Icon(Icons.check, color: _orange),
              ]),
            ),
        ],
      ),
    );
    if (selected == null) return;
    await prefs.setString(key, selected);
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(selected == 'Auto'
            ? 'Automatic playback quality selected.'
            : 'Preferred quality set to $selected. It applies to the next playback.')),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    return Drawer(
      width: MediaQuery.sizeOf(context).width * 0.82,
      backgroundColor: _background,
      child: SafeArea(
        child: Column(
          children: [
            Container(
              width: double.infinity,
              padding: const EdgeInsets.fromLTRB(20, 25, 20, 22),
              decoration: const BoxDecoration(
                gradient: LinearGradient(
                  colors: [Color(0xFF252D3A), _panel],
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                ),
                border: Border(bottom: BorderSide(color: Colors.white10)),
              ),
              child: const Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  CircleAvatar(radius: 25, backgroundColor: Color(0x22FF6B00),
                    child: Icon(Icons.sports, color: _orange, size: 28)),
                  SizedBox(height: 13),
                  Text('Cricket Guru', style: TextStyle(color: Colors.white,
                    fontSize: 23, fontWeight: FontWeight.w900)),
                  SizedBox(height: 4),
                  Text('Your sports information hub',
                    style: TextStyle(color: Colors.white60, fontSize: 12)),
                ],
              ),
            ),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(12, 16, 12, 16),
                children: [
                  _sectionLabel('SPORTS INFORMATION'),
                  _menuTile(context, Icons.sports_soccer, 'Football Info',
                    'Fixtures, live scores and results', () {
                      Navigator.pop(context);
                      onSelectSport('Football');
                    }),
                  _menuTile(context, Icons.sports_cricket, 'Cricket Info',
                    'Fixtures, live scores and results', () {
                      Navigator.pop(context);
                      onSelectSport('Cricket');
                    }),
                  const Padding(padding: EdgeInsets.symmetric(vertical: 12),
                    child: Divider(color: Colors.white12, height: 1)),
                  _sectionLabel('YOUR CONTENT'),
                  _menuTile(context, Icons.live_tv, 'Channels',
                    'Browse available channels', () {
                      Navigator.pop(context);
                      onOpenChannels();
                    }),
                  _menuTile(context, Icons.grid_view_rounded, '4-Match Multi-View',
                    'Watch four approved live matches together', () {
                      Navigator.pop(context);
                      onOpenMultiScreen();
                    }),
                  const Padding(padding: EdgeInsets.symmetric(vertical: 12),
                    child: Divider(color: Colors.white12, height: 1)),
                  _sectionLabel('APP & SUPPORT'),
                  if (telegramUrl.trim().isNotEmpty)
                    _menuTile(context, Icons.send_rounded, 'Telegram',
                      'News and community updates',
                      () => _openConfiguredLink(context, telegramUrl)),
                  if (contactEmail.trim().isNotEmpty)
                    _menuTile(context, Icons.email_outlined, 'Contact by Email',
                      'Send a message to support',
                      () => _contactByEmail(context)),
                  if (updateUrl.trim().isNotEmpty)
                    _menuTile(context, Icons.system_update_alt, 'Update App',
                      'Open the latest app release',
                      () => _openConfiguredLink(context, updateUrl)),
                  _menuTile(context, Icons.copyright_outlined, 'Copyright',
                    'App ownership and usage information', () {
                      showDialog<void>(
                        context: context,
                        builder: (dialogContext) => AlertDialog(
                          backgroundColor: _panel,
                          title: const Text('Copyright'),
                          content: SelectableText(copyrightText),
                          actions: [TextButton(
                            onPressed: () => Navigator.pop(dialogContext),
                            child: const Text('Close'))],
                        ),
                      );
                    }),
                  _menuTile(context, Icons.share_outlined, 'Share App',
                    'Share Cricket Guru with others', () => _shareApp(context)),
                  _menuTile(context, Icons.picture_in_picture_alt,
                    'Floating Player', 'Choose a live stream and open PiP controls', () {
                      Navigator.pop(context);
                      onOpenFloatingPlayer();
                    }),
                  _menuTile(context, Icons.high_quality_outlined,
                    'Low Quality', 'Set preferred video quality and save data',
                    () => _chooseQuality(context)),
                ],
              ),
            ),
            const Padding(
              padding: EdgeInsets.fromLTRB(18, 8, 18, 18),
              child: Row(children: [
                Icon(Icons.shield_outlined, color: Colors.white38, size: 16),
                SizedBox(width: 7),
                Text('Cricket Guru', style: TextStyle(color: Colors.white38, fontSize: 11)),
                Spacer(),
                Text('Version 1.0.0', style: TextStyle(color: Colors.white38, fontSize: 11)),
              ]),
            ),
          ],
        ),
      ),
    );
  }

  Widget _sectionLabel(String text) => Padding(
    padding: const EdgeInsets.fromLTRB(10, 2, 10, 9),
    child: Text(text, style: const TextStyle(color: Colors.white38,
      fontSize: 10, fontWeight: FontWeight.w800, letterSpacing: 1.2)),
  );

  Widget _menuTile(BuildContext context, IconData icon, String title,
    String subtitle, VoidCallback onTap) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Material(
      color: _panel,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 13),
          child: Row(children: [
            Container(width: 42, height: 42,
              decoration: BoxDecoration(color: _orange.withOpacity(0.12),
                borderRadius: BorderRadius.circular(12)),
              child: Icon(icon, color: _orange, size: 22)),
            const SizedBox(width: 12),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(title, style: const TextStyle(color: Colors.white,
                  fontSize: 14, fontWeight: FontWeight.w700)),
                const SizedBox(height: 3),
                Text(subtitle, style: const TextStyle(color: Colors.white54, fontSize: 11)),
              ])),
            const Icon(Icons.chevron_right, color: Colors.white38, size: 20),
          ]),
        ),
      ),
    ),
  );
}
).hasMatch(email)) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Contact email has not been configured yet.')),
      );
      return;
    }
    final uri = Uri(scheme: 'mailto', path: email, queryParameters: {'subject': 'Cricket Guru Support'});
    final opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!opened && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('No email app is available on this device.')),
      );
    }
  }

  Future<void> _shareApp(BuildContext context) async {
    final message = updateUrl.trim().isEmpty
        ? 'Cricket Guru — Live sports information and channels.'
        : 'Cricket Guru — Live sports information and channels.\\n$updateUrl';
    try {
      await Share.share(message, subject: 'Cricket Guru');
    } catch (_) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Sharing is not available on this device.')),
        );
      }
    }
  }

  Future<void> _chooseQuality(BuildContext context) async {
    const key = 'cricket_guru_preferred_quality_v1';
    final prefs = await SharedPreferences.getInstance();
    if (!context.mounted) return;
    final current = prefs.getString(key) ?? 'Auto';
    final selected = await showDialog<String>(
      context: context,
      builder: (dialogContext) => SimpleDialog(
        backgroundColor: _panel,
        title: const Text('Playback Quality', style: TextStyle(color: Colors.white)),
        children: [
          for (final option in const ['Auto', '240p', '360p', '480p'])
            SimpleDialogOption(
              onPressed: () => Navigator.pop(dialogContext, option),
              child: Row(children: [
                Expanded(child: Text(option, style: const TextStyle(color: Colors.white))),
                if (current == option) const Icon(Icons.check, color: _orange),
              ]),
            ),
        ],
      ),
    );
    if (selected == null) return;
    await prefs.setString(key, selected);
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(selected == 'Auto'
            ? 'Automatic playback quality selected.'
            : 'Preferred quality set to $selected. It applies to the next playback.')),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    return Drawer(
      width: MediaQuery.sizeOf(context).width * 0.82,
      backgroundColor: _background,
      child: SafeArea(
        child: Column(
          children: [
            Container(
              width: double.infinity,
              padding: const EdgeInsets.fromLTRB(20, 25, 20, 22),
              decoration: const BoxDecoration(
                gradient: LinearGradient(
                  colors: [Color(0xFF252D3A), _panel],
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                ),
                border: Border(bottom: BorderSide(color: Colors.white10)),
              ),
              child: const Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  CircleAvatar(radius: 25, backgroundColor: Color(0x22FF6B00),
                    child: Icon(Icons.sports, color: _orange, size: 28)),
                  SizedBox(height: 13),
                  Text('Cricket Guru', style: TextStyle(color: Colors.white,
                    fontSize: 23, fontWeight: FontWeight.w900)),
                  SizedBox(height: 4),
                  Text('Your sports information hub',
                    style: TextStyle(color: Colors.white60, fontSize: 12)),
                ],
              ),
            ),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(12, 16, 12, 16),
                children: [
                  _sectionLabel('SPORTS INFORMATION'),
                  _menuTile(context, Icons.sports_soccer, 'Football Info',
                    'Fixtures, live scores and results', () {
                      Navigator.pop(context);
                      onSelectSport('Football');
                    }),
                  _menuTile(context, Icons.sports_cricket, 'Cricket Info',
                    'Fixtures, live scores and results', () {
                      Navigator.pop(context);
                      onSelectSport('Cricket');
                    }),
                  const Padding(padding: EdgeInsets.symmetric(vertical: 12),
                    child: Divider(color: Colors.white12, height: 1)),
                  _sectionLabel('YOUR CONTENT'),
                  _menuTile(context, Icons.live_tv, 'Channels',
                    'Browse available channels', () {
                      Navigator.pop(context);
                      onOpenChannels();
                    }),
                  _menuTile(context, Icons.grid_view_rounded, '4-Match Multi-View',
                    'Watch four approved live matches together', () {
                      Navigator.pop(context);
                      onOpenMultiScreen();
                    }),
                  const Padding(padding: EdgeInsets.symmetric(vertical: 12),
                    child: Divider(color: Colors.white12, height: 1)),
                  _sectionLabel('APP & SUPPORT'),
                  if (telegramUrl.trim().isNotEmpty)
                    _menuTile(context, Icons.send_rounded, 'Telegram',
                      'News and community updates',
                      () => _openConfiguredLink(context, telegramUrl)),
                  if (contactEmail.trim().isNotEmpty)
                    _menuTile(context, Icons.email_outlined, 'Contact by Email',
                      'Send a message to support',
                      () => _contactByEmail(context)),
                  if (updateUrl.trim().isNotEmpty)
                    _menuTile(context, Icons.system_update_alt, 'Update App',
                      'Open the latest app release',
                      () => _openConfiguredLink(context, updateUrl)),
                  _menuTile(context, Icons.copyright_outlined, 'Copyright',
                    'App ownership and usage information', () {
                      showDialog<void>(
                        context: context,
                        builder: (dialogContext) => AlertDialog(
                          backgroundColor: _panel,
                          title: const Text('Copyright'),
                          content: SelectableText(copyrightText),
                          actions: [TextButton(
                            onPressed: () => Navigator.pop(dialogContext),
                            child: const Text('Close'))],
                        ),
                      );
                    }),
                  _menuTile(context, Icons.share_outlined, 'Share App',
                    'Share Cricket Guru with others', () => _shareApp(context)),
                  _menuTile(context, Icons.picture_in_picture_alt,
                    'Floating Player', 'Choose a live stream and open PiP controls', () {
                      Navigator.pop(context);
                      onOpenFloatingPlayer();
                    }),
                  _menuTile(context, Icons.high_quality_outlined,
                    'Low Quality', 'Set preferred video quality and save data',
                    () => _chooseQuality(context)),
                ],
              ),
            ),
            const Padding(
              padding: EdgeInsets.fromLTRB(18, 8, 18, 18),
              child: Row(children: [
                Icon(Icons.shield_outlined, color: Colors.white38, size: 16),
                SizedBox(width: 7),
                Text('Cricket Guru', style: TextStyle(color: Colors.white38, fontSize: 11)),
                Spacer(),
                Text('Version 1.0.0', style: TextStyle(color: Colors.white38, fontSize: 11)),
              ]),
            ),
          ],
        ),
      ),
    );
  }

  Widget _sectionLabel(String text) => Padding(
    padding: const EdgeInsets.fromLTRB(10, 2, 10, 9),
    child: Text(text, style: const TextStyle(color: Colors.white38,
      fontSize: 10, fontWeight: FontWeight.w800, letterSpacing: 1.2)),
  );

  Widget _menuTile(BuildContext context, IconData icon, String title,
    String subtitle, VoidCallback onTap) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Material(
      color: _panel,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 13),
          child: Row(children: [
            Container(width: 42, height: 42,
              decoration: BoxDecoration(color: _orange.withOpacity(0.12),
                borderRadius: BorderRadius.circular(12)),
              child: Icon(icon, color: _orange, size: 22)),
            const SizedBox(width: 12),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(title, style: const TextStyle(color: Colors.white,
                  fontSize: 14, fontWeight: FontWeight.w700)),
                const SizedBox(height: 3),
                Text(subtitle, style: const TextStyle(color: Colors.white54, fontSize: 11)),
              ])),
            const Icon(Icons.chevron_right, color: Colors.white38, size: 20),
          ]),
        ),
      ),
    ),
  );
}
