import 'package:flutter/material.dart';
import 'package:better_player_enhanced/better_player.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/match_model.dart';
import '../services/stream_source_service.dart';

class MultiScreen extends StatefulWidget {
  final List<MatchModel> liveMatches;
  const MultiScreen({super.key, required this.liveMatches});
  @override
  State<MultiScreen> createState() => _MultiScreenState();
}

class _MultiScreenState extends State<MultiScreen> {
  static const _orange = Color(0xFFFF6B00);
  static const _panel = Color(0xFF1C222D);
  final List<MatchModel> _selected = [];
  final Map<String, Map<String, String>> _sources = {};
  final Set<String> _loading = {};
  final List<BetterPlayerController> _controllers = [];
  bool _playing = false, _starting = false;
  String? _error;

  @override
  void dispose() {
    for (final controller in _controllers) { controller.dispose(); }
    super.dispose();
  }

  Future<void> _toggle(MatchModel match) async {
    if (_starting || _playing) return;
    if (_selected.any((m) => m.id == match.id)) {
      setState(() { _selected.removeWhere((m) => m.id == match.id); _sources.remove(match.id); });
      return;
    }
    if (_selected.length >= 4 || !_loading.add(match.id)) return;
    setState(() => _error = null);
    try {
      final records = await StreamSourceService.fetchHealthySourceRecords(match.id);
      if (!mounted) return;
      if (records.isEmpty) { setState(() => _error = 'No active, admin-approved video sources are available for this match.'); return; }
      final first = records.first;
      final url = first['url'];
      if (url == null || Uri.tryParse(url)?.hasAuthority != true) {
        setState(() => _error = 'This video source is not valid.'); return;
      }
      final qualities = <String, String>{};
      for (final q in const ['240p','360p','480p','720p','1080p']) {
        final value = first['quality:$q'];
        if (value != null) qualities[q] = value;
      }
      final prefs = await SharedPreferences.getInstance();
      final preferredQuality =
          prefs.getString('cricket_guru_preferred_quality_v1') ?? 'Auto';
      final selectedQualityUrl = preferredQuality == 'Auto'
          ? url
          : (qualities[preferredQuality] ?? url);
      setState(() {
        if (_selected.length < 4) {
          _selected.add(match);
          _sources[match.id] = {
            'url': selectedQualityUrl,
            'source_url': url,
            ...qualities.map((k,v) => MapEntry('quality:$k',v)),
          };
        }
      });
    } catch (_) {
      if (mounted) setState(() => _error = 'Could not verify the video source. Please try again.');
    } finally {
      _loading.remove(match.id);
      if (mounted) setState(() {});
    }
  }

  Future<void> _start() async {
    if (_selected.length != 4 || _starting) return;
    setState(() { _starting = true; _error = null; });
    final made = <BetterPlayerController>[];
    try {
      for (final match in _selected) {
        final source = _sources[match.id]!;
        final url = source['url']!;
        final sourceUrl = source['source_url'] ?? url;
        final qualities = <String,String>{
          for (final q in const ['240p','360p','480p','720p','1080p'])
            if (source['quality:$q'] != null) q: source['quality:$q']!,
        };
        final headers = <String,String>{
          ...match.httpHeaders,
          ...(match.sourceHeaders[sourceUrl] ?? const <String,String>{}),
        };
        made.add(BetterPlayerController(
          const BetterPlayerConfiguration(
            aspectRatio: 16/9, fit: BoxFit.contain, autoPlay: true,
            handleLifecycle: true,
            controlsConfiguration: BetterPlayerControlsConfiguration(
              enableFullscreen: false, enablePip: false,
              enableQualities: false, showControls: true,
            ),
          ),
          betterPlayerDataSource: BetterPlayerDataSource(
            BetterPlayerDataSourceType.network, url,
            liveStream: true, headers: headers.isEmpty ? null : headers,
            useAsmsTracks: true, useAsmsAudioTracks: true,
            resolutions: qualities.isEmpty ? null : qualities,
          ),
        ));
      }
      if (!mounted) { for (final c in made) { c.dispose(); } return; }
      setState(() { _controllers.addAll(made); _playing = true; _starting = false; });
    } catch (_) {
      for (final c in made) { c.dispose(); }
      if (mounted) setState(() { _starting = false; _error = 'Could not start all four videos. Please check the sources.'; });
    }
  }

