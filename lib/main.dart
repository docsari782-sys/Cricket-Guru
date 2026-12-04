import 'package:flutter/material.dart';
import 'screens/home_screen.dart';

void main() {
  runApp(const CricfyApp());
}

class CricfyApp extends StatelessWidget {
  const CricfyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'CRICFY TV',
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF10141d),
        primaryColor: const Color(0xFFff6b00),
        useMaterial3: true,
      ),
      home: const HomeScreen(),
    );
  }
}