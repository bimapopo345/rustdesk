#!/usr/bin/env python3
"""UDP seal probe e2e on a GitHub-hosted runner (Windows or macOS): a build of the branch against
rustdesk-server 1.1.16, which has no seal, and then against the PR's hbbs under the same key, as
after an upgrade of the server. Each start is timed from a capture of its datagrams, and a session
with a Linux peer follows.

  runner.py <secret.txt> <rustdesk executable> <out dir>

secret.txt: the servers' address, the password (also the control channel's token) and the servers'
key. None of them, and no ID, is printed or kept in <out dir>.
"""
import datetime, os, platform, re, socket, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from analyze import report, timeline

WIN = platform.system() == 'Windows'
IP, PW, KEY = open(sys.argv[1]).read().split()[:3]
APP, OUT = os.path.abspath(sys.argv[2]), os.path.abspath(sys.argv[3])
RAW = OUT + '-raw'
OSS, NEW = 42116, 41116
if WIN:
    CFG = os.path.join(os.environ['APPDATA'], 'RustDesk', 'config')
    LOGS = os.path.join(os.environ['APPDATA'], 'RustDesk', 'log')
else:
    CFG = os.path.expanduser('~/Library/Preferences/com.carriez.RustDesk')
    LOGS = os.path.expanduser('~/Library/Logs/RustDesk')
STATUS = os.path.join(CFG, 'RustDesk_status.toml')
for d in (OUT, RAW):
    os.makedirs(d, exist_ok=True)
T0 = time.time()
FAILS = []
MYID = ''
REG = ('PLAIN register_peer', 'PLAIN register_pk')
ANS = ('PLAIN register_peer_response', 'PLAIN register_pk_response', 'PLAIN request_pk')


def scrub(text):
    for secret in (IP, PW, KEY, MYID):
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


def write(name, text):
    with open(os.path.join(CFG, name), 'w', newline='\n') as f:
        f.write(text)


def configure(port, first):
    os.makedirs(CFG, exist_ok=True)
    if first:
        write('RustDesk.toml', "password = '%s'\n" % PW)
        if os.path.exists(STATUS):
            os.remove(STATUS)
    opts = {'custom-rendezvous-server': '%s:%d' % (IP, port), 'relay-server': '%s:%d' % (IP, port + 1),
            'key': KEY, 'enable-lan-discovery': 'N', 'enable-check-update': 'N', 'enable-hwcodec': 'N',
            'approve-mode': 'password', 'verification-method': 'use-permanent-password'}
    write('RustDesk2.toml', "rendezvous_server = ''\nnat_type = 0\nserial = 0\n\n[options]\n"
          + ''.join("%s = '%s'\n" % kv for kv in opts.items()))
    write('RustDesk_local.toml', "[options]\nenable-udp-punch = 'Y'\n")


def kept():
    """Whether the Status file keeps the servers' key as one whose hellos go unanswered."""
    try:
        m = re.search(r"^udp-seal-unanswered = '(.*)'", open(STATUS).read(), re.M)
    except OSError:
        return False
    return bool(m) and m.group(1) == KEY


def start(args, name):
    # Raw output stays out of <out dir>: the app prints its arguments, the password among them.
    f = open(os.path.join(RAW, name + '.out'), 'ab')
    return subprocess.Popen([APP] + args, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)


def kill(p):
    if WIN:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(p.pid)], capture_output=True)
    else:
        p.kill()
    time.sleep(2)


def kill_all():
    if WIN:
        subprocess.run(['taskkill', '/F', '/T', '/IM', os.path.basename(APP)], capture_output=True)
    else:
        ps = subprocess.run(['ps', '-axo', 'pid=,comm='], capture_output=True, text=True).stdout
        for line in ps.splitlines():
            pid, _, comm = line.strip().partition(' ')
            if comm.strip().endswith('/Contents/MacOS/RustDesk'):
                try:
                    os.kill(int(pid), 9)
                except OSError:
                    pass
    time.sleep(3)


def get_id():
    for _ in range(6):
        try:
            r = subprocess.run([APP, '--get-id'], capture_output=True, text=True, timeout=60)
            m = re.search(r'\b(\d{6,12})\b', r.stdout)
            if m:
                return m.group(1)
        except subprocess.TimeoutExpired:
            pass
        time.sleep(5)
    return ''


