import 'dart:async';
import 'package:flutter/material.dart';
import '../models/match_model.dart';
import '../widgets/side_drawer.dart';
import 'player_screen.dart';
import 'multi_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _liveSeconds = 5100;
  late Timer _timer;

  List<MatchModel> matches = [
    MatchModel(
      title: 'CRICKET || T20 WORLD CUP',
      team1: 'BANGLADESH',
      team2: 'ENGLAND',
      isLive: true,
      time: '04:25:51',
      streamUrl: 'https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8',
    ),
    MatchModel(
      title: 'FOOTBALL || COPA DEL REY',
      team1: 'ANTEQUERA',
      team2: 'LEVANTE',
      isLive: false,
      time: 'Starts in 2h',
      streamUrl: 'https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8',
    ),
  ];

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
      setState(() => _liveSeconds++);
    });
  }

  @override
  void dispose() {
    _timer.cancel();
    super.dispose();
  }

  String get _formattedTime {
    int h = _liveSeconds ~/ 3600;
    int m = (_liveSeconds % 3600) ~/ 60;
    int s = _liveSeconds % 60;
    return '\${h.toString().padLeft(2, '0')}:\${m.toString().padLeft(2, '0')}:\${s.toString().padLeft(2, '0')}';
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        backgroundColor: const Color(0xFF10141d),
        leading: Builder(
          builder: (context) => IconButton(
            icon: const Icon(Icons.menu, color: Colors.white),
            onPressed: () => Scaffold.of(context).openDrawer(),
          ),
        ),
        title: const Text('CRICFY TV', style: TextStyle(color: Colors.white)),
        actions: [
          IconButton(
            icon: const Icon(Icons.grid_view, color: Color(0xFFff6b00)),
            onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (context) => const MultiScreen())),
          )
        ],
      ),
      drawer: const SideDrawer(),
      body: Column(
        children: [
          Container(
            margin: const EdgeInsets.all(12),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
            decoration: BoxDecoration(
              color: const Color(0xFFff6b00).withOpacity(0.1),
              border: Border.all(color: const Color(0xFFff6b00)),
              borderRadius: BorderRadius.circular(8),
            ),
            child: const Row(
              children: [
                Icon(Icons.campaign, color: Color(0xFFff6b00), size: 18),
                SizedBox(width: 8),
                Expanded(
                  child: Text('Update your app CRICFY NEW v7.5', style: TextStyle(color: Colors.white70, fontSize: 12), overflow: TextOverflow.ellipsis),
                ),
              ],
            ),
          ),
          Expanded(
            child: ListView.builder(
              padding: const EdgeInsets.symmetric(horizontal: 12),
              itemCount: matches.length,
              itemBuilder: (context, index) {
                final match = matches[index];
                return GestureDetector(
                  onTap: () => Navigator.push(
                    context,
                    MaterialPageRoute(builder: (context) => PlayerScreen(match: match)),
                  ),
                  child: Container(
                    margin: const EdgeInsets.only(bottom: 12),
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: const Color(0xFF1a202c),
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: match.isLive ? Colors.redAccent : const Color(0xFF00d2ff), width: 1.5),
                    ),
                    child: Column(
                      children: [
                        Text(match.title, style: const TextStyle(color: Colors.white, fontSize: 12)),
                        const SizedBox(height: 10),
                        Row(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            Text(match.team1, style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                            Column(
                              children: [
                                if (match.isLive) ...[
                                  const Icon(Icons.wifi_tethering, color: Colors.redAccent, size: 14),
                                  const Text('LIVE', style: TextStyle(color: Colors.redAccent, fontSize: 10)),
                                  const SizedBox(height: 4),
                                  Text(_formattedTime, style: const TextStyle(color: Colors.white70, fontSize: 12)),
                                ] else ...[
                                  const Text('08:00 PM', style: TextStyle(color: Color(0xFFff6b00), fontSize: 13, fontWeight: FontWeight.bold)),
                                ]
                              ],
                            ),
                            Text(match.team2, style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                          ],
                        )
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