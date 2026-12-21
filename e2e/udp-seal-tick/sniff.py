"""Windows: every UDP datagram to or from <server ip>:<port>, as a raw-IP pcap, until <stop file> exists."""
import os, socket, struct, sys, time

ip, port, out, stop = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
probe.connect((ip, port))
local = probe.getsockname()[0]
probe.close()
s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_IP)
s.bind((local, 0))
s.setsockopt(socket.IPPROTO_IP, socket.IP_HDRINCL, 1)
s.ioctl(socket.SIO_RCVALL, socket.RCVALL_ON)
s.settimeout(0.5)
srv = socket.inet_aton(ip)
with open(out, 'wb') as f:
    f.write(struct.pack('<IHHiIII', 0xa1b2c3d4, 2, 4, 0, 0, 65535, 101))
    f.flush()
    while not os.path.exists(stop):
        try:
            p = s.recv(65535)
        except socket.timeout:
            continue
        if len(p) < 28 or p[9] != 17 or srv not in (p[12:16], p[16:20]):
            continue
        ihl = (p[0] & 15) * 4
        if port not in struct.unpack('>HH', p[ihl:ihl + 4]):
            continue
        t = time.time()
        f.write(struct.pack('<IIII', int(t), int(t % 1 * 1e6), len(p), len(p)) + p)
        f.flush()
