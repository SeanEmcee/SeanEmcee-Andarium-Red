"""One public, credential-free source transaction. No Modal access or checkout."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import resource
import select
import shutil
import signal
import socket
import ssl
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import andarium_v5_build_tools as project
from andarium_v5_build_tools import need, left, CAP, BODY_CAP, MiB, GiB, STOP

# The receive window and socket buffers are individually verified below.
# Reserve much more than a read grant, two local socket queues and TLS records.
GRANT = 512 * 1024
PENDING = 32 * MiB
UNCERTAINTY = 128 * MiB
MAX_STEP = 16 * MiB
MAX_LAG = 8 * MiB


def snapshot():
    ns = os.stat('/proc/self/ns/net').st_ino
    rows = {}
    for line in Path('/proc/net/dev').read_text().splitlines()[2:]:
        name, fields = line.split(':')
        name = name.strip()
        if name == 'lo':
            continue
        data = list(map(int, fields.split()))
        need(len(data) == 16 and name not in rows, 'invalid interface counts')
        idx = int((Path('/sys/class/net') / name / 'ifindex').read_text())
        rows[name] = (idx, data[0], data[8], data[1], data[9])
    need(rows and os.stat('/proc/self/ns/net').st_ino == ns, 'missing or changing interfaces')
    return ns, rows


class Meter:
    def __init__(self):
        self.last = snapshot()
        self.rx = self.tx = self.packets = self.peak = self.count = 0
        self.tcp = self.gap = self.grants = 0
        self.when = time.monotonic()
        self.active = None

    def watch(self, peer):
        need(self.active is None and peer.family == socket.AF_INET
             and peer.type == socket.SOCK_STREAM, 'unexpected transport')
        need(0 < peer.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF) <= 262144
             and 0 < peer.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF) <= 262144
             and 0 < peer.getsockopt(socket.IPPROTO_TCP, socket.TCP_WINDOW_CLAMP) <= 65536,
             'unbounded socket')
        self.active = peer
        need(self.tcp_read() == 0, 'socket already used')

    def tcp_read(self):
        if self.active is None:
            return 0
        # Linux UAPI tcp_info.tcpi_bytes_received, verified on the x86_64 runner.
        raw = self.active.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 136)
        need(len(raw) == 136, 'TCP accounting unavailable')
        return struct.unpack_from('=Q', raw, 128)[0]

    def sample(self, *, admission=False):
        ns, rows = snapshot()
        old_ns, old = self.last
        now = time.monotonic()
        need(old_ns == ns and rows.keys() == old.keys(), 'interface change')
        step = 0
        for name, (idx, rx, tx, r, t) in rows.items():
            i, a, b, c, d = old[name]
            need(i == idx and rx >= a and tx >= b and r >= c and t >= d, 'counter drift')
            step += rx - a + tx - b
            self.rx += rx - a
            self.tx += tx - b
            self.packets += r - c + t - d
        self.peak = max(self.peak, step)
        self.gap = max(self.gap, now - self.when)
        self.count += 1
        self.when, self.last = now, (ns, rows)
        need(self.gap <= 1 and self.peak <= MAX_STEP, 'observation delayed or burst too large')
        transport = self.tcp + self.tcp_read()
        need(transport <= self.rx + MAX_LAG, 'interface coverage lag')
        # Include unrelated traffic, use higher independent receive measurement,
        # add a packet allowance even when the interface includes framing.
        self.charged = max(self.rx, transport) + self.tx + 128 * self.packets
        need(self.charged < STOP and self.charged + PENDING + UNCERTAINTY <= CAP,
             'traffic early stop')
        if admission:
            need(self.charged + BODY_CAP + 256*MiB + PENDING + UNCERTAINTY <= CAP,
                 'insufficient capacity before request')

    def finish_socket(self, minimum, end):
        self.sample()
        received = self.tcp_read()
        need(0 < minimum <= received and self.tx > 0, 'socket coverage incomplete')
        self.tcp += received
        self.active.close()
        self.active = None
        settle = min(end, time.monotonic() + 2)
        while self.rx < self.tcp:
            left(settle)
            time.sleep(.025)
            self.sample()
        self.sample()
        print('COVERED', minimum, 'TCP_RX', received, 'INTERFACE', self.rx, self.tx, flush=True)

    def report(self):
        return dict(interface_rx=self.rx, interface_tx=self.tx, packets=self.packets,
                    tcp_rx=self.tcp, accounted=self.charged, uncertainty=UNCERTAINTY,
                    pending=PENDING, ceiling=CAP, physical_wire_guaranteed=False,
                    peak_step=self.peak, max_gap=self.gap, observations=self.count,
                    grants=self.grants, grant_bytes=GRANT)


class GuardedTLS(ssl.SSLSocket):
    def recv_into(self, buffer, nbytes=None, flags=0):
        if not getattr(self, 'credit', 0):
            self.context.ask(b'G')
            self.credit = GRANT
        size = min(nbytes or len(buffer), self.credit, 65536)
        n = super().recv_into(buffer, size, flags)
        self.credit -= n
        return n


def acquire(channel, work, end, pins):
    def ask(message):
        channel.sendall(message)
        need(channel.recv(1) == b'Y', 'no receive grant')

    def register(peer):
        socket.send_fds(channel, [b'S'], [peer.fileno()])
        need(channel.recv(1) == b'Y', 'socket refused')

    def before_pack(record):
        ask(b'P' + str(record['capability_bytes']).encode())

    ask(b'D')
    ctx = ssl.create_default_context()
    ctx.sslsocket_class = GuardedTLS
    ctx.ask, ctx.register = ask, register
    ip = socket.getaddrinfo(project.HOST, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    need(ipaddress.ip_address(ip).is_global, 'public address required')
    transfer = project.fetch_http(work, pins, end, host=project.HOST, project=project.PROJECT,
                                  ip=ip, port=443, ctx=ctx, before_pack=before_pack)
    need(transfer['shallow'], 'shallow boundary missing')
    (work / 'transfer.json').write_text(json.dumps(transfer, sort_keys=True))
    ask(b'F' + str(transfer['protocol_response_bytes']).encode())


def supervise(channel, end, meter):
    state = b'D'
    while True:
        left(end)
        meter.sample()
        if not select.select([channel], [], [], .05)[0]:
            continue
        data, fds, flags, _ = socket.recv_fds(channel, 64, 1)
        need(data and not flags and len(fds) == int(data == b'S'), 'worker disconnected or framing invalid')
        if data == b'D' and state == b'D':
            meter.sample(admission=True)
            state = b'GET'
        elif data == b'S' and state in (b'GET', b'POST'):
            meter.watch(socket.socket(fileno=fds[0]))
            meter.sample(admission=True)
            state = b'P' if state == b'GET' else b'F'
        elif data == b'G' and state in (b'P', b'F'):
            meter.sample()
            meter.grants += 1
            need(meter.grants * GRANT <= BODY_CAP + 16*MiB, 'HTTP framing limit')
        elif state in (b'P', b'F') and data[:1] == state:
            n = int(data[1:])
            need(0 < n <= (65536 if state == b'P' else BODY_CAP), 'response limit')
            meter.finish_socket(n, end)
            if state == b'F':
                need(meter.grants >= 2 and meter.grants * GRANT >= n, 'unmetered stream')
                channel.sendall(b'Y')
                return
            meter.sample(admission=True)
            state = b'POST'
        else:
            raise ValueError('invalid transaction sequence')
        channel.sendall(b'Y')


def run():
    start = time.monotonic()
    end = start + 840
    env = os.environ
    need(env.get('GITHUB_RUN_ATTEMPT') == '1' and env.get('HOST_TYPE') == 'github-hosted'
         and env.get('GITHUB_REPOSITORY_ID') == '1464535596'
         and env.get('GITHUB_REF') == 'refs/heads/build/andarium-v5-guest-20261218'
         and env.get('RUNNER_ARCH') == 'X64' and env.get('GITHUB_JOB') == 'recover'
         and not any(k.startswith('MODAL_') or k in ('GITHUB_TOKEN','GH_TOKEN') for k in env),
         'incorrect recovery environment')
    pins = project.production_pins()
    work = Path(env['RUNNER_TEMP']) / 'source-scratch' / 'andarium-input'
    need(os.path.ismount(work.parent) and 2*GiB <= shutil.disk_usage(work.parent).total <= 4*GiB,
         'bounded scratch mount required')
    work.mkdir(mode=0o700)
    need(shutil.disk_usage(work).free >= 2 * GiB, 'scratch too small')
    resource.setrlimit(resource.RLIMIT_FSIZE, (BODY_CAP, BODY_CAP))
    meter = Meter()
    parent, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    pid = os.fork()
    if not pid:
        parent.close()
        try:
            acquire(child, work, end, pins)
        except BaseException:
            import traceback
            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    child.close()
    try:
        supervise(parent, end, meter)
    except BaseException:
        os.kill(pid, signal.SIGKILL)
        raise
    finally:
        parent.close()
        if meter.active is not None:
            meter.active.close()
        status = os.waitpid(pid, 0)[1]
    need(status == 0, 'unsuccessful acquisition')
    for _ in range(10):
        time.sleep(.05)
        meter.sample()
    transfer = json.loads((work / 'transfer.json').read_bytes())
    print('ACQUISITION', json.dumps(meter.report()), flush=True)
    print('PACK', transfer['pack_bytes'], transfer['pack_sha256'], flush=True)
    proof = project.index_and_verify(work, work/'incoming.pack', pins, transfer, end)
    proof.update(transfer=transfer, measurement=meter.report(), source=env['GITHUB_SHA'],
                 elapsed_seconds=time.monotonic()-start)
    pack, = (work/'recovered.git/objects/pack').glob('*.pack')
    with pack.open('rb') as stream:
        need(hashlib.file_digest(stream, 'sha256').hexdigest() == transfer['pack_sha256'], 'disk pack differs')
    left(end)
    receipt = json.dumps(proof, sort_keys=True, separators=(',', ':')).encode() + b'\n'
    (work/'receipt.json').write_bytes(receipt)
    print('VERIFIED', proof['revision'], proof['root'], proof['unique_blobs'], proof['logical_blob_bytes'],
          proof['inventory_sha256'], proof['native_git_fsck'], 'RECEIPT', project.sha(receipt), flush=True)


if __name__ == '__main__':
    run()
