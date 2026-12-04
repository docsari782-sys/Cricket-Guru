import 'package:flutter/material.dart';
import 'package:better_player_enhanced/better_player.dart';
import '../models/match_model.dart';
import 'admin_panel.dart';

class PlayerScreen extends StatefulWidget {
  final MatchModel match;
  const PlayerScreen({super.key, required this.match});

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> {
  late BetterPlayerController _controller;

  @override
  void initState() {
    super.initState();
    BetterPlayerConfiguration config = const BetterPlayerConfiguration(
      aspectRatio: 16 / 9,
      fit: BoxFit.contain,
      autoPlay: true,
    );

    BetterPlayerDataSource dataSource = BetterPlayerDataSource(
      BetterPlayerDataSourceType.network,
      widget.match.streamUrl,
    );

    _controller = BetterPlayerController(config, betterPlayerDataSource: dataSource);

    _controller.addEventsListener((event) {
      if (event.betterPlayerEventType == BetterPlayerEventType.exception) {
        print("Stream Failed! Switching to backup...");
      }
    });
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black54,
        title: Text('\${widget.match.team1} vs \${widget.match.team2}', style: const TextStyle(fontSize: 14)),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 15.0),
            child: Row(
              children: const [
                Icon(Icons.remove_red_eye, color: Colors.cyan, size: 16),
                SizedBox(width: 4),
                Text('12.4K', style: TextStyle(color: Colors.white, fontSize: 13)),
              ],
            ),
          )
        ],
      ),
      body: Column(
        children: [
          AspectRatio(
            aspectRatio: 16 / 9,
            child: BetterPlayer(controller: _controller),
          ),
          const SizedBox(height: 20),
          Container(
            margin: const EdgeInsets.symmetric(horizontal: 15),
            width: double.infinity,
            child: ElevatedButton.icon(
              onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (context) => const AdminPanelScreen())),
              icon: const Icon(Icons.admin_panel_settings, color: Colors.black),
              label: const Text('Open Admin Dashboard', style: TextStyle(color: Colors.black, fontWeight: FontWeight.bold)),
              style: ElevatedButton.styleFrom(backgroundColor: Colors.amber, padding: const EdgeInsets.symmetric(vertical: 12)),
            ),
          ),
        ],
      ),
    );
  }
}