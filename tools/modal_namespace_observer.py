"""Offline Linux namespace probe, never an SDK adapter or live admission gate.
The parent samples a fixed worker's kernel counters, not worker-reported bytes.
Only loopback traffic is permitted; no external route or credentials are used.
"""
import ctypes as C
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from modal_volume_inspection_contract import PHASES, INSPECTION, uint


class ObservationError(ValueError):
    pass


def sample(pid, expected=None):
    root = Path('/proc') / str(pid)
    def identity():
        stat = (root / 'stat').read_text().rsplit(')', 1)[1].split()
        return (os.stat(root / 'ns/net').st_ino, stat[19])
    ident = identity()
    if ident[0] == os.stat('/proc/self/ns/net').st_ino or (expected is not None and ident != expected):
        raise ObservationError('namespace or process identity differs')
    rows = (root / 'net/dev').read_text().splitlines()[2:]
    counters = {}
    for row in rows:
        name, values = row.split(':', 1)
        fields = values.split()
        name = name.strip()
        if name in counters or len(fields) != 16:
            raise ObservationError('invalid counter inventory')
        counters[name] = (uint(int(fields[0])), uint(int(fields[8])))
    if set(counters) != {'lo'}:
        raise ObservationError('unexpected interface inventory')
    if any(line.split()[0] != 'lo' for line in (root / 'net/route').read_text().splitlines()[1:]):
        raise ObservationError('unexpected IPv4 route')
    if any(line.split()[-1] != 'lo' for line in (root / 'net/ipv6_route').read_text().splitlines()):
        raise ObservationError('unexpected IPv6 route')
    if identity() != ident:
        raise ObservationError('identity changed during sample')
    return ident, counters['lo']


def delta(before, after):
    if before[0] != after[0] or any(a < b for a, b in zip(after[1], before[1])):
        raise ObservationError('counter reset or identity drift')
    return sum(a-b for a, b in zip(after[1], before[1]))


def restrict_worker():
    # Scope: fixed single-threaded fixture. Not a sandbox for arbitrary SDK code.
    libc = C.CDLL(None, use_errno=True)
    header = (C.c_uint32 * 2)(0x20080522, 0)
    data = (C.c_uint32 * 6)()
    if libc.prctl(38, 1, 0, 0, 0) or libc.capset(C.byref(header), C.byref(data)):
        raise OSError(C.get_errno(), 'cannot drop privileges')
    sec = C.CDLL('libseccomp.so.2', use_errno=True)
    sec.seccomp_init.argtypes = [C.c_uint32]
    sec.seccomp_init.restype = C.c_void_p
    sec.seccomp_syscall_resolve_name.argtypes = [C.c_char_p]
    sec.seccomp_rule_add.argtypes = [C.c_void_p, C.c_uint32, C.c_int, C.c_uint]
    sec.seccomp_load.argtypes = [C.c_void_p]
    sec.seccomp_release.argtypes = [C.c_void_p]
    ctx = sec.seccomp_init(0x7fff0000)
    if not ctx:
        raise ObservationError('seccomp initialization failed')
    try:
        for name in ('unshare','setns','clone','clone3','fork','vfork','setsid','setpgid','execve','execveat'):
            nr = sec.seccomp_syscall_resolve_name(name.encode())
            if nr < 0 or sec.seccomp_rule_add(ctx, 0x00050001, nr, 0):
                raise ObservationError('seccomp rule unavailable: '+name)
        if sec.seccomp_load(ctx):
            raise ObservationError('seccomp load failed')
    finally:
        sec.seccomp_release(ctx)


