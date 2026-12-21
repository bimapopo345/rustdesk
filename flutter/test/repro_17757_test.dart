// Throwaway e2e for #17757. Runs the Flutter file transfer controller with a
// given native library (TRANSFER_LIB: official 1.5.5 or the PR build) against a
// peer on the same runner (official 1.5.5 or the PR build).
import 'dart:async';
import 'dart:convert';
import 'dart:ffi' show DynamicLibrary;
import 'dart:io';

import 'package:flutter_hbb/generated_bridge.dart';
import 'package:flutter_hbb/models/file_model.dart';
import 'package:flutter_hbb/models/model.dart';
import 'package:flutter_hbb/models/platform_model.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:uuid/uuid.dart';

class Session extends Fake implements FFI {
  @override
  final id = '127.0.0.1:21118';
  @override
  final sessionId = Uuid().v4obj();
  @override
  late final ffiModel = FfiModel(WeakReference(this));
}

Future<bool> waitUntil(bool Function() ready, Duration limit) async {
  final sw = Stopwatch()..start();
  while (sw.elapsed < limit) {
    if (ready()) return true;
    await Future<void>.delayed(const Duration(milliseconds: 100));
  }
  return ready();
}

final build = Platform.environment['TRANSFER_BUILD'];
void result(String line) => print('RESULT $build $line');

