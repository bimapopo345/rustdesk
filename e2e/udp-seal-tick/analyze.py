"""Classify every UDP datagram to/from the rendezvous port in a pcap: sealed kind or plaintext variant."""
import collections, struct, sys

NAMES = {6: 'register_peer', 7: 'register_peer_response', 8: 'punch_hole_request', 9: 'punch_hole',
         10: 'punch_hole_sent', 11: 'punch_hole_response', 12: 'fetch_local_addr', 13: 'local_addr',
         14: 'configure_update', 15: 'register_pk', 16: 'register_pk_response', 17: 'software_update',
         18: 'request_relay', 19: 'relay_response', 20: 'test_nat_request', 21: 'test_nat_response',
         22: 'peer_discovery', 23: 'online_request', 24: 'online_response', 25: 'key_exchange', 26: 'hc'}
KINDS = {1: 'SEALED hello', 2: 'SEALED welcome', 3: 'SEALED data->server', 4: 'SEALED data->client',
         5: 'SEALED cookie reply', 6: 'SEALED hello with cookie'}


def classify(p):
    if p[:3] == b'\x00RZ':
        return KINDS.get(p[4], 'SEALED ?') if len(p) > 4 and p[3] == 1 else 'SEALED bad-version'
    if not p:
        return 'empty'
    v = shift = 0
    for b in p[:5]:
        v |= (b & 0x7f) << shift
        shift += 7
        if b < 0x80:
            break
    if p == b'\x3a\x02\x10\x01':
        return 'PLAIN request_pk'  # a RegisterPeerResponse that asks for the key instead of registering
    return 'PLAIN ' + NAMES.get(v >> 3, 'field%d' % (v >> 3))


def datagrams(path, port=21116):
    f = open(path, 'rb')
    g = f.read(24)
    magic = struct.unpack('<I', g[:4])[0]
    endian, nano = ('<', magic == 0xa1b23c4d) if magic in (0xa1b2c3d4, 0xa1b23c4d) else ('>', False)
    link = struct.unpack(endian + 'I', g[20:24])[0]
    last = None
    while True:
        h = f.read(16)
        if len(h) < 16:
            return
        sec, frac, incl, _ = struct.unpack(endian + 'IIII', h)
        pkt = f.read(incl)
        # Ethernet, BSD loopback, raw IP (the Windows sniffer), Linux cooked v1 and v2
        off = {1: 14, 0: 4, 101: 0, 113: 16, 276: 20}.get(link, 14)
        if link == 1 and pkt[12:14] != b'\x08\x00':
            continue
        ip = pkt[off:]
        if len(ip) < 28 or ip[0] >> 4 != 4 or ip[9] != 17:
            continue
        ihl = (ip[0] & 15) * 4
        sport, dport = struct.unpack('>HH', ip[ihl:ihl + 4])
        if port not in (sport, dport):
            continue
        src, dst = '.'.join(map(str, ip[12:16])), '.'.join(map(str, ip[16:20]))
        t = sec + frac / (1e9 if nano else 1e6)
        # The "any" device shows a datagram once for each interface it crosses.
        if link in (113, 276):
            same = last is not None and last[1:] == (dport == port, ip[ihl + 8:]) and t - last[0] < 0.02
            last = (t, dport == port, ip[ihl + 8:])
            if same:
                continue
        yield t, '%s:%d' % (src, sport), '%s:%d' % (dst, dport), ip[ihl + 8:]


def report(path, ids=(), port=21116, anon=False, verbose=False, out=print):
    """Counts per direction and kind. With anon, addresses become client/server and nothing else is
    printed of them: a runner's log is public."""
    rows = list(datagrams(path, port))
    counts = collections.Counter()
    leaks = collections.Counter()
    if not rows:
        out('no datagrams')
        return counts, leaks
    t0 = rows[0][0]
    lines = []
    for t, s, d, p in rows:
        c = classify(p)
        to_server = d.endswith(':%d' % port)
        pair = ('client -> server' if to_server else 'server -> client') if anon else s.split(':')[0] + ' -> ' + d.split(':')[0]
        counts[(pair, c)] += 1
        for i in ids:
            if i in p:
                leaks[c] += 1
        lines.append('  %8.2f %-16s %4d %s' % (t - t0, pair if anon else s + ' -> ' + d, len(p), c))
    out('%d datagrams over %.1fs' % (len(rows), rows[-1][0] - t0))
    for (pair, c), n in sorted(counts.items()):
        out('  %-30s %-28s %d' % (pair, c, n))
    out('ID in payload: %s' % (dict(leaks) if leaks else 'none'))
    if verbose:
        for l in lines[:400]:
            out(l)
    return counts, leaks



def timeline(path, port):
    """(seconds since the client's first datagram, whether it went to the server, kind) for each datagram."""
    rows, zero = [], None
    for t, s, d, p in datagrams(path, port):
        up = d.endswith(':%d' % port)
        if zero is None:
            if not up:
                continue
            zero = t
        rows.append((t - zero, up, classify(p)))
    return rows


def main():
    args = sys.argv[1:]
    port = 21116
    if '-p' in args:
        i = args.index('-p'); port = int(args[i + 1]); del args[i:i + 2]
    flags = [a for a in args if a in ('-v', '--anon')]
    args = [a for a in args if a not in flags]
    report(args[0], [a.encode() for a in args[1:]], port, '--anon' in flags, '-v' in flags)


if __name__ == '__main__':
    main()