def worker():
    restrict_worker()
    os.write(1, b'R')
    while True:
        command = os.read(0, 1)
        if command == b'Q' or not command:
            return
        if command == b'S':
            time.sleep(60)
        elif command == b'P':
            libc = C.CDLL(None, use_errno=True)
            if libc.unshare(0x40000000) != -1 or C.get_errno() != 1:
                raise ObservationError('namespace change not denied')
            try:
                os.fork()
            except PermissionError:
                pass
            else:
                raise ObservationError('fork not denied')
        elif command in (b'N', b'B'):
            size = 256 if command == b'N' else 4096
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rx, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
                rx.bind(('127.0.0.1', 0))
                tx.sendto(b'x'*size, rx.getsockname())
                if rx.recv(size) != b'x'*size:
                    raise ObservationError('local datagram differs')
        else:
            raise ObservationError('unknown command')
        os.write(1, b'A')


class NamespaceProbe:
    def __init__(self, caps, uncertainty, *, seconds=5, cleanup_seconds=2, reconciliation_seconds=1):
        if set(caps) != set(PHASES) or set(uncertainty) != set(PHASES):
            raise ObservationError('incomplete phase budget')
        if any(not 0 < uint(uncertainty[p]) < uint(caps[p]) for p in PHASES) or sum(caps.values()) > INSPECTION:
            raise ObservationError('invalid observed budget')
        if not 0 < reconciliation_seconds < cleanup_seconds < seconds <= 300:
            raise ObservationError('invalid deadline partition')
        self.caps, self.uncertainty = dict(caps), dict(uncertainty)
        self.end = time.monotonic()+seconds
        self.work_end = self.end-cleanup_seconds
        self.termination_end = self.end-reconciliation_seconds
        self.index, self.measured, self.failed = 0, {}, False
        self.process = subprocess.Popen(['/usr/bin/unshare','--user','--map-root-user','--net','--',
            '/bin/sh','-c','/usr/sbin/ip link set lo up && exec "$@"','namespace-worker',
            sys.executable,'-I','-B',str(Path(__file__).resolve()),'--worker'], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
            env={'PATH':'/usr/bin:/bin:/usr/sbin','LANG':'C'})
        try:
            self._ack(b'R', self.work_end)
            self.baseline = sample(self.process.pid)
            if self.baseline[1] != (0, 0):
                raise ObservationError('nonzero initial counters')
        except BaseException:
            self.close()
            raise

    def _ack(self, expected, end):
        left = end-time.monotonic()
        if left <= 0 or not select.select([self.process.stdout], [], [], left)[0]:
            raise TimeoutError('external worker deadline')
        if os.read(self.process.stdout.fileno(), 1) != expected:
            raise ObservationError('worker acknowledgement missing')
        if time.monotonic() >= end:
            raise TimeoutError('external worker deadline')

    def phase(self, phase, command=b'N'):
        if self.index >= len(PHASES) or PHASES[self.index] != phase or command not in (b'N',b'B',b'S',b'P'):
            raise ObservationError('phase order or command differs')
        self.index += 1
        cleanup = phase in PHASES[6:]
        end = self.work_end if not cleanup else self.termination_end if phase == 'termination' else self.end
        try:
            before = sample(self.process.pid, self.baseline[0])
            if not cleanup and delta(self.baseline, before)+self.uncertainty[phase] > self.caps[phase]:
                raise ObservationError('pre-exchange threshold exceeded')
            if time.monotonic() >= end:
                raise TimeoutError('external worker deadline')
            os.write(self.process.stdin.fileno(), command)
            self._ack(b'A', end)
            after = sample(self.process.pid, self.baseline[0])
            self.measured[phase] = delta(self.baseline, after)
            self.baseline = after
            if self.measured[phase]+self.uncertainty[phase] > self.caps[phase]:
                raise ObservationError('observed threshold exceeded')
            if time.monotonic() >= end:
                raise TimeoutError('external worker deadline')
        except BaseException as exc:
            self.failed = True
            if not cleanup:
                self.index = 6
            if isinstance(exc, TimeoutError):
                self.close()  # no queued commands to a stalled worker
            raise
        return self.measured[phase]

    def close(self):
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=1)
        self.process.stdin.close()
        self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    worker()