  void _stop() {
    for (final c in _controllers) { c.dispose(); }
    _controllers.clear();
    setState(() { _playing = false; _starting = false; });
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    backgroundColor: Colors.black,
    appBar: AppBar(
      backgroundColor: _panel,
      title: Text(_playing ? 'Four-Match Multi-View' : '4-Match Multi-View'),
      actions: [if (_playing) IconButton(onPressed: _stop, icon: const Icon(Icons.stop_circle_outlined))],
    ),
    body: _playing ? _players() : _selection(),
  );

  Widget _selection() {
    final matches = widget.liveMatches.where((m) => m.isLive && !m.isFinished && m.externalData.isEmpty).toList();
    return Column(children: [
      Container(
        width: double.infinity, margin: const EdgeInsets.all(12), padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(color: _panel, borderRadius: BorderRadius.circular(12)),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Select Four Live Matches (${_selected.length}/4)',
            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
          const SizedBox(height: 5),
          const Text('Only active, admin-approved video sources can be used.',
            style: TextStyle(color: Colors.white60, fontSize: 12)),
          if (_error != null) Text(_error!, style: const TextStyle(color: Colors.redAccent)),
        ]),
      ),
      Expanded(child: matches.isEmpty
        ? const Center(child: Text('No admin-enabled live matches are currently available.', style: TextStyle(color: Colors.white70)))
        : ListView.builder(itemCount: matches.length, itemBuilder: (context,i) {
          final m = matches[i], chosen = _selected.any((x) => x.id == m.id), busy = _loading.contains(m.id);
          return Card(color: _panel, child: ListTile(
            leading: Icon(chosen ? Icons.check_circle : Icons.play_circle_outline,
              color: chosen ? Colors.greenAccent : _orange),
            title: Text(m.title, style: const TextStyle(color: Colors.white)),
            subtitle: Text(m.sport.isEmpty ? 'LIVE' : '${m.sport} • LIVE',
              style: const TextStyle(color: Colors.white54)),
            trailing: busy ? const SizedBox(width:20,height:20,child:CircularProgressIndicator(strokeWidth:2))
              : Text(chosen ? 'Selected' : 'Add', style: const TextStyle(color:_orange)),
            onTap: _selected.length == 4 && !chosen ? null : () => _toggle(m),
          ));
        })),
      SafeArea(top:false, child: Padding(
        padding: const EdgeInsets.all(12),
        child: SizedBox(width:double.infinity, child: ElevatedButton.icon(
          onPressed: _selected.length == 4 && !_starting ? _start : null,
          icon: _starting ? const SizedBox(width:18,height:18,child:CircularProgressIndicator(strokeWidth:2)) : const Icon(Icons.grid_view),
          label: Text(_starting ? 'Preparing videos…' : 'Start Four Matches'),
          style: ElevatedButton.styleFrom(backgroundColor:_orange,foregroundColor:Colors.white,padding:const EdgeInsets.symmetric(vertical:14)),
        )),
      )),
    ]);
  }

  Widget _players() => Column(children: [
    Expanded(child: GridView.builder(
      padding: const EdgeInsets.all(3), physics: const NeverScrollableScrollPhysics(),
      gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
        crossAxisCount:2, childAspectRatio:16/10, crossAxisSpacing:3, mainAxisSpacing:3),
      itemCount:4, itemBuilder:(context,i) {
        final match = _selected[i];
        return Container(color:_panel, child:Column(children:[
          Padding(padding:const EdgeInsets.symmetric(horizontal:5,vertical:4),
            child:Row(children:[
              const Icon(Icons.circle,color:Colors.redAccent,size:8),
              const SizedBox(width:4),
              Expanded(child:Text(match.title,maxLines:1,overflow:TextOverflow.ellipsis,
                style:const TextStyle(color:Colors.white,fontSize:10,fontWeight:FontWeight.w600))),
            ])),
          Expanded(child:BetterPlayer(key:ValueKey('multi-${match.id}'),controller:_controllers[i])),
        ]));
      },
    )),
    SafeArea(top:false,child:Padding(padding:const EdgeInsets.all(8),child:Row(children:[
      const Expanded(child:Text('Streaming four videos may use more data and battery.',
        style:TextStyle(color:Colors.white60,fontSize:11))),
      TextButton.icon(onPressed:_stop,icon:const Icon(Icons.edit,color:_orange),
        label:const Text('Edit Selection',style:TextStyle(color:_orange))),
    ]))),
  ]);
}
