import 'package:flutter/material.dart';
import 'package:better_player_enhanced/better_player.dart';

class MultiScreen extends StatelessWidget {
  const MultiScreen({super.key});
  final String testLink = 'https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8';

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(title: const Text('4x Multi-Screen')),
      body: GridView.count(
        crossAxisCount: 2,
        childAspectRatio: 16 / 9,
        children: List.generate(4, (index) {
          return Container(
            margin: const EdgeInsets.all(2),
            child: BetterPlayer(
              controller: BetterPlayerController(
                const BetterPlayerConfiguration(autoPlay: true),
                betterPlayerDataSource: BetterPlayerDataSource(
                  BetterPlayerDataSourceType.network,
                  testLink,
                ),
              ),
            ),
          );
        }),
      ),
    );
  }
}