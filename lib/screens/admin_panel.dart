import 'dart:async';
import 'dart:math';
import 'package:flutter/material.dart';
import 'channel_manager_screen.dart';

class AdminPanelScreen extends StatefulWidget {
  const AdminPanelScreen({super.key});

  @override
  State<AdminPanelScreen> createState() => _AdminPanelScreenState();
}

class _AdminPanelScreenState extends State<AdminPanelScreen> {
  // ==========================================
  // 🚀 ১. রিয়েল-টাইম ডাটা ভেরিয়েবল
  // ==========================================
  int totalAppOnline = 4521;
  int totalWatchingStream = 12450;
  int activeServers = 12;
  int deadServers = 2;
  String serverPing = "24ms";

  bool isBotOnline = true;
  bool isMaintenanceMode = false;

  Timer? _statsTimer;

  @override
  void initState() {
    super.initState();
    // ডাটা আপডেট সিমুলেশন (বাস্তবে Firebase/API StreamBuilder ব্যবহার করবেন)
    _statsTimer = Timer.periodic(const Duration(seconds: 2), (timer) {
      if (mounted) {
        setState(() {
          totalAppOnline += Random().nextInt(15) - 5;
          totalWatchingStream += Random().nextInt(25) - 10;
          serverPing = "${Random().nextInt(20) + 15}ms";

          // সংখ্যা যেন নেগেটিভ না হয়
          if (totalAppOnline < 0) totalAppOnline = 0;
          if (totalWatchingStream < 0) totalWatchingStream = 0;
        });
      }
    });
  }

  @override
  void dispose() {
    _statsTimer?.cancel();
    super.dispose();
  }

