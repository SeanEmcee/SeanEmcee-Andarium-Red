"""Offline TCP admission experiment for the existing Gitiles controller.

Only a fixed numeric loopback address in an isolated fixture namespace.
No public DNS, transport launcher, TLS claim, or live admission authority.
Kernel RX+TX is observed after closure, not a hard physical-wire ceiling.
"""
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import threading
from time import monotonic

from modal_gitiles_acquisition import Acquisition, request
from modal_namespace_observer import sample, delta

ADDRESS = '127.0.0.1'
OBSERVED_CAP = 128 * 1024
UNCERTAINTY = 4096
RESPONSE = b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\neA=='


def left(end):
    remaining = end - monotonic()
    if remaining <= 0:
        raise TimeoutError('original connection deadline')
    return remaining


def connect_numeric(address, port, end):
    """Exactly one local TCP connection; prohibit name lookup and fallback."""
    if address != ADDRESS or type(port) is not int or not 0 < port <= 65535:
        raise ValueError('only numeric fixture loopback admitted')
    left(end)
    rows = socket.getaddrinfo(address, port, socket.AF_INET, socket.SOCK_STREAM,
                              socket.IPPROTO_TCP, socket.AI_NUMERICHOST | socket.AI_NUMERICSERV)
    if rows != [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ADDRESS, port))]:
        raise ValueError('numeric endpoint identity differs')
    with_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    try:
        with_socket.settimeout(left(end))
        with_socket.connect((ADDRESS, port))
        if with_socket.getpeername() != (ADDRESS, port) or with_socket.getsockname()[0] != ADDRESS:
            raise ValueError('connected endpoint identity differs')
        left(end)
        return with_socket
    except BaseException:
        with_socket.close()
        raise


def exact(sock, count, end):
    data = bytearray()
    while len(data) < count:
        sock.settimeout(left(end))
        chunk = sock.recv(count-len(data))
        if not chunk:
            raise ValueError('truncated fixture stream')
        data.extend(chunk)
    return bytes(data)


def send(sock, data, end):
    sock.settimeout(left(end))
    sock.sendall(data)
    left(end)


def exercise(mode, end):
    if mode not in ('exchange', 'refused'):
        raise ValueError('unknown fixed fixture')
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((ADDRESS, 0))
        port = listener.getsockname()[1]
        if mode == 'refused':
            # Bound but not listening: deterministic refusal, no fallback.
            try:
                unexpected = connect_numeric(ADDRESS, port, end)
            except ConnectionRefusedError:
                return {'attempts': 1, 'state': 'refused', 'request': 0, 'response': 0}
            else:
                unexpected.close()
                raise ValueError('refused fixture unexpectedly connected')
        listener.listen(1)
        with connect_numeric(ADDRESS, port, end) as tcp:
            listener.settimeout(left(end))
            peer, addr = listener.accept()
            with peer:
                if addr != tcp.getsockname():
                    raise ValueError('fixture peer identity differs')
                a, b = socket.socketpair()
                with a, b:
                    controller = Acquisition(left(end))
                    controller.end = min(controller.end, end)
                    outcome = []
                    def acquire():
                        try:
                            controller.exchange(a)
                        except ValueError as exc:
                            outcome.append(str(exc))
                    thread = threading.Thread(target=acquire, daemon=True)
                    thread.start()
                    raw = request('commit')
                    if exact(b, len(raw), end) != raw:
                        raise ValueError('controller request differs')
                    send(tcp, raw, end)
                    if exact(peer, len(raw), end) != raw:
                        raise ValueError('TCP request differs')
                    tcp.shutdown(socket.SHUT_WR)
                    if exact_eof(peer, end) != b'':
                        raise ValueError('trailing TCP request')
                    send(peer, RESPONSE, end)
                    peer.shutdown(socket.SHUT_WR)
                    body = exact(tcp, len(RESPONSE), end)
                    if body != RESPONSE or exact_eof(tcp, end) != b'':
                        raise ValueError('TCP response differs')
                    send(b, body, end)
                    b.shutdown(socket.SHUT_WR)
                    thread.join(left(end))
                    if thread.is_alive() or outcome != ['commit anchor differs']:
                        raise ValueError('original controller rejection not observed')
                    if controller.attempts != ['commit'] or controller.sent != len(raw) or controller.received != len(body):
                        raise ValueError('controller accounting differs')
                    return {'attempts': 1, 'state': 'rejected', 'request': len(raw), 'response': len(body)}


def exact_eof(sock, end):
    sock.settimeout(left(end))
    return sock.recv(1)


def line(proc, end):
    raw = bytearray()
    while len(raw) < 4096:
        if not select.select([proc.stdout], [], [], left(end))[0]:
            raise TimeoutError('external observation deadline')
        chunk = os.read(proc.stdout.fileno(), 1)
        if not chunk:
            raise ValueError('fixture receipt unavailable')
        if chunk == b'\n':
            return bytes(raw)
        raw.extend(chunk)
    raise ValueError('fixture receipt exceeds cap')


def probe(mode, *, seconds=5, observed_cap=OBSERVED_CAP):
    if mode not in ('exchange', 'refused') or type(observed_cap) is not int or not UNCERTAINTY < observed_cap <= OBSERVED_CAP:
        raise ValueError('invalid fixture policy')
    if type(seconds) not in (int, float) or not 0 < seconds <= 10:
        raise ValueError('invalid fixture deadline')
    end = monotonic()+seconds
    proc = subprocess.Popen(['/usr/bin/unshare', '--user', '--map-root-user', '--net', '--',
        '/bin/sh', '-c', '/usr/sbin/ip link set lo up && exec "$@"', 'fixture',
        sys.executable, '-B', '-E', '-s', str(Path(__file__).resolve()), '--worker', mode, repr(end)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={'PATH': '/usr/bin:/bin:/usr/sbin', 'LANG': 'C'})
    try:
        if line(proc, end) != b'READY':
            raise ValueError('fixture not ready')
        before = sample(proc.pid)
        if before[1] != (0, 0):
            raise ValueError('nonzero initial counters')
        proc.stdin.write(b'G'); proc.stdin.flush()
        receipt = json.loads(line(proc, end))
        after = sample(proc.pid, before[0])
        measured = delta(before, after)
        payload = receipt['request']+receipt['response']
        if any(a-b < payload for a,b in zip(after[1], before[1])):
            raise ValueError('observed TCP counters smaller than payload')
        if measured+UNCERTAINTY > observed_cap:
            raise ValueError('observed fixture allowance exceeded')
        proc.stdin.write(b'Q'); proc.stdin.flush()
        if proc.wait(timeout=left(end)) != 0:
            raise ValueError('fixture exit failed')
        return receipt | {'loopback_rx':after[1][0], 'loopback_tx':after[1][1],
            'observed_plus_allowance':measured+UNCERTAINTY, 'public_dns_qualified':False,
            'physical_wire_qualified':False, 'live_admitted':False}
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdin.close(); proc.stdout.close()


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] != '--worker':
        raise SystemExit('fixed offline worker only')
    print('READY', flush=True)
    if sys.stdin.buffer.read(1) != b'G':
        raise SystemExit(1)
    print(json.dumps(exercise(sys.argv[2], float(sys.argv[3]))), flush=True)
    if sys.stdin.buffer.read(1) != b'Q':
        raise SystemExit(1)
