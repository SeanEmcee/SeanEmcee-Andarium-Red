import socket
import struct
import threading
import time
import unittest

from modal_application_boundary import BoundaryError, OfflineBoundary
from modal_volume_inspection_contract import INSPECTION, PHASES, RECEIPT, live_admission


def caps():
    return {p: 4 * RECEIPT if p == 'receipt' else 64 for p in PHASES}


def controller(**kw):
    return OfflineBoundary(caps(), seconds=kw.get('seconds', 2),
                           cleanup_seconds=kw.get('cleanup_seconds', .6),
                           reconciliation_seconds=kw.get('reconciliation_seconds', .2))


def exact(sock, n):
    data = bytearray()
    while len(data) < n:
        part = sock.recv(n-len(data))
        if not part:
            raise EOFError
        data.extend(part)
    return bytes(data)


def peer_exchange(c, phase, request=b'x', response=b'ok', *, header=None, drip=0):
    a, b = socket.socketpair()
    seen = []
    def serve():
        with b:
            b.settimeout(3)
            try:
                n = struct.unpack('!I', exact(b, 4))[0]
                seen.append(exact(b, n))
                b.sendall(struct.pack('!I', len(response) if header is None else header))
                if drip:
                    for byte in response:
                        time.sleep(drip)
                        b.sendall(bytes([byte]))
                else:
                    b.sendall(response)
            except (OSError, EOFError):
                pass
    worker = threading.Thread(target=serve)
    worker.start()
    try:
        return c.exchange(phase, request, a), seen
    finally:
        a.close()
        worker.join(4)
        if worker.is_alive():
            raise AssertionError('fixture did not exit')


class BoundaryTests(unittest.TestCase):
    def test_all_eight_phases_real_socket_frames(self):
        c = controller()
        for p in PHASES:
            result, seen = peer_exchange(c, p)
            self.assertEqual((result, seen), (b'ok', [b'x']))
        report = c.report()
        self.assertEqual(report['total'], 8 * (5+6))
        self.assertEqual(set(report['states'].values()), {'LOCAL_EXCHANGE_COMPLETE'})
        self.assertFalse(report['live_admitted'])
        self.assertFalse(report['remote_cleanup_verified'])

    def test_exact_phase_limit_and_no_borrowing(self):
        c = controller()
        self.assertEqual(peer_exchange(c, PHASES[0], b'a'*24, b'b'*32)[0], b'b'*32)
        self.assertEqual(c.report()['total'], 64)
        with self.assertRaises(BoundaryError):
            peer_exchange(c, PHASES[1], b'x'*57, b'')
        self.assertEqual(c.report()['sent'][PHASES[1]], 0)

    def test_oversize_header_refused_before_body(self):
        c = controller()
        with self.assertRaises(BoundaryError):
            peer_exchange(c, PHASES[0], b'x', b'y'*1000)
        r = c.report()
        self.assertEqual((r['sent'][PHASES[0]], r['received'][PHASES[0]]), (5, 4))
        self.assertFalse(r['physical_wire_verified'])

    def test_truncated_frame_and_single_use(self):
        c = controller()
        with self.assertRaises(BoundaryError):
            peer_exchange(c, PHASES[0], response=b'abc', header=4)
        self.assertEqual(c.report()['received'][PHASES[0]], 7)
        with self.assertRaises(BoundaryError):
            peer_exchange(c, PHASES[0])
        self.assertEqual(c.report()['received'][PHASES[0]], 7)
        self.assertEqual(peer_exchange(c, 'termination')[0], b'ok')
        self.assertEqual(peer_exchange(c, 'reconciliation')[0], b'ok')

    def test_drip_deadline_preserves_cleanup_time(self):
        c = controller(seconds=.9, cleanup_seconds=.65, reconciliation_seconds=.25)
        with self.assertRaises(TimeoutError):
            peer_exchange(c, PHASES[0], response=b'abcdefghij', drip=.08)
        self.assertLess(c.report()['received'][PHASES[0]], 14)
        self.assertEqual(peer_exchange(c, 'termination')[0], b'ok')
        self.assertEqual(peer_exchange(c, 'reconciliation')[0], b'ok')

    def test_failed_termination_does_not_borrow_reconciliation(self):
        c = controller()
        c.abandon_work()
        with self.assertRaises(BoundaryError):
            peer_exchange(c, 'termination', response=b'x'*100)
        self.assertEqual(peer_exchange(c, 'reconciliation')[0], b'ok')
        self.assertEqual(c.report()['states']['termination'], 'FAILED')
        self.assertFalse(c.report()['remote_cleanup_verified'])

    def test_receipt_cap_before_body(self):
        c = controller()
        for p in PHASES[:5]:
            peer_exchange(c, p)
        with self.assertRaises(BoundaryError):
            peer_exchange(c, 'receipt', response=b'x'*(RECEIPT+1))
        self.assertEqual(c.report()['received']['receipt'], 4)

    def test_exact_full_32_mib_real_socket_transfer(self):
        cfg = caps()
        cfg['staging'] += INSPECTION - sum(cfg.values())
        c = OfflineBoundary(cfg, seconds=10, cleanup_seconds=2, reconciliation_seconds=1)
        for p in PHASES:
            # Every phase consumes exactly its own cap, including both frame headers.
            reply = b'z'
            req = b'x'*(cfg[p]-8-len(reply))
            self.assertEqual(peer_exchange(c, p, req, reply)[0], reply)
        self.assertEqual(c.report()['total'], INSPECTION)
        self.assertEqual(sum(c.report()['phase_caps'].values()), INSPECTION)

    def test_caps_cannot_increase_and_live_gate_remains_locked(self):
        cfg = caps(); cfg['execution'] = INSPECTION
        with self.assertRaises(ValueError):
            OfflineBoundary(cfg, seconds=2, cleanup_seconds=1, reconciliation_seconds=.5)
        with self.assertRaises(ValueError):
            live_admission()
        cfg = caps(); c = OfflineBoundary(cfg, seconds=2, cleanup_seconds=1, reconciliation_seconds=.5)
        cfg['authentication'] = INSPECTION
        self.assertEqual(c.caps['authentication'], 64)

    def test_external_socket_rejected_without_io(self):
        c = controller()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            with self.assertRaises(BoundaryError):
                c.exchange('authentication', b'x', s)
        self.assertEqual(c.report()['total'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