  // ==========================================
  // 🚀 ২. অ্যাকশন ফাংশন (বট কমান্ড ও নোটিফিকেশন)
  // ==========================================
  void _showSnackBar(String message, Color color) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(message, style: const TextStyle(fontWeight: FontWeight.bold)),
        backgroundColor: color,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
    );
  }

  void _triggerBotAction(String action) {
    // বাস্তবে এখানে আপনার টেলিগ্রাম বটের API-তে HTTP POST রিকোয়েস্ট যাবে
    _showSnackBar("Bot Command Sent: $action", Colors.blueAccent);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0a0d14),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1c222d),
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back, color: Colors.white),
          onPressed: () => Navigator.pop(context),
        ),
        title: const Row(
          children: [
            Icon(Icons.admin_panel_settings, color: Colors.amber, size: 24),
            SizedBox(width: 8),
            Text(
              'Admin Dashboard',
              style: TextStyle(color: Colors.amber, fontWeight: FontWeight.bold, letterSpacing: 1),
            ),
          ],
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh, color: Colors.white),
            onPressed: () => _showSnackBar("Refreshing System Stats...", Colors.green),
          ),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [

            // ==========================================
            // 🌟 ১. লাইভ স্ট্যাটস কার্ড
            // ==========================================
            const Text(
              'Live App Statistics',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                _buildStatCard('App Online', '$totalAppOnline', Icons.people, Colors.blueAccent),
                const SizedBox(width: 12),
                _buildStatCard('Watching Stream', '$totalWatchingStream', Icons.live_tv, Colors.redAccent),
              ],
            ),

            const SizedBox(height: 24),

            // ==========================================
            // 🌟 ২. সার্ভার হেলথ
            // ==========================================
            const Text(
              'Server Health Monitor',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                children: [
                  _buildServerRow('Active Stream Servers', '$activeServers', Colors.greenAccent),
                  const Divider(color: Colors.white10, height: 20),
                  _buildServerRow('Dead Servers (Auto Removed)', '$deadServers', Colors.redAccent),
                  const Divider(color: Colors.white10, height: 20),
                  _buildServerRow('API Response Ping', serverPing, Colors.amber),
                ],
              ),
            ),

            const SizedBox(height: 24),

            // ==========================================
            // 🌟 ৩. টেলিগ্রাম বট কন্ট্রোল
            // ==========================================
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                const Text(
                  'Telegram Bot Control',
                  style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
                ),
                Switch(
                  value: isBotOnline,
                  activeColor: Colors.green,
                  onChanged: (value) {
                    setState(() => isBotOnline = value);
                    _showSnackBar(value ? "Bot Turned ON" : "Bot Turned OFF", value ? Colors.green : Colors.red);
                  },
                ),
              ],
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: isBotOnline ? Colors.blueAccent.withOpacity(0.5) : Colors.grey.withOpacity(0.3)),
              ),
              child: Column(
                children: [
                  Row(
                    children: [
                      Icon(Icons.smart_toy, color: isBotOnline ? Colors.blueAccent : Colors.grey),
                      const SizedBox(width: 10),
                      Text(
                        isBotOnline ? 'Bot is Active & Monitoring Links' : 'Bot is Offline',
                        style: TextStyle(color: isBotOnline ? Colors.white : Colors.grey, fontSize: 13),
                      ),
                    ],
                  ),
                  const SizedBox(height: 15),
                  Row(
                    children: [
                      Expanded(
                        child: _buildActionButton(Icons.add_task, 'Add Match', Colors.blueAccent, () => _triggerBotAction('Add New Match')),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: _buildActionButton(Icons.link_off, 'Check Links', Colors.greenAccent, () => _triggerBotAction('Check All Stream Links')),
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: _buildActionButton(Icons.delete_sweep, 'Clear 24h Data', Colors.orangeAccent, () => _triggerBotAction('Clear Old Data')),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: _buildActionButton(Icons.warning_amber_rounded, 'Test Alert', Colors.redAccent, () => _triggerBotAction('Send Emergency Alert')),
                      ),
                    ],
                  ),
                ],
              ),
            ),

            const SizedBox(height: 24),

            // ==========================================
            // ==========================================
            // 📺 চ্যানেল ম্যানেজমেন্ট
            // ==========================================
            const Text(
              'Channel Management',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('Manage T Sports, Willow and 300+ IPTV channels',
                      style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 6),
                  const Text('Add channel URLs manually or import an M3U playlist.',
                      style: TextStyle(color: Colors.white60, fontSize: 12)),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(builder: (_) => const ChannelManagerScreen()),
                      ),
                      icon: const Icon(Icons.live_tv),
                      label: const Text('Open Channel Manager'),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: const Color(0xFFff6b00),
                        foregroundColor: Colors.white,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                      ),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 24),

            // 🌟 ৪. অ্যাপ সেটিংস
            // ==========================================
            const Text(
              'App Settings',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1c222d),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Row(
                        children: [
                          Icon(Icons.build, color: Colors.orangeAccent),
                          SizedBox(width: 10),
                          Text('Maintenance Mode', style: TextStyle(color: Colors.white, fontSize: 14)),
                        ],
                      ),
                      Switch(
                        value: isMaintenanceMode,
                        activeColor: Colors.orangeAccent,
                        onChanged: (value) {
                          setState(() => isMaintenanceMode = value);
                          _showSnackBar(value ? "App is under Maintenance" : "App is Live Now", value ? Colors.orangeAccent : Colors.green);
                        },
                      ),
                    ],
                  ),
                  const Divider(color: Colors.white10, height: 20),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: () => _showSnackBar("Push Notification Sent to All Users!", Colors.purpleAccent),
                      icon: const Icon(Icons.notifications_active, color: Colors.white),
                      label: const Text('Send Push Notification'),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.purpleAccent,
                        padding: const EdgeInsets.symmetric(vertical: 12),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                      ),
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 30),
          ],
        ),
      ),
    );
  }

  // ==========================================
  // 🛠️ UI হেল্পার মেথডস
  // ==========================================

  Widget _buildStatCard(String title, String value, IconData icon, Color color) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: const Color(0xFF1c222d),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: color.withOpacity(0.3)),
          boxShadow: [BoxShadow(color: color.withOpacity(0.1), blurRadius: 10, spreadRadius: 1)],
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(icon, color: color, size: 28),
            const SizedBox(height: 12),
            Text(value, style: const TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.bold)),
            const SizedBox(height: 4),
            Text(title, style: const TextStyle(color: Colors.white54, fontSize: 12)),
          ],
        ),
      ),
    );
  }

  Widget _buildServerRow(String title, String value, Color color) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Text(title, style: const TextStyle(color: Colors.white70, fontSize: 13)),
        Text(value, style: TextStyle(color: color, fontSize: 14, fontWeight: FontWeight.bold)),
      ],
    );
  }

  Widget _buildActionButton(IconData icon, String text, Color color, VoidCallback onTap) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 8),
        decoration: BoxDecoration(
          color: color.withOpacity(0.1),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: color.withOpacity(0.4)),
        ),
        child: Column(
          children: [
            Icon(icon, color: color, size: 22),
            const SizedBox(height: 6),
            Text(text, textAlign: TextAlign.center, style: TextStyle(color: color, fontSize: 11, fontWeight: FontWeight.bold)),
          ],
        ),
      ),
    );
  }
}