def sniff_start(port, name):
    pcap = os.path.join(RAW, name + '.pcap')
    stop = pcap + '.stop'
    if WIN:
        p = subprocess.Popen([sys.executable, os.path.join(HERE, 'sniff.py'), IP, str(port), pcap, stop])
    else:
        route = subprocess.run(['route', '-n', 'get', IP], capture_output=True, text=True).stdout
        iface = re.search(r'interface: (\S+)', route).group(1)
        p = subprocess.Popen(['sudo', 'tcpdump', '-i', iface, '-U', '-w', pcap, 'udp', 'port', str(port)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    return p, pcap, stop


def readable(pcap):
    if not WIN:
        subprocess.run(['sudo', 'chmod', '644', pcap], capture_output=True)
    return pcap


def sniff_stop(handle):
    p, pcap, stop = handle
    if WIN:
        open(stop, 'w').close()
    else:
        subprocess.run(['sudo', 'pkill', '-INT', '-x', 'tcpdump'])
    try:
        p.wait(15)
    except subprocess.TimeoutExpired:
        p.kill()
    return readable(pcap)


def logged(pattern, since):
    """Log lines with `pattern` written after `since`."""
    hits = []
    for root, _, files in os.walk(LOGS):
        for n in files:
            path = os.path.join(root, n)
            try:
                if os.path.getmtime(path) < since:
                    continue
                for line in open(path, errors='replace'):
                    if pattern not in line:
                        continue
                    m = re.match(r'\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+ ([+-]\d\d:\d\d)\]', line)
                    if m and datetime.datetime.fromisoformat(m.group(1) + m.group(2)).timestamp() < since - 1:
                        continue
                    hits.append(line.strip())
            except OSError:
                pass
    return hits


def session_in(peer, label):
    answer = ctl('session %s %s' % (peer, MYID))
    check(label, 'Received first video frame' in answer, answer)


def session_out(peer, label):
    host = ctl('hostid ' + peer)
    if not re.fullmatch(r'\d{6,12}', host):
        check(label, False, 'no host ID from the control channel')
        return
    since = time.time()
    p = start(['--connect', host, '--password', PW], 'connect-' + peer)
    ok = False
    for _ in range(90):
        time.sleep(1)
        if logged('Received first video frame', since):
            ok = True
            break
    how = sorted(set(re.sub(r'.*?\S+ used to establish', 'used to establish', l) for l in logged('used to establish', since)))
    check(label, ok, '; '.join(how) or 'no connection line logged')
    time.sleep(3)
    kill(p)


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


def phase(tag, name, port, first, wait, expect, peer_in=None, peer_out=None, sealed=False):
    global MYID
    log('--- %s' % name)
    kill_all()
    configure(port, first)
    handle = sniff_start(port, tag)
    start(['--server'], 'server-' + tag)
    time.sleep(wait)
    MYID = get_id()
    check('%s: the host has an ID' % name, bool(MYID))
    rows = timeline(readable(handle[1]), port)
    for t, up, kind in rows[:10]:
        log('  %+6.1f s  %s %s' % (t, '->' if up else '<-', kind))
    expect(name, rows)
    if peer_in:
        session_in(peer_in, '%s: session from a Linux peer to this host' % name)
    if peer_out:
        session_out(peer_out, '%s: session from this client to a Linux peer' % name)
    time.sleep(10)
    kill_all()
    pcap = sniff_stop(handle)
    lines = []
    counts, leaks = report(pcap, [MYID.encode()] if MYID else [], port, anon=True, verbose=True, out=lines.append)
    with open(os.path.join(OUT, tag + '-udp.txt'), 'w') as f:
        f.write(scrub('\n'.join(lines)) + '\n')
    for line in lines:
        if line.startswith('  ') and not line.startswith('   '):
            log(line)
    if sealed:
        # A controller asks the server which UDP port it is seen at (TestNatRequest) before a UDP
        # punch, in plaintext as on master: it names no device.
        plain = sorted(set(c for (pair, c) in counts if c.startswith('PLAIN') and 'test_nat' not in c))
        check('%s: nothing of the registration or the pushes in plaintext over the whole start' % name, not plain, ', '.join(plain))
        check('%s: the ID is in no datagram' % name, bool(MYID) and not leaks, 'in %s' % sorted(leaks))


log('%s %s %s; python %s' % (platform.system(), platform.release(), platform.machine(), platform.python_version()))
log('control channel: %s' % ctl('note %s start' % platform.system()))
phase('1-first', 'first start, a server without the seal', OSS, True, 40, expect_first_start, peer_in='lxs')
phase('2-restart', 'restart on it', OSS, False, 30, expect_restart_kept, peer_out='lxs')
phase('3-upgraded', 'the same key on a server that seals', NEW, False, 40, expect_upgraded, peer_in='lxn')
phase('4-sealed', 'restart on it', NEW, False, 30, expect_restart_sealed, peer_out='lxn', sealed=True)
ctl('note %s done, %d failed' % (platform.system(), len(FAILS)))
log('%d checks failed%s' % (len(FAILS), ': ' + '; '.join(FAILS) if FAILS else ''))
sys.exit(1 if FAILS else 0)
