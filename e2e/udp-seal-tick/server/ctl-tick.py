#!/usr/bin/env python3
"""Control channel between a runner job and the Linux peers here. One line in, one answer out:
  <token> hostid <peer>          the ID of Linux peer <peer>
  <token> session <peer> <id>    open a session from <peer> to <id>, answer what its log says
  <token> note <text>            a line for the event log
Sessions run one at a time: the peers are shared by every job."""
import re, socketserver, subprocess, threading, time

D = '/home/ubuntu/rd-verify-tc'
TOKEN = open(D + '/run/pw').read().strip()
PEERS = ('lxn', 'lxs')
LOCK = threading.Lock()


def sh(cmd, timeout):
    try:
        r = subprocess.run(['bash', '-c', '. %s/us-lib.sh; %s' % (D, cmd)], capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return 'timeout'


def answer(line, who):
    parts = line.split()
    if len(parts) < 2 or parts[0] != TOKEN:
        return 'no'
    cmd, args = parts[1], parts[2:]
    if cmd == 'note':
        sh('ev "note %s: %s"' % (who, re.sub(r'[^A-Za-z0-9 _.:=,+-]', '', ' '.join(args))[:200]), 10)
        return 'ok'
    if cmd == 'hostid' and len(args) == 1 and args[0] in PEERS:
        return sh('peer_id %s' % args[0], 20)
    if cmd == 'session' and len(args) == 2 and args[0] in PEERS and re.fullmatch(r'[0-9]{6,12}', args[1]):
        with LOCK:
            out = sh('connect_id %s %s; sleep 2; winshot %s %s-%d >/dev/null; hangup %s >/dev/null'
                     % (args[0], args[1], args[0], args[0], time.time(), args[0]), 150)
        lines = [l for l in out.splitlines() if 'connect ' not in l and not re.fullmatch(r'[0-9a-f]{64}', l.strip())]
        return ' | '.join(lines) or 'nothing logged'
    return 'bad request'


class H(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(150)
        line = self.rfile.readline(400).decode('ascii', 'replace').strip()
        self.wfile.write((answer(line, self.client_address[0].rsplit('.', 1)[-1]) + '\n').encode())


socketserver.ThreadingTCPServer.allow_reuse_address = True
socketserver.ThreadingTCPServer(('0.0.0.0', 41120), H).serve_forever()
