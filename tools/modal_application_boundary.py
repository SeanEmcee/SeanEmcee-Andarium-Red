"""Offline socket-boundary experiment, not a Modal adapter or live gate.
Count only bytes returned by recv or accepted by send at the local endpoint,
including this experiment's framing. Kernel queues, TLS, physical wire, provider
billing, and remote cleanup completion are outside this measurement.
"""
import select
import socket
import struct
import time
from threading import Lock
from types import MappingProxyType

from modal_volume_inspection_contract import PHASES, RECEIPT, lifecycle_screen


class BoundaryError(ValueError):
    pass


class OfflineBoundary:
    def __init__(self, caps, *, seconds, cleanup_seconds, reconciliation_seconds):
        lifecycle_screen(caps, receipt_bytes=RECEIPT, receipt_allowances=4, retries=0)
        if not 0 < reconciliation_seconds < cleanup_seconds < seconds <= 300:
            raise BoundaryError('invalid absolute deadline partition')
        if any(n < 8 for n in caps.values()):
            raise BoundaryError('phase cannot fit two frame headers')
        self.caps = MappingProxyType(dict(caps))
        self.end = time.monotonic() + seconds
        self.work_end = self.end - cleanup_seconds
        self.termination_end = self.end - reconciliation_seconds
        self.sent = dict.fromkeys(PHASES, 0)
        self.received = dict.fromkeys(PHASES, 0)
        self.states = dict.fromkeys(PHASES, 'NOT_ATTEMPTED')
        self.next_phase = 0
        self.lock = Lock()

    def _remaining(self, phase):
        return self.caps[phase] - self.sent[phase] - self.received[phase]

    def _ready(self, sock, end, *, writing):
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError('phase absolute deadline')
        r, w, _ = select.select([] if writing else [sock], [sock] if writing else [], [], left)
        if not (w if writing else r) or time.monotonic() >= end:
            raise TimeoutError('phase absolute deadline')

    def _send(self, sock, data, phase, end):
        view = memoryview(data)
        while view:
            if len(view) > self._remaining(phase):
                raise BoundaryError('send exceeds phase reservation')
            self._ready(sock, end, writing=True)
            try:
                n = sock.send(view[:65536])
            except BlockingIOError:
                continue
            if n <= 0:
                raise BoundaryError('closed while sending')
            self.sent[phase] += n
            view = view[n:]

    def _read(self, sock, n, phase, end):
        if n > self._remaining(phase):
            raise BoundaryError('declared response exceeds phase reservation')
        out = bytearray()
        while len(out) < n:
            self._ready(sock, end, writing=False)
            try:
                part = sock.recv(min(n - len(out), self._remaining(phase), 65536))
            except BlockingIOError:
                continue
            self.received[phase] += len(part)
            if not part:
                raise BoundaryError('truncated frame')
            out.extend(part)
        return bytes(out)

    def abandon_work(self):
        with self.lock:
            if self.next_phase < 6:
                self.next_phase = 6

    def exchange(self, phase, request, sock):
        """One framed request/response on a fresh unnamed local socketpair.
        Trusted harness transfers ownership of its endpoint to this controller.
        No SDK integration, external sockets, retries or dynamic phase borrowing.
        """
        if not self.lock.acquire(blocking=False):
            raise BoundaryError('concurrent exchange prohibited')
        try:
            if self.next_phase >= len(PHASES) or PHASES[self.next_phase] != phase:
                raise BoundaryError('phase order or repeated attempt')
            self.next_phase += 1  # consume attempt before IO, including failure
            self.states[phase] = 'FAILED'
            try:
                if (type(sock) is not socket.socket or sock.family != socket.AF_UNIX or
                        sock.type != socket.SOCK_STREAM or sock.getsockname() != '' or sock.getpeername() != ''):
                    raise BoundaryError('offline unnamed local socketpair required')
                with sock:
                    sock.setblocking(False)
                    end = self.work_end if phase not in PHASES[6:] else self.termination_end if phase == 'termination' else self.end
                    if type(request) is not bytes or len(request) + 8 > self._remaining(phase):
                        raise BoundaryError('request plus headers exceeds phase reservation')
                    self._send(sock, struct.pack('!I', len(request)), phase, end)
                    self._send(sock, request, phase, end)
                    n = struct.unpack('!I', self._read(sock, 4, phase, end))[0]
                    if phase == 'receipt' and n > RECEIPT:
                        raise BoundaryError('receipt payload exceeds fixed cap')
                    response = self._read(sock, n, phase, end)
                    if time.monotonic() >= end:
                        raise TimeoutError('phase absolute deadline')
                self.states[phase] = 'LOCAL_EXCHANGE_COMPLETE'
                return response
            except BaseException:
                if self.next_phase < 6:
                    self.next_phase = 6
                raise
        finally:
            self.lock.release()

    def report(self):
        with self.lock:
            return {'boundary': 'offline AF_UNIX controller send/recv bytes including 4-byte frames',
                    'phase_caps': dict(self.caps), 'sent': dict(self.sent), 'received': dict(self.received),
                    'states': dict(self.states), 'total': sum(self.sent.values()) + sum(self.received.values()),
                    'cleanup_reserved': sum(self.caps[p] for p in PHASES[6:]),
                    'physical_wire_verified': False, 'provider_transport_verified': False,
                    'remote_cleanup_verified': False, 'live_admitted': False}