int countFiles(String dir) => Directory(dir).existsSync()
    ? Directory(dir).listSync(recursive: true).whereType<File>().length
    : -1;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('repro 17757', () async {
    final env = Platform.environment;
    final password = env['TRANSFER_PASSWORD']!;
    final root = env['REPRO_ROOT']!;
    final scenarios = env['REPRO_SCENARIOS']!.split(',');
    final sep = Platform.isWindows ? '\\' : '/';
    String j(List<String> parts) => parts.join(sep);
    platformFFI.setBindingForTesting(
        RustdeskImpl(DynamicLibrary.open(env['TRANSFER_LIB']!)));
    await bind.mainInit(appDir: '', customClientConfig: '');
    final session = Session();
    final model = FileModel(WeakReference(session));
    final jobs = model.jobController;
    final sid = session.sessionId;
    final connected = Completer<void>();
    final out = await Directory.systemTemp.createTemp('repro-out-');
    final jobErrors = <String>[];
    void Function(String path)? onEmptyDirs;
    expect(
        bind.sessionAddSync(
            sessionId: sid,
            id: session.id,
            isFileTransfer: true,
            isViewCamera: false,
            isPortForward: false,
            isRdp: false,
            isTerminal: false,
            switchUuid: '',
            forceRelay: false,
            password: password,
            isSharedPassword: false,
            loginMethod: ''),
        isEmpty);
    final events =
        bind.sessionStart(sessionId: sid, id: session.id).listen((msg) {
      if (msg is! EventToUI_Event || msg.field0 == 'close') return;
      final e = jsonDecode(msg.field0) as Map<String, dynamic>;
      switch (e['name']) {
        case 'peer_info':
          session.ffiModel.pi.version = e['version'];
          session.ffiModel.pi.platform = e['platform'] ?? '';
          if (!connected.isCompleted) connected.complete();
          break;
        case 'file_dir':
          model.receiveFileDir(e);
          break;
        case 'empty_dirs':
          try {
            onEmptyDirs?.call(jsonDecode(e['value'])['path']);
          } catch (_) {}
          model.receiveEmptyDirs(e);
          break;
        case 'update_folder_files':
          jobs.updateFolderFiles(e);
          break;
        case 'job_error':
          jobErrors.add('${e["err"]}');
          model.handleJobError(e);
          break;
        case 'job_done':
          unawaited(jobs.jobDone(e));
          break;
        case 'msgbox':
          print('Peer status ${e["type"]} ${e["title"]} ${e["text"]}'
              .replaceAll(RegExp(r'[0-9]{6,}'), '...'));
          if (e['type'] == 'error' && !connected.isCompleted) {
            connected.completeError(StateError('${e["text"]}'));
          }
          if (e['type'] == 'input-password') {
            unawaited(bind.sessionLogin(
                sessionId: sid,
                osUsername: '',
                osPassword: '',
                password: password,
                remember: false));
          }
          break;
      }
    });
    final from = model.remoteController;
    final to = model.localController;
    from.options.value.isWindows = Platform.isWindows;
    to.options.value.isWindows = Platform.isWindows;
    // Default pane settings: neither side shows hidden files.
    from.options.value.showHidden = false;
    to.options.value.showHidden = false;

    bool finished(JobProgress job) =>
        job.state == JobState.done || job.state == JobState.error;

    Future<(List<JobProgress>, Object?)> download(
        String parent, List<String> names, String dest) async {
      Directory(dest).createSync(recursive: true);
      expect(await from.openDirectory(parent), isTrue);
      expect(await to.openDirectory(dest), isTrue);
      final before = jobs.jobTable.length;
      for (final n in names) {
        from.selectedItems.add(
            from.directory.value.entries.singleWhere((f) => f.name == n));
      }
      Object? err;
      try {
        await from.sendFiles(from.selectedItems, to.directoryData());
      } catch (e) {
        err = e;
      }
      from.selectedItems.clear();
      return (jobs.jobTable.sublist(before), err);
    }

    Future<(List<JobProgress>, Object?)> upload(
        String parent, List<String> names, String dest) async {
      expect(await to.openDirectory(parent), isTrue);
      expect(await from.openDirectory(dest), isTrue);
      final before = jobs.jobTable.length;
      for (final n in names) {
        to.selectedItems
            .add(to.directory.value.entries.singleWhere((f) => f.name == n));
      }
      Object? err;
      try {
        await to.sendFiles(to.selectedItems, from.directoryData());
      } catch (e) {
        err = e;
      }
      to.selectedItems.clear();
      return (jobs.jobTable.sublist(before), err);
    }

    String flat(String s) => s.replaceAll('\r', '').replaceAll('\n', ' / ');

    Future<int?> scan(String path, bool hidden) async {
      final c = Completer<void>();
      onEmptyDirs = (p) {
        if (p == path && !c.isCompleted) c.complete();
      };
      final sw = Stopwatch()..start();
      await bind.sessionReadRemoteEmptyDirsRecursiveSync(
          sessionId: sid, path: path, includeHidden: hidden);
      try {
        await c.future.timeout(const Duration(seconds: 120));
        return sw.elapsedMilliseconds;
      } on TimeoutException {
        return null;
      } finally {
        onEmptyDirs = null;
      }
    }

    try {
      await connected.future.timeout(const Duration(seconds: 30));
      print('Connected to ${session.ffiModel.pi.platform} '
          '${session.ffiModel.pi.version} with ${env['TRANSFER_LIB']}');

      if (scenarios.contains('timeout')) {
        final a = j([root, 'a']);
        final big = j([a, 'big']);
        final home = env['REPRO_HOME'];
        if (home != null && home.isNotEmpty) {
          result('scan-ms home hidden=false ${await scan(home, false)}');
          result('scan-ms home hidden=true ${await scan(home, true)}');
        }
        final leaves = env['REPRO_LEAVES'] ?? '?';
        result('scan-ms big($leaves hidden dirs) hidden=false '
            '${await scan(big, false)}');
        result('scan-ms big($leaves hidden dirs) hidden=true '
            '${await scan(big, true)}');
        final dest = j([out.path, 'timeout']);
        final (newJobs, err) = await download(a, ['big', 'small'], dest);
        await waitUntil(() => newJobs.every(finished), const Duration(seconds: 60));
        final emptyDir = Directory(j([dest, 'small', 'empty']));
        await waitUntil(emptyDir.existsSync, const Duration(seconds: 40));
        result('timeout sendFiles-error=${err ?? "none"} '
            'jobs=${newJobs.map((x) => x.state.name).join("/")} '
            'small/empty=${emptyDir.existsSync()} '
            'small/file.txt=${File(j([dest, 'small', 'file.txt'])).existsSync()}');
      }

      Future<void> special(String name, String dir, String fifo) async {
        final parent = j([root, dir]);
        final dest = j([out.path, name]);
        jobErrors.clear();
        final sw = Stopwatch()..start();
        final (newJobs, err) = await download(parent, ['proj'], dest);
        final job = newJobs.single;
        final ok = await waitUntil(() => finished(job), const Duration(seconds: 20));
        if (ok) {
          result('$name state=${job.state.name} after=${sw.elapsed.inSeconds}s '
              'files=${countFiles(j([dest, 'proj']))}/20 '
              'job.err=${flat(job.err)} '
              'errors=${flat(jobErrors.join("|"))}');
          return;
        }
        // The job is stuck: check whether the rest of the session still answers.
        var probe = 'answered';
        try {
          final listed = await model.fileFetcher
              .fetchDirectory(parent, false, false)
              .timeout(const Duration(seconds: 10));
          probe = 'answered(${listed.entries.length})';
        } catch (e) {
          probe = 'no-answer(${e.runtimeType})';
        }
        result('$name stuck after 20s state=${job.state.name} '
            'files=${countFiles(j([dest, 'proj']))}/20 '
            'other-request-during-stall=$probe');
        if (fifo.isEmpty) return;
        // Unblock the peer: a writer lets its blocked open() return.
        final w = await Process.run('sh', ['-c', 'exec 3>"\$1"; exec 3>&-', 'x', fifo])
            .timeout(const Duration(seconds: 10));
        final ok2 = await waitUntil(() => finished(job), const Duration(seconds: 30));
        result('$name after-a-writer-opened-the-fifo(rc=${w.exitCode}) '
            'finished=$ok2 state=${job.state.name} '
            'files=${countFiles(j([dest, 'proj']))}/20 '
            'errors=${jobErrors.join("|")}');
      }

      Future<void> uploadSpecial(String name, String dir) async {
        final parent = j([root, dir]);
        final dest = j([root, 'updest-$build-$name']);
        Directory(dest).createSync(recursive: true);
        jobErrors.clear();
        final sw = Stopwatch()..start();
        final (newJobs, err) = await upload(parent, ['proj'], dest);
        final job = newJobs.single;
        final ok = await waitUntil(() => finished(job), const Duration(seconds: 30));
        result('$name finished=$ok state=${job.state.name} '
            'after=${sw.elapsed.inSeconds}s sendFiles-error=${err ?? "none"} '
            'files-at-peer=${countFiles(j([dest, 'proj']))}/20 '
            'job.err=${flat(job.err)} '
            'errors=${flat(jobErrors.join("|"))}');
      }

      if (scenarios.contains('unreadable')) {
        await special('hidden-unreadable', 'e', '');
      }
      if (scenarios.contains('upload-unreadable')) {
        await uploadSpecial('upload-unreadable', 'u');
      }
      if (scenarios.contains('upload-locked')) {
        await uploadSpecial('upload-locked', 'u');
      }
      if (scenarios.contains('socket')) {
        await special('hidden-socket', 'c', '');
      }
      if (scenarios.contains('locked')) {
        await special('hidden-locked', 'd', '');
      }
      if (scenarios.contains('fifo-visible')) {
        await special('visible-fifo', 'bv', j([root, 'bv', 'proj', 'fifo']));
      }
      if (scenarios.contains('fifo')) {
        await special('hidden-fifo', 'b', j([root, 'b', 'proj', '.fifo']));
      }
    } finally {
      await bind
          .sessionClose(sessionId: sid)
          .timeout(const Duration(seconds: 8), onTimeout: () {});
      unawaited(events.cancel());
      session.ffiModel.dispose();
      await out.delete(recursive: true);
    }
  }, timeout: const Timeout(Duration(minutes: 12)));
}
