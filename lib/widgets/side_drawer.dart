import 'package:flutter/material.dart';

class SideDrawer extends StatelessWidget {
  final ValueChanged<String> onSelectSport;
  final VoidCallback onOpenChannels;

  const SideDrawer({
    super.key,
    required this.onSelectSport,
    required this.onOpenChannels,
  });

  static const Color _background = Color(0xFF10141D);
  static const Color _panel = Color(0xFF1C222D);
  static const Color _orange = Color(0xFFFF6B00);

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
                  CircleAvatar(
                    radius: 25,
                    backgroundColor: Color(0x22FF6B00),
                    child: Icon(Icons.sports, color: _orange, size: 28),
                  ),
                  SizedBox(height: 13),
                  Text('Cricket Guru', style: TextStyle(
                    color: Colors.white, fontSize: 23, fontWeight: FontWeight.w900)),
                  SizedBox(height: 4),
                  Text('Your sports information hub', style: TextStyle(
                    color: Colors.white60, fontSize: 12)),
                ],
              ),
            ),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(12, 16, 12, 16),
                children: [
                  _sectionLabel('SPORTS INFORMATION'),
                  _menuTile(
                    icon: Icons.sports_soccer,
                    title: 'Football Info',
                    subtitle: 'Fixtures, live scores and results',
                    onTap: () {
                      Navigator.pop(context);
                      onSelectSport('Football');
                    },
                  ),
                  _menuTile(
                    icon: Icons.sports_cricket,
                    title: 'Cricket Info',
                    subtitle: 'Fixtures, live scores and results',
                    onTap: () {
                      Navigator.pop(context);
                      onSelectSport('Cricket');
                    },
                  ),
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 12),
                    child: Divider(color: Colors.white12, height: 1),
                  ),
                  _sectionLabel('YOUR CONTENT'),
                  _menuTile(
                    icon: Icons.live_tv,
                    title: 'Channels',
                    subtitle: 'Browse available channels',
                    onTap: () {
                      Navigator.pop(context);
                      onOpenChannels();
                    },
                  ),
                ],
              ),
            ),
            const Padding(
              padding: EdgeInsets.fromLTRB(18, 8, 18, 18),
              child: Row(
                children: [
                  Icon(Icons.shield_outlined, color: Colors.white38, size: 16),
                  SizedBox(width: 7),
                  Text('Cricket Guru', style: TextStyle(
                    color: Colors.white38, fontSize: 11)),
                  Spacer(),
                  Text('Version 1.0.0', style: TextStyle(
                    color: Colors.white38, fontSize: 11)),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _sectionLabel(String text) => Padding(
    padding: const EdgeInsets.fromLTRB(10, 2, 10, 9),
    child: Text(text, style: const TextStyle(
      color: Colors.white38, fontSize: 10, fontWeight: FontWeight.w800,
      letterSpacing: 1.2)),
  );

  Widget _menuTile({
    required IconData icon,
    required String title,
    required String subtitle,
    required VoidCallback onTap,
  }) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Material(
      color: _panel,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 13),
          child: Row(
            children: [
              Container(
                width: 42,
                height: 42,
                decoration: BoxDecoration(
                  color: _orange.withOpacity(0.12),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(icon, color: _orange, size: 22),
              ),
              const SizedBox(width: 12),
              Expanded(child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: const TextStyle(
                    color: Colors.white, fontSize: 14, fontWeight: FontWeight.w700)),
                  const SizedBox(height: 3),
                  Text(subtitle, style: const TextStyle(
                    color: Colors.white54, fontSize: 11)),
                ],
              )),
              const Icon(Icons.chevron_right, color: Colors.white38, size: 20),
            ],
          ),
        ),
      ),
    ),
  );
}
