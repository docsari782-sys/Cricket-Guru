import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

class SideDrawer extends StatelessWidget {
  const SideDrawer({super.key});

  @override
  Widget build(BuildContext context) {
    return Drawer(
      backgroundColor: const Color(0xFF151a23),
      child: ListView(
        padding: EdgeInsets.zero,
        children: [
          const DrawerHeader(
            decoration: BoxDecoration(color: Color(0xFF1c222d)),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                Text('Cricket Guru', style: TextStyle(color: Color(0xFFff6b00), fontSize: 24, fontWeight: FontWeight.bold)),
                Text('Live Sports • HD Streaming', style: TextStyle(color: Colors.grey, fontSize: 12)),
              ],
            ),
          ),
          ListTile(
            leading: const Text('🏏', style: TextStyle(fontSize: 20)),
            title: const Text('Cricket Live Score', style: TextStyle(color: Colors.white)),
            trailing: const Text('API', style: TextStyle(color: Colors.green, fontSize: 10)),
            onTap: () {},
          ),
          ListTile(
            leading: const Text('⚽', style: TextStyle(fontSize: 20)),
            title: const Text('Football Live Score', style: TextStyle(color: Colors.white)),
            trailing: const Text('API', style: TextStyle(color: Colors.green, fontSize: 10)),
            onTap: () {},
          ),
          const Divider(color: Colors.grey),
          ListTile(
            leading: const Icon(Icons.window, color: Colors.white),
            title: const Text('Floating Player', style: TextStyle(color: Colors.white)),
            onTap: () {},
          ),
          ListTile(
            leading: const Icon(Icons.telegram, color: Colors.blue),
            title: const Text('Join Telegram', style: TextStyle(color: Colors.white)),
            onTap: () async {
              final Uri url = Uri.parse('https://t.me/your_channel_link');
              if (!await launchUrl(url)) throw Exception('Could not launch');
            },
          ),
        ],
      ),
    );
  }
}