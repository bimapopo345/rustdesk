#!/usr/bin/env python3
"""UDP seal probe e2e on an Android emulator of a GitHub-hosted runner: a build of the branch as the
controlled side, registered at rustdesk-server 1.1.16, which has no seal, and then at the PR's hbbs
under the same key, as after an upgrade of the server. Each start is timed from a capture of its
datagrams, and a session from a Linux peer follows.

  android.py <secret.txt> <apk> <out dir>

secret.txt is the one runner.py takes. Nothing of it, and no ID, is printed or kept in <out dir>;
screenshots and UI dumps, which show the ID, go to <out dir>-raw for secret.sh to seal.
"""
import os, re, socket, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from analyze import report, timeline
from ui import center, label, nodes

IP, PW, KEY = open(sys.argv[1]).read().split()[:3]
APK, OUT = os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3])
RAW = OUT + '-raw'
PKG = 'com.carriez.flutter_hbb'
DATA = '/data/user/0/%s/app_flutter' % PKG
for d in (OUT, RAW):
    os.makedirs(d, exist_ok=True)
T0 = time.time()
FAILS = []
MYID = ''
STEP = 0
OSS, NEW = 42116, 41116
REG = ('PLAIN register_peer', 'PLAIN register_pk')
ANS = ('PLAIN register_peer_response', 'PLAIN register_pk_response', 'PLAIN request_pk')


def scrub(text):
    for secret in (IP, PW, KEY, MYID, ' '.join(re.findall('...?', MYID)) if MYID else ''):
        if secret:
            text = text.replace(secret, '<redacted>')
    return text


def log(msg):
    line = scrub('%7.1f %s' % (time.time() - T0, msg))
    print(line, flush=True)
    with open(os.path.join(OUT, 'timeline.txt'), 'a') as f:
        f.write(line + '\n')


def check(name, ok, detail=''):
    log('%s %s%s' % ('PASS' if ok else 'FAIL', name, ' - ' + detail if detail else ''))
    if not ok:
        FAILS.append(name)


def ctl(cmd, timeout=170):
    try:
        s = socket.create_connection((IP, 41120), timeout=20)
        s.settimeout(timeout)
        s.sendall(('%s %s\n' % (PW, cmd)).encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        return data.decode('utf-8', 'replace').strip()
    except OSError as e:
        return 'control channel failed: %s' % type(e).__name__


def adb(*args, timeout=120):
    try:
        return subprocess.run(('adb',) + args, capture_output=True, text=True, errors='replace', timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return ''


def sh(cmd, timeout=120):
    return adb('shell', cmd, timeout=timeout)


def dump():
    xml = os.path.join(RAW, 'cur.xml')
    for _ in range(3):
        if os.path.exists(xml):
            os.remove(xml)
        sh('uiautomator dump /sdcard/ui.xml', timeout=40)
        adb('pull', '/sdcard/ui.xml', xml, timeout=40)
        try:
            return nodes(xml)
        except Exception:
            time.sleep(1)
    return []


def keep(ns, tag):
    """The screen and its labels, for the sealed archive only."""
    global STEP
    STEP += 1
    base = os.path.join(RAW, '%02d-%s' % (STEP, tag))
    with open(base + '.txt', 'w') as f:
        for n in ns:
            f.write('%s click=%d en=%d %s "%s"\n' % (n['b'], n['click'], n['enabled'], n['cls'].split('.')[-1], label(n)))
    with open(base + '.png', 'wb') as f:
        f.write(subprocess.run(['adb', 'exec-out', 'screencap', '-p'], capture_output=True, timeout=60).stdout)


def find(ns, rx, lowest=False):
    hits = [n for n in ns if n['enabled'] and re.search(rx, label(n))]
    if not hits:
        return None
    return center(max(hits, key=lambda n: n['b'][1]) if lowest else hits[0])


def tap(xy):
    sh('input tap %d %d' % xy)


# What a first start of the service asks, in the order to answer when several show. A capture
# request offers "A single app" first; "Start" is there only once "Entire screen" is chosen.
ANSWERS = [r'^I Agree$', r'^Choose folder$', r'^USE THIS FOLDER$', r'^(ALLOW|Allow)$', r'^Skip$', r'^(Start now|Start)$',
           r'^Entire screen$', r'^A single app$', r'^(OK|Ok)$', r'^(Wait|Got it|Accept|Continue|While using the app)$']


def start_service(tag):
    sh('monkey -p %s -c android.intent.category.LAUNCHER 1' % PKG)
    time.sleep(12)
    end = time.time() + 240
    running = 0
    while time.time() < end:
        ns = dump()
        labels = [label(n) for n in ns]
        if any("Launcher isn't responding" in l for l in labels) and find(ns, r'^Close app$'):
            log('  %s: closing the launcher, which is not responding' % tag)
            tap(find(ns, r'^Close app$'))
            time.sleep(8)
            continue
        on = any(re.search(r'^Stop service$', l) for l in labels)
        hit = next((rx for rx in ANSWERS if find(ns, rx)), None)
        if on and not hit:
            running += 1
            if running >= 2:
                keep(ns, tag + '-running')
                return True
            time.sleep(2)
            continue
        if hit:
            log('  %s: answering "%s"' % (tag, [l for l in labels if re.search(hit, l)][0]))
            keep(ns, tag + '-dialog')
            tap(find(ns, hit))
        elif find(ns, r'^Start service$'):
            log('  %s: Start service' % tag)
            keep(ns, tag + '-start')
            tap(find(ns, r'^Start service$'))
        elif find(ns, r'^Share screen', lowest=True):
            tap(find(ns, r'^Share screen', lowest=True))
        else:
            keep(ns, tag + '-unknown')
            # A Settings page the app opened: back to the app. Any other screen is left alone.
            if 'com.android.settings' in sh('dumpsys window | grep mCurrentFocus'):
                sh('input keyevent 4')
        time.sleep(3)
    keep(dump(), tag + '-timeout')
    return False


def uid():
    return sh('stat -c %%u /data/user/0/%s' % PKG).strip()


def put(name, text):
    local = os.path.join(RAW, 'push-' + name)
    with open(local, 'w', newline='\n') as f:
        f.write(text)
    adb('push', local, '/data/local/tmp/' + name)
    os.remove(local)
    u = uid()
    sh('cp /data/local/tmp/%s %s/%s && rm /data/local/tmp/%s && chown %s:%s %s/%s && chmod 600 %s/%s && restorecon %s/%s'
       % (name, DATA, name, name, u, u, DATA, name, DATA, name, DATA, name))


def configure(port, first):
    if first:
        sh('rm -f %s/RustDesk_status.toml' % DATA)
        cur = sh('cat %s/RustDesk.toml 2>/dev/null' % DATA)
        lines = [l for l in cur.splitlines() if not l.startswith('password')]
        put('RustDesk.toml', "password = '%s'\n" % PW + '\n'.join(lines) + '\n')
    opts = {'custom-rendezvous-server': '%s:%d' % (IP, port), 'relay-server': '%s:%d' % (IP, port + 1),
            'key': KEY, 'enable-lan-discovery': 'N', 'enable-check-update': 'N', 'enable-hwcodec': 'N',
            'approve-mode': 'password', 'verification-method': 'use-permanent-password'}
    put('RustDesk2.toml', "rendezvous_server = ''\nnat_type = 0\nserial = 0\n\n[options]\n"
        + ''.join("%s = '%s'\n" % kv for kv in opts.items()))
    log('  config: %s' % ' '.join(sh('ls -Z %s/RustDesk2.toml' % DATA).split()[:1]))


def my_id():
    m = re.search(r"^id = '(\d{6,12})'", sh('cat %s/RustDesk.toml' % DATA), re.M)
    if m:
        return m.group(1)
    for n in dump():
        m = re.search(r'^ID\n([\d ]{6,16})$', label(n), re.M)
        if m:
            return m.group(1).replace(' ', '')
    return ''


def sniff_start(port, name):
    pcap = os.path.join(RAW, name + '.pcap')
    p = subprocess.Popen(['sudo', 'tcpdump', '-i', 'any', '-U', '-w', pcap, 'udp', 'port', str(port)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    return p, pcap


def sniff_stop(handle):
    p, pcap = handle
    subprocess.run(['sudo', 'pkill', '-INT', '-x', 'tcpdump'])
    try:
        p.wait(15)
    except subprocess.TimeoutExpired:
        p.kill()
    subprocess.run(['sudo', 'chmod', '644', pcap])
    return pcap


def kept():
    """Whether the Status file keeps the servers' key as one whose hellos go unanswered."""
    m = re.search(r"^udp-seal-unanswered = '(.*)'", sh('cat %s/RustDesk_status.toml 2>/dev/null' % DATA), re.M)
    return bool(m) and m.group(1) == KEY


def session_in(peer, label_):
    answer = ctl('session %s %s' % (peer, MYID))
    check(label_, 'Received first video frame' in answer, answer)
    keep(dump(), 'after-' + peer)


def at(rows, up, kinds):
    return next((t for t, u, k in rows if u == up and k in kinds), None)


def secs(v):
    return 'never' if v is None else '%.1f s' % v


def expect_first_start(name, rows):
    reg = at(rows, True, REG)
    hellos = [t for t, u, k in rows if u and k == 'SEALED hello' and (reg is None or t < reg)]
    check('%s: two hellos go first, a tick apart' % name, len(hellos) == 2 and 0.7 <= hellos[1] - hellos[0] <= 1.6,
          'hellos at %s' % ', '.join('%.1f s' % t for t in hellos))
    check('%s: the first registration goes two ticks in' % name, reg is not None and reg <= 3.0, 'at %s' % secs(reg))
    ans = at(rows, False, ANS)
    check('%s: the server answers it in plaintext, and no hello' % name,
          ans is not None and not any(k.startswith('SEALED') for t, u, k in rows if not u), 'answer at %s' % secs(ans))
    check('%s: the key is kept as one whose hellos go unanswered' % name, kept())


def expect_restart_kept(name, rows):
    check('%s: the first datagram is a registration' % name, bool(rows) and rows[0][2] in REG, rows[0][2] if rows else 'none')
    hello = at(rows, True, ('SEALED hello',))
    check('%s: a hello goes beside it' % name, hello is not None and hello <= 0.5, 'at %s' % secs(hello))
    ans = at(rows, False, ANS)
    check('%s: the server answers the registration' % name, ans is not None and ans <= 1.5, 'at %s' % secs(ans))
    check('%s: the key stays kept' % name, kept())


def expect_upgraded(name, rows):
    check('%s: the first datagram is a registration, the key being kept' % name, bool(rows) and rows[0][2] in REG,
          rows[0][2] if rows else 'none')
    hello = at(rows, True, ('SEALED hello',))
    check('%s: a hello goes beside it' % name, hello is not None and hello <= 0.5, 'at %s' % secs(hello))
    welcome = at(rows, False, ('SEALED welcome',))
    check('%s: the server answers the hello' % name, welcome is not None and welcome <= 3.0, 'welcome at %s' % secs(welcome))
    late = sorted(set(k for t, u, k in rows if u and k in REG and welcome is not None and t > welcome + 1.0))
    check('%s: no registration goes in plaintext after the welcome' % name, welcome is not None and not late, ', '.join(late))
    check('%s: sealed data goes both ways' % name, at(rows, True, ('SEALED data->server',)) is not None
          and at(rows, False, ('SEALED data->client',)) is not None)
    check('%s: the kept key is cleared' % name, not kept())


def expect_restart_sealed(name, rows):
    check('%s: the first datagram is a hello' % name, bool(rows) and rows[0][2] == 'SEALED hello', rows[0][2] if rows else 'none')
    welcome = at(rows, False, ('SEALED welcome',))
    check('%s: the server answers it' % name, welcome is not None and welcome <= 3.0, 'welcome at %s' % secs(welcome))
    check('%s: sealed data goes both ways' % name, at(rows, True, ('SEALED data->server',)) is not None
          and at(rows, False, ('SEALED data->client',)) is not None)
    check('%s: no key is kept' % name, not kept())


def phase(tag, name, port, first, wait, expect, peer_in, sealed=False):
    global MYID
    log('--- %s' % name)
    sh('am force-stop ' + PKG)
    time.sleep(2)
    configure(port, first)
    handle = sniff_start(port, tag)
    up_ = start_service(tag)
    check('%s: the service started' % name, up_)
    time.sleep(wait)
    MYID = my_id()
    check('%s: the host has an ID' % name, bool(MYID))
    subprocess.run(['sudo', 'chmod', '644', handle[1]], capture_output=True)
    rows = timeline(handle[1], port)
    for t, up, kind in rows[:10]:
        log('  %+6.1f s  %s %s' % (t, '->' if up else '<-', kind))
    expect(name, rows)
    session_in(peer_in, '%s: session from a Linux peer to this host' % name)
    time.sleep(15)
    pcap = sniff_stop(handle)
    lines = []
    counts, leaks = report(pcap, [MYID.encode()] if MYID else [], port, anon=True, verbose=True, out=lines.append)
    with open(os.path.join(OUT, tag + '-udp.txt'), 'w') as f:
        f.write(scrub('\n'.join(lines)) + '\n')
    for line in lines:
        if line.startswith('  ') and not line.startswith('   '):
            log(line)
    if sealed:
        plain = sorted(set(c for (pair, c) in counts if c.startswith('PLAIN') and 'test_nat' not in c))
        check('%s: nothing of the registration or the pushes in plaintext over the whole start' % name, not plain, ', '.join(plain))
        check('%s: the ID is in no datagram' % name, bool(MYID) and not leaks, 'in %s' % sorted(leaks))


adb('wait-for-device')
log('Android %s, API %s, %s' % (sh('getprop ro.build.version.release').strip(), sh('getprop ro.build.version.sdk').strip(),
                                sh('getprop ro.product.cpu.abi').strip()))
log('control channel: %s' % ctl('note Android start'))
sh('settings put secure immersive_mode_confirmations confirmed')
adb('root')
time.sleep(3)
adb('wait-for-device')
# The launcher of a just-booted emulator stalls under load; let it settle before anything starts.
time.sleep(45)
log('install: %s' % adb('install', '-r', APK, timeout=300).strip().splitlines()[-1:])
# Granted here, so the start asks for neither: the overlay one opens a Settings page.
for grant in ('pm grant %s android.permission.POST_NOTIFICATIONS', 'appops set %s SYSTEM_ALERT_WINDOW allow',
              'appops set %s PROJECT_MEDIA allow'):
    sh(grant % PKG)
# A first start makes the data directory; the config goes in before the service ever runs.
sh('monkey -p %s -c android.intent.category.LAUNCHER 1' % PKG)
time.sleep(20)
ns = dump()
keep(ns, 'first-launch')
if find(ns, r'^Close app$'):
    tap(find(ns, r'^Close app$'))
    time.sleep(8)
phase('1-first', 'first start, a server without the seal', OSS, True, 40, expect_first_start, 'lxs')
phase('2-restart', 'restart on it', OSS, False, 30, expect_restart_kept, 'lxs')
phase('3-upgraded', 'the same key on a server that seals', NEW, False, 40, expect_upgraded, 'lxn')
phase('4-sealed', 'restart on it', NEW, False, 30, expect_restart_sealed, 'lxn', sealed=True)
ctl('note Android done, %d failed' % len(FAILS))
log('%d checks failed%s' % (len(FAILS), ': ' + '; '.join(FAILS) if FAILS else ''))
sys.exit(1 if FAILS else 0)
