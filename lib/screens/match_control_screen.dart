import 'package:flutter/material.dart';
import '../services/stream_source_service.dart';

class MatchControlScreen extends StatefulWidget {
  final String adminToken;
  final String initialMatchId;
  const MatchControlScreen({super.key, required this.adminToken, this.initialMatchId = ''});
  @override
  State<MatchControlScreen> createState() => _MatchControlScreenState();
}

class _MatchControlScreenState extends State<MatchControlScreen> {
  static const bg = Color(0xFF10141D), card = Color(0xFF1C222D), accent = Color(0xFFFF6B00);
  String tab = 'upcoming', message = '';
  String? selectedId;
  List<Map<String,dynamic>> matches = [], sources = [], candidates = [];
  Set<String> viewerEligibleSourceIds = {};
  bool loading = true, busy = false, autoLiveEnabled = false;

  @override
  void initState() { super.initState(); selectedId = widget.initialMatchId.isEmpty ? null : widget.initialMatchId; load(); }
  String id(Map<String,dynamic> m) => (m['id'] ?? '').toString();
  String status(Map<String,dynamic> m) => (m['status'] ?? 'upcoming').toString();
  Map<String,dynamic>? get selected {
    for (final m in matches) { if (id(m) == selectedId) return m; }
    return null;
  }
  Future<void> load() async {
    setState(() { loading = true; message = ''; });
    try {
      final rows = await StreamSourceService.fetchMatches(limit: 150);
      if (!mounted) return;
      setState(() { matches = rows; loading = false; if (selectedId != null && !matches.any((m) => id(m) == selectedId)) selectedId = null; final picked = selected; if (picked != null) tab = status(picked); });
      await loadCandidates();
      if (selectedId != null) await loadSources();
    } catch (e) { if (mounted) setState(() { loading = false; message = 'ম্যাচ লোড হয়নি: $e'; }); }
  }
  Future<void> loadCandidates() async {
    try {
      final rows = await StreamSourceService.fetchDiscoveredStreamSources(
        adminToken: widget.adminToken, status: 'all', limit: 100,
      );
      if (mounted) setState(() => candidates = rows.where((item) => ['pending', 'accepted'].contains((item['status'] ?? '').toString())).toList());
    } catch (e) {
      if (mounted) setState(() => message = 'বটের জমা লিংক লোড হয়নি: $e');
    }
  }
  Future<void> decideCandidate(Map<String,dynamic> item, {required bool approve}) async {
    final candidateId = (item['discovery_id'] ?? '').toString();
    if (candidateId.isEmpty || busy) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: card,
        title: Text(approve ? 'সোর্স অনুমোদন করবেন?' : 'সোর্স Delete করবেন?', style: const TextStyle(color: Colors.white)),
        content: Text(
          approve
            ? 'অনুমোদনের পরও ম্যাচ পরিচয় ও সাম্প্রতিক স্বাস্থ্য পরীক্ষা সফল না হলে Player-এ যুক্ত হবে না।'
            : 'শুধু এই বট-প্রার্থী এবং তার নিজস্ব নিবন্ধিত সোর্স মুছে যাবে।',
          style: const TextStyle(color: Colors.white70),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('বাতিল')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text(approve ? 'Approve' : 'Delete')),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() { busy = true; message = approve ? 'সোর্স যাচাই ও অনুমোদন হচ্ছে...' : 'সোর্স Delete হচ্ছে...'; });
    try {
      if (approve) {
        await StreamSourceService.approveDiscoveredStreamSource(
          adminToken: widget.adminToken, discoveryId: candidateId,
        );
        if (mounted) setState(() => message = 'সোর্স অনুমোদিত হয়েছে। স্বাস্থ্য পরীক্ষা সফল হলে Player-এ যাবে।');
      } else {
        await StreamSourceService.deleteDiscoveredStreamSource(
          adminToken: widget.adminToken, discoveryId: candidateId,
        );
        if (mounted) setState(() => message = 'প্রার্থীটি Delete করা হয়েছে।');
      }
      await loadCandidates();
      if (selectedId != null) await loadSources();
    } catch (e) {
      if (mounted) setState(() => message = approve
        ? 'এখনো Player-এ অনুমোদন করা যায়নি: $e'
        : 'Delete করা যায়নি: $e');
      await loadCandidates();
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }
  Widget _candidateQueue() {
    return Container(
      margin: const EdgeInsets.only(top: 12, bottom: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(color: card, borderRadius: BorderRadius.circular(16)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          const Expanded(child: Text('বটের সংগ্রহ করা লিংক', style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold))),
          Text('${candidates.length}টি অপেক্ষমাণ', style: const TextStyle(color: Colors.orangeAccent, fontSize: 11)),
          IconButton(onPressed: busy ? null : loadCandidates, icon: const Icon(Icons.refresh, color: Colors.white70)),
        ]),
        if (candidates.isEmpty)
          const Text('নতুন কোনো লিংক পর্যালোচনার অপেক্ষায় নেই।', style: TextStyle(color: Colors.white54, fontSize: 12)),
        ...candidates.map((item) {
          final evidence = item['evidence'] is Map ? Map<String,dynamic>.from(item['evidence'] as Map) : <String,dynamic>{};
          final rights = (evidence['rights_status'] ?? 'অজানা').toString();
          final technical = evidence['technical_probe'] is Map
            ? ((evidence['technical_probe'] as Map)['status'] ?? 'যাচাই হয়নি').toString()
            : 'যাচাই হয়নি';
          return Container(
            margin: const EdgeInsets.only(top: 9), padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(10)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text((item['match_title'] ?? item['match_id'] ?? 'ম্যাচ অজানা').toString(),
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
              Text((item['label'] ?? 'Stream').toString(), style: const TextStyle(color: Colors.white70)),
              SelectableText((item['url'] ?? '').toString(), style: const TextStyle(color: Colors.lightBlueAccent, fontSize: 11)),
              Text('উৎস: ${item['discovery_method'] ?? 'অজানা'} • অধিকার: $rights • টেকনিক্যাল: $technical',
                style: const TextStyle(color: Colors.orangeAccent, fontSize: 10)),
              Wrap(spacing: 6, children: [
                FilledButton(onPressed: busy ? null : () => decideCandidate(item, approve: true),
                  style: FilledButton.styleFrom(backgroundColor: accent), child: const Text('Approve')),
                OutlinedButton(onPressed: busy ? null : () => decideCandidate(item, approve: false),
                  child: const Text('Delete')),
              ]),
            ]),
          );
        }),
      ]),
    );
  }

  Future<void> loadSources() async {
    final mid = selectedId; if (mid == null) return;
    try {
      final data = await StreamSourceService.adminRequest(matchId: mid, adminToken: widget.adminToken);
      final rows = (data['sources'] as List? ?? const []).whereType<Map>().map((x) => Map<String,dynamic>.from(x)).toList();
      if (mounted) setState(() => sources = rows);
      try {
        final eligible = await StreamSourceService.fetchHealthySourceRecords(mid);
        if (mounted) setState(() => viewerEligibleSourceIds = eligible.map((x) => x['source_id'] ?? '').where((x) => x.isNotEmpty).toSet());
      } catch (_) {
        if (mounted) setState(() => viewerEligibleSourceIds = {});
      }
      try {
        final auto = await StreamSourceService.fetchMatchAutoLive(matchId: mid, adminToken: widget.adminToken);
        if (mounted) setState(() => autoLiveEnabled = auto['enabled'] == true);
      } catch (_) {
        if (mounted) setState(() => autoLiveEnabled = false);
      }
    } catch (e) { if (mounted) setState(() => message = 'সোর্স লোড হয়নি: $e'); }
  }
  bool _isSupportedStreamUrl(String raw) {
    final uri = Uri.tryParse(raw.trim());
    return uri != null && uri.hasAuthority && uri.host.isNotEmpty &&
        uri.userInfo.isEmpty &&
        const {'http', 'https', 'rtsp', 'rtmp', 'rtmps', 'srt', 'udp', 'rtp'}
            .contains(uri.scheme.toLowerCase());
  }

  bool _isHttpStreamUrl(String raw) {
    final uri = Uri.tryParse(raw.trim());
    return uri != null && uri.hasAuthority && uri.host.isNotEmpty &&
        uri.userInfo.isEmpty &&
        const {'http', 'https'}.contains(uri.scheme.toLowerCase());
  }

  Future<void> addSources() async {
    final mid = selectedId;
    if (mid == null || busy) return;
    final nameCtrl = TextEditingController(text: 'লাইভ সোর্স');
    final primaryCtrl = TextEditingController();
    final backupCtrl = TextEditingController();
    final qualityCtrls = {
      '240p': TextEditingController(),
      '360p': TextEditingController(),
      '480p': TextEditingController(),
      '720p': TextEditingController(),
      '1080p': TextEditingController(),
    };
    final input = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: card,
        title: const Text('ম্যাচের ভিডিও সোর্স যোগ করুন',
            style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: 460,
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              TextField(
                controller: nameCtrl,
                style: const TextStyle(color: Colors.white),
                decoration: const InputDecoration(labelText: 'সোর্সের নাম'),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: primaryCtrl,
                keyboardType: TextInputType.url,
                autocorrect: false,
                style: const TextStyle(color: Colors.white),
                decoration: const InputDecoration(
                  labelText: 'Primary Network Stream URL *',
                  helperText: 'HTTP/S, HLS, DASH, MP4, RTSP, RTMP, SRT, UDP/RTP URL পেস্ট করুন।',
                ),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: backupCtrl,
                minLines: 2,
                maxLines: 4,
                keyboardType: TextInputType.multiline,
                autocorrect: false,
                style: const TextStyle(color: Colors.white),
                decoration: const InputDecoration(
                  labelText: 'Backup URLs (ঐচ্ছিক)',
                  helperText: 'প্রতি লাইনে একটি URL দিন।',
                ),
              ),
              const SizedBox(height: 8),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: const Text('Quality URLs (ঐচ্ছিক)',
                    style: TextStyle(color: Colors.white70)),
                subtitle: const Text(
                  'আলাদা quality link থাকলেই পূরণ করুন।',
                  style: TextStyle(color: Colors.white54, fontSize: 11),
                ),
                children: [
                  for (final quality in ['240p', '360p', '480p', '720p', '1080p'])
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: TextField(
                        controller: qualityCtrls[quality],
                        keyboardType: TextInputType.url,
                        autocorrect: false,
                        style: const TextStyle(color: Colors.white),
                        decoration: InputDecoration(labelText: '$quality URL'),
                      ),
                    ),
                ],
              ),
            ]),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('বাতিল'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, {
              'name': nameCtrl.text.trim(),
              'primary': primaryCtrl.text.trim(),
              'backups': backupCtrl.text,
              'qualities': {
                for (final entry in qualityCtrls.entries)
                  if (entry.value.text.trim().isNotEmpty)
                    entry.key: entry.value.text.trim(),
              },
            }),
            child: const Text('সোর্স সংরক্ষণ'),
          ),
        ],
      ),
    );
    final name = nameCtrl.text.trim();
    final primary = primaryCtrl.text.trim();
    final backups = backupCtrl.text
        .split(RegExp(r'\r?\n'))
        .map((value) => value.trim())
        .where((value) => value.isNotEmpty)
        .toList();
    final qualityUrls = {
      for (final entry in qualityCtrls.entries)
        if (entry.value.text.trim().isNotEmpty)
          entry.key: entry.value.text.trim(),
    };
    nameCtrl.dispose();
    primaryCtrl.dispose();
    backupCtrl.dispose();
    for (final controller in qualityCtrls.values) {
      controller.dispose();
    }
    if (input == null) return;
    if (primary.isEmpty) {
      setState(() => message = 'একটি Primary video URL দিতে হবে।');
      return;
    }
    final invalidStream = [primary, ...backups]
        .any((raw) => !_isSupportedStreamUrl(raw));
    final invalidQuality = qualityUrls.values
        .any((raw) => !_isHttpStreamUrl(raw));
    if (invalidStream || invalidQuality) {
      setState(() => message = invalidStream
          ? 'Primary ও Backup URL-এ সমর্থিত Network Stream protocol ব্যবহার করুন।'
          : 'Quality URL অবশ্যই HTTP বা HTTPS হতে হবে।');
      return;
    }
    setState(() { busy = true; message = 'ভিডিও সোর্স সংরক্ষণ হচ্ছে...'; });
    var primarySaved = false;
    var savedBackups = 0;
    try {
      final sourceName = name.isEmpty ? 'লাইভ সোর্স' : name;
      final stamp = DateTime.now().millisecondsSinceEpoch;
      await StreamSourceService.adminRequest(
        matchId: mid,
        adminToken: widget.adminToken,
        sourceId: 'source-$stamp-primary',
        label: sourceName,
        url: primary,
        priority: 100,
        approved: false,
        sourceType: 'live',
        qualityUrls: qualityUrls,
      );
      primarySaved = true;
      for (var i = 0; i < backups.length; i++) {
        await StreamSourceService.adminRequest(
          matchId: mid,
          adminToken: widget.adminToken,
          sourceId: 'source-$stamp-backup-$i',
          label: '$sourceName Backup ${i + 1}',
          url: backups[i],
          priority: 101 + i,
          approved: false,
          sourceType: 'live',
        );
        savedBackups++;
      }
      await loadSources();
      if (mounted) {
        setState(() => message =
          'Primary সোর্স এবং $savedBackupsটি Backup যোগ হয়েছে। সবগুলো Viewer-এ যাওয়ার আগে Admin approval ও health check প্রয়োজন।');
      }
    } catch (e) {
      await loadSources();
      if (mounted) {
        final savedCount = (primarySaved ? 1 : 0) + savedBackups;
        setState(() => message = savedCount == 0
            ? 'কোনো সোর্স সংরক্ষণ হয়নি: $e'
            : '$savedCountটি সোর্স সংরক্ষিত হয়েছে; বাকি সোর্সে সমস্যা: $e');
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }
  Future<void> importM3uPlaylist() async {
    final mid = selectedId;
    if (mid == null || busy) return;
    final urlCtrl = TextEditingController();
    final contentCtrl = TextEditingController();
    final input = await showDialog<Map<String,String?>>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: card,
        title: const Text('M3U Playlist Import', style: TextStyle(color: Colors.white)),
        content: SizedBox(
          width: 480,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Text(
              'Playlist-এর সরাসরি HTTP(S) URL দিন অথবা M3U ফাইলের লেখা পেস্ট করুন। যেকোনো একটি দিন। সর্বোচ্চ ২ MB। Import হওয়া প্রতিটি লিংক Pending থাকবে।',
              style: TextStyle(color: Colors.white70),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: urlCtrl,
              style: const TextStyle(color: Colors.white),
              decoration: const InputDecoration(labelText: 'M3U Playlist URL (ঐচ্ছিক)'),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: contentCtrl,
              minLines: 5,
              maxLines: 9,
              style: const TextStyle(color: Colors.white, fontSize: 12),
              decoration: const InputDecoration(
                labelText: 'অথবা M3U Content পেস্ট করুন',
                hintText: '#EXTM3U\\n#EXTINF:-1,Channel\\nhttps://example.com/live.m3u8',
                border: OutlineInputBorder(),
              ),
            ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('বাতিল')),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, {
              'playlist_url': urlCtrl.text.trim(),
              'content': contentCtrl.text,
            }),
            child: const Text('Import করুন'),
          ),
        ],
      ),
    );
    final playlistUrl = urlCtrl.text.trim();
    final playlistContent = contentCtrl.text;
    urlCtrl.dispose();
    contentCtrl.dispose();
    if (input == null || (playlistUrl.isEmpty && playlistContent.trim().isEmpty)) return;
    if (playlistUrl.isNotEmpty && playlistContent.trim().isNotEmpty) {
      setState(() => message = 'Playlist URL অথবা Content—একটি পদ্ধতি বেছে দিন।');
      return;
    }
    setState(() { busy = true; message = 'M3U Playlist নিরাপদে Import হচ্ছে...'; });
    try {
      final result = await StreamSourceService.importMatchM3uPlaylist(
        matchId: mid,
        adminToken: widget.adminToken,
        playlistUrl: playlistUrl.isNotEmpty ? playlistUrl : null,
        content: playlistContent.trim().isNotEmpty ? playlistContent : null,
      );
      await loadSources();
      if (mounted) {
        setState(() => message =
          'Playlist: ${result['parsed'] ?? 0}টি • নতুন Pending: ${result['added'] ?? 0}টি • Duplicate: ${result['duplicates'] ?? 0}টি। অনুমোদন না হওয়া পর্যন্ত Viewer-এ যাবে না।');
      }
    } catch (e) {
      if (mounted) setState(() => message = 'M3U Import ব্যর্থ: $e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }
  Future<void> toggleAutoLive(bool enabled) async {
    final mid = selectedId;
    if (mid == null || busy) return;
    setState(() { busy = true; message = enabled ? 'নির্ধারিত Auto Live চালু হচ্ছে...' : 'Auto Live বন্ধ হচ্ছে...'; });
    try {
      final result = await StreamSourceService.setMatchAutoLive(
        matchId: mid, adminToken: widget.adminToken, enabled: enabled,
      );
      if (mounted) setState(() {
        autoLiveEnabled = result['enabled'] == true;
        message = autoLiveEnabled
          ? 'Auto Live চালু। ম্যাচ শুরুর প্রায় ১ মিনিট আগে প্রস্তুত সোর্স থাকলে Live হবে।'
          : 'Auto Live বন্ধ করা হয়েছে।';
      });
    } catch (e) {
      if (mounted) setState(() => message = 'Auto Live পরিবর্তন হয়নি: $e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }
  Future<void> checkSources() async {
    if (selectedId == null) return;
    setState(() { busy = true; message = 'সব সোর্স পরীক্ষা হচ্ছে...'; });
    try {
      final r = await StreamSourceService.checkMatchStreamsNow(matchId: selectedId!, adminToken: widget.adminToken);
      await loadSources();
      if (mounted) setState(() => message = 'পরীক্ষা: ${r['checked'] ?? 0}টি • সচল ${r['healthy'] ?? 0}টি • সমস্যা ${r['unhealthy'] ?? 0}টি');
    } catch (e) { if (mounted) setState(() => message = 'পরীক্ষা ব্যর্থ: $e'); }
    finally { if (mounted) setState(() => busy = false); }
  }
  Future<void> setStatus(String next) async {
    final m = selected; if (m == null || busy) return;
    if (next == 'live' && !sources.any((s) { final checked = DateTime.tryParse((s['checked_at'] ?? '').toString()); final fresh = checked != null && DateTime.now().toUtc().difference(checked.toUtc()).inSeconds <= 180; return s['source_type']=='live' && (s['approved']==true || s['approved']==1) && (s['enabled']==true || s['enabled']==1) && s['health']=='healthy' && fresh; })) {
      setState(() => message = 'Live করার আগে অন্তত একটি সচল, পরীক্ষিত ও অনুমোদিত সোর্স প্রয়োজন।'); return;
    }
    final confirmed = await showDialog<bool>(context: context, builder: (ctx) => AlertDialog(backgroundColor: card, title: Text(next == 'live' ? 'ম্যাচ Live করবেন?' : next == 'finished' ? 'ম্যাচ Finished করবেন?' : 'Upcoming-এ ফেরাবেন?', style: const TextStyle(color: Colors.white)), content: Text(next == 'live' ? 'সোর্স প্রস্তুতি যাচাই করে ম্যাচ Live হবে।' : 'ম্যাচের স্ট্যাটাস পরিবর্তন হবে।', style: const TextStyle(color: Colors.white70)), actions: [TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('বাতিল')), FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('নিশ্চিত করুন'))]));
    if (confirmed != true || !mounted) return;
    setState(() { busy = true; message = 'ম্যাচের অবস্থা পরিবর্তন হচ্ছে...'; });
    try {
      await StreamSourceService.upsertMatch(adminToken: widget.adminToken, id: id(m),
        title: (m['title'] ?? '').toString(), team1Name: (m['team1_name'] ?? '').toString(),
        team2Name: (m['team2_name'] ?? '').toString(), sport: (m['sport'] ?? 'Cricket').toString(),
        status: next, scheduledAt: (m['scheduled_at'] ?? '').toString().isEmpty ? null : m['scheduled_at'].toString());
      if (mounted) setState(() { final i=matches.indexWhere((x)=>id(x)==id(m)); if(i>=0) matches[i]={...matches[i], 'status':next}; message = next=='live' ? 'ম্যাচ Live হয়েছে।' : next=='finished' ? 'ম্যাচ Finished হয়েছে।' : 'ম্যাচ Upcoming হয়েছে।'; });
    } catch (e) { if (mounted) setState(() => message = 'স্ট্যাটাস পরিবর্তন হয়নি: $e'); }
    finally { if (mounted) setState(() => busy = false); }
  }
  Future<void> control(Map<String,dynamic> s, {bool? enabled, bool? approved, int? priority}) async {
    final mid=selectedId, sid=(s['source_id']??'').toString(); if(mid==null || sid.isEmpty) return;
    setState(()=>busy=true);
    try { await StreamSourceService.controlSource(matchId:mid, sourceId:sid, adminToken:widget.adminToken, enabled:enabled, approved:approved, priority:priority); await loadSources(); }
    catch(e) { if(mounted) setState(()=>message='সোর্স আপডেট হয়নি: $e'); }
    finally { if(mounted) setState(()=>busy=false); }
  }
  int liveSourceIndex(Map<String,dynamic> source) {
    if ((source['source_type'] ?? 'live').toString() != 'live') return -1;
    final live = sources.where((item) => (item['source_type'] ?? 'live').toString() == 'live').toList();
    return live.indexWhere((item) => item['source_id'] == source['source_id']);
  }
  String originLabel(Map<String,dynamic> source) {
    switch ((source['added_by'] ?? 'unknown').toString()) {
      case 'telegram': return 'Telegram Bot থেকে';
      case 'm3u_playlist': return 'M3U Playlist থেকে';
      case 'admin': return 'Admin থেকে';
      case 'ai_discovery': return 'AI Discovery থেকে';
      default: return 'উৎস অজানা';
    }
  }
  String format(String raw) {
    final u=Uri.tryParse(raw); if(u==null) return 'Other';
    final h=u.host.toLowerCase(), p=u.path.toLowerCase();
    if(h=='youtu.be'||h.endsWith('youtube.com')) return 'YouTube';
    if(p.endsWith('.m3u8')) return 'HLS / M3U8'; if(p.endsWith('.m3u')) return 'M3U';
    if(p.endsWith('.mpd')) return 'DASH / MPD'; if(p.endsWith('.mp4')) return 'MP4'; return 'Provider / Other';
  }
  @override
  Widget build(BuildContext context) {
    final rows=matches.where((m)=>status(m)==tab).toList();
    return Scaffold(backgroundColor:bg, appBar:AppBar(backgroundColor:bg, foregroundColor:Colors.white,
      title:const Text('ম্যাচ ম্যানেজমেন্ট'), actions:[IconButton(onPressed:busy?null:load, icon:const Icon(Icons.refresh))]),
      body:loading ? const Center(child:CircularProgressIndicator()) : RefreshIndicator(onRefresh:load,
        child:ListView(padding:const EdgeInsets.all(16), children:[
          Container(padding:const EdgeInsets.all(5), decoration:BoxDecoration(color:card,borderRadius:BorderRadius.circular(14)),
            child:Row(children:[for(final t in [('upcoming','Upcoming'),('live','Live'),('finished','Finished')])
              Expanded(child:Padding(padding:const EdgeInsets.all(3),child:FilledButton(
                style:FilledButton.styleFrom(backgroundColor:tab==t.$1?accent:Colors.transparent, foregroundColor:Colors.white, elevation:0),
                onPressed:()=>setState(() { tab=t.$1; selectedId=null; sources=[]; viewerEligibleSourceIds={}; }), child:Text(t.$2))))])),
          const SizedBox(height:12),
          Text('${rows.length}টি ম্যাচ',style:const TextStyle(color:Colors.white70)),
          _candidateQueue(),
          if(rows.isEmpty) _empty('এই বিভাগে কোনো ম্যাচ নেই।'),
          ...rows.map((m)=>Card(color:id(m)==selectedId?const Color(0xFF303846):card,child:ListTile(
            onTap:() async { setState(() { selectedId=id(m); sources=[]; viewerEligibleSourceIds={}; message=''; }); await loadSources(); },
            title:Text((m['title']??'নামহীন ম্যাচ').toString(),style:const TextStyle(color:Colors.white,fontWeight:FontWeight.w600)),
            subtitle:Text('${m['team1_name']??''} বনাম ${m['team2_name']??''}',style:const TextStyle(color:Colors.white60)),
            trailing:const Icon(Icons.chevron_right,color:Colors.white70)))),
          if(selected!=null) ...[const SizedBox(height:14), _detail(selected!)],
          if(message.isNotEmpty) Container(margin:const EdgeInsets.only(top:12),padding:const EdgeInsets.all(12),
            decoration:BoxDecoration(color:const Color(0xFF293447),borderRadius:BorderRadius.circular(12)),
            child:Text(message,style:const TextStyle(color:Colors.white,fontSize:13))),
        ])));
  }
  Widget _detail(Map<String,dynamic> m) {
    final healthy=sources.where((s)=>s['health']=='healthy').length;
    final approved=sources.where((s)=>s['approved']==true||s['approved']==1).length;
    return Container(padding:const EdgeInsets.all(16),decoration:BoxDecoration(color:card,borderRadius:BorderRadius.circular(18),border:Border.all(color:Colors.white10)),
      child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        Text((m['title']??'ম্যাচ কন্ট্রোল').toString(),style:const TextStyle(color:Colors.white,fontSize:18,fontWeight:FontWeight.bold)),
        const SizedBox(height:5), Text('${m['team1_name']??''} বনাম ${m['team2_name']??''}',style:const TextStyle(color:Colors.white70)),
        const SizedBox(height:14),
        Row(children:[_metric('মোট সোর্স','${sources.length}'),_metric('সচল','$healthy'),_metric('অনুমোদিত','$approved')]),
        const SizedBox(height:14),
        if(status(m)=='upcoming' && (m['scheduled_at']??'').toString().isNotEmpty) Container(
          margin: const EdgeInsets.only(bottom:12), padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(color:bg,borderRadius:BorderRadius.circular(12)),
          child: Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
            Row(children:[
              const Expanded(child:Text('নির্ধারিত Auto Live',style:TextStyle(color:Colors.white,fontWeight:FontWeight.w600))),
              Switch(value:autoLiveEnabled,onChanged:busy?null:toggleAutoLive,activeColor:accent),
            ]),
            Text(autoLiveEnabled
              ? 'চালু আছে • Kickoff-এর প্রায় ১ মিনিট আগে স্বাস্থ্য-পরীক্ষা পাস করা অনুমোদিত Live সোর্স থাকলে স্বয়ংক্রিয়ভাবে Live হবে।'
              : 'বন্ধ আছে • চালু করলে নির্ধারিত সময়ের আগে সোর্স পরীক্ষা করে স্বয়ংক্রিয় Live করার চেষ্টা করবে।',
              style:const TextStyle(color:Colors.white60,fontSize:11)),
          ]),
        ),
        const Text('লাইভ প্রস্তুতি',style:TextStyle(color:Colors.white,fontWeight:FontWeight.bold)),
        Wrap(spacing:8,children:[
          OutlinedButton.icon(onPressed:busy?null:addSources,icon:const Icon(Icons.add_link),label:const Text('লিংক যোগ')),
          OutlinedButton.icon(onPressed:busy?null:checkSources,icon:const Icon(Icons.health_and_safety),label:const Text('সব পরীক্ষা')),
          OutlinedButton.icon(onPressed:busy?null:importM3uPlaylist,icon:const Icon(Icons.playlist_add),label:const Text('M3U Import')),
        ]),
        if(sources.isEmpty) const Text('এখনো কোনো সোর্স যোগ করা হয়নি।',style:TextStyle(color:Colors.white54)),
        ...sources.map((s) {
          final ok=s['health']=='healthy', a=s['approved']==true||s['approved']==1, en=s['enabled']==true||s['enabled']==1;
          final url=(s['url']??'').toString();
          return Container(margin:const EdgeInsets.only(top:8),padding:const EdgeInsets.all(12),
            decoration:BoxDecoration(color:bg,borderRadius:BorderRadius.circular(12)),
            child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
              Row(children:[Expanded(child:Text((s['label']??'Stream').toString(),style:const TextStyle(color:Colors.white,fontWeight:FontWeight.w600))),
                Text('${a?'অনুমোদিত':'অনুমোদন অপেক্ষমাণ'} • ${en?'চালু':'বন্ধ'} • ${ok?'সচল':(s['health']??'যাচাই হয়নি')}',style:TextStyle(color:ok?Colors.greenAccent:Colors.orangeAccent,fontSize:11))]),
              Text('${liveSourceIndex(s)<0 ? 'PREVIEW' : liveSourceIndex(s)==0 ? 'প্রাইমারি' : 'ব্যাকআপ ${liveSourceIndex(s)}'} • ${format(url)} • অগ্রাধিকার ${s['priority']??'—'}',style:TextStyle(color:liveSourceIndex(s)==0?Colors.amber:Colors.white60,fontSize:11,fontWeight:liveSourceIndex(s)==0?FontWeight.bold:FontWeight.normal)),
              SelectableText(url,style:const TextStyle(color:Colors.white70,fontSize:11)),
              Text(originLabel(s),style:const TextStyle(color:Colors.lightBlueAccent,fontSize:10)),
              Text(viewerEligibleSourceIds.contains((s['source_id']??'').toString()) ? 'Viewer Pool-এ প্রস্তুত' : (status(m)=='live' ? 'Viewer Pool-এ নেই' : 'ম্যাচ Live হলে Pool যাচাই হবে'),style:TextStyle(color:viewerEligibleSourceIds.contains((s['source_id']??'').toString())?Colors.greenAccent:Colors.white54,fontSize:10)),
              if((s['checked_at']??'').toString().isNotEmpty) Text('সর্বশেষ পরীক্ষা: ${s['checked_at']}',style:const TextStyle(color:Colors.white54,fontSize:10)),
              if((s['last_error']??'').toString().isNotEmpty) Text('সমস্যা: ${s['last_error']}',style:const TextStyle(color:Colors.orangeAccent,fontSize:10)),
              Wrap(spacing:4,children:[
                if(!a) TextButton(onPressed:busy?null:()=>control(s,approved:true),child:const Text('অনুমোদন')),
                TextButton(onPressed:busy?null:() async { final sid=(s['source_id']??'').toString(); final mid=selectedId; if(mid==null||sid.isEmpty)return; final confirm=await showDialog<bool>(context:context,builder:(ctx)=>AlertDialog(backgroundColor:card,title:const Text('লিংক মুছবেন?',style:TextStyle(color:Colors.white)),content:const Text('শুধু এই ম্যাচের নির্বাচিত লিংকটি মুছে যাবে।',style:TextStyle(color:Colors.white70)),actions:[TextButton(onPressed:()=>Navigator.pop(ctx,false),child:const Text('বাতিল')),FilledButton(onPressed:()=>Navigator.pop(ctx,true),child:const Text('Delete'))])); if(confirm!=true)return; setState(()=>busy=true); try { await StreamSourceService.deleteSource(matchId:mid,sourceId:sid,adminToken:widget.adminToken); await loadSources(); if(mounted)setState(()=>message='লিংকটি মুছে ফেলা হয়েছে।'); } catch(e){if(mounted)setState(()=>message='মুছতে সমস্যা হয়েছে: $e');} finally{if(mounted)setState(()=>busy=false);} },child:const Text('Delete')),
                if(liveSourceIndex(s)>0) TextButton(onPressed:busy?null:() async { final current = (s['priority'] as num?)?.toInt() ?? 100; final live = sources.where((x)=>(x['source_type']??'live').toString()=='live').toList(); final first = live.isEmpty ? null : live.first; if(first!=null) await control(first, priority: current); if(mounted) await control(s, priority: 1); },child:const Text('প্রাইমারি করুন')),
                TextButton(onPressed:busy?null:()=>control(s,enabled:!en),child:Text(en?'বন্ধ':'চালু')),
              ]),
            ]));
        }),
        const Divider(color:Colors.white24,height:24),
        const Text('ম্যাচের অবস্থা',style:TextStyle(color:Colors.white,fontWeight:FontWeight.bold)),
        Wrap(spacing:8,children:[
          OutlinedButton(onPressed:busy?null:()=>setStatus('upcoming'),child:const Text('Upcoming')),
          FilledButton(style:FilledButton.styleFrom(backgroundColor:Colors.redAccent),onPressed:busy?null:()=>setStatus('live'),child:const Text('LIVE করুন')),
          OutlinedButton(onPressed:busy?null:()=>setStatus('finished'),child:const Text('Finished')),
        ]),
        const Text('Live করতে অন্তত একটি সচল, অনুমোদিত ও পরীক্ষিত Live Source প্রয়োজন।',style:TextStyle(color:Colors.white54,fontSize:11)),
      ]));
  }
  Widget _metric(String label,String value)=>Expanded(child:Container(margin:const EdgeInsets.only(right:6),padding:const EdgeInsets.all(10),
    decoration:BoxDecoration(color:bg,borderRadius:BorderRadius.circular(10)),child:Column(children:[
      Text(value,style:const TextStyle(color:Colors.white,fontSize:20,fontWeight:FontWeight.bold)),
      Text(label,style:const TextStyle(color:Colors.white54,fontSize:10))])));
  Widget _empty(String s)=>Container(padding:const EdgeInsets.all(24),decoration:BoxDecoration(color:card,borderRadius:BorderRadius.circular(14)),
    child:Center(child:Text(s,style:const TextStyle(color:Colors.white60))));
}
