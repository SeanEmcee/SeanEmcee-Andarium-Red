"""Durable single-use supervisor for the committed offline acquisition worker.

No DNS or external connections. Only preconnected AF_UNIX fixture sockets.
The journal is local custody, not authenticated remote admission or accounting.
"""
import ctypes
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
from time import monotonic

from modal_gitiles_acquisition import Acquisition, PHASES
from modal_gitiles_metadata import REVISION, ROOT, INVENTORY_SHA, REPORT_SHA, TOTAL
from modal_gitiles_receipt import BODY_CAP, encode, publish


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def record(path, value):
    with path.open('x') as f:
        json.dump(value, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    sync_directory(path.parent)


def fixture_sockets(sockets):
    if len(sockets) != len(PHASES):
        raise ValueError('one fixture socket per phase required')
    identities = set()
    for s in sockets:
        if type(s) is not socket.socket or s.family != socket.AF_UNIX or s.type != socket.SOCK_STREAM:
            raise ValueError('offline fixture socket required')
        s.getpeername()
        stat = os.fstat(s.fileno())
        identities.add((stat.st_dev, stat.st_ino))
    if len(identities) != len(PHASES):
        raise ValueError('duplicate fixture socket')


def run_once(journal, sockets, seconds, fixture_ca=None):
    """Consume an exclusive local attempt before launching the fixed worker.

    Caller transfers ownership of its four sockets on admission. A failed or
    incomplete journal is never resumed. A timeout loses final counters.
    Supervisor deadline covers worker startup and validation; OS scheduling,
    journal I/O and process creation are not hard real-time guarantees.
    """
    if type(seconds) not in (int, float) or not 0 < seconds <= 120:
        raise ValueError('invalid supervisor deadline')
    end = monotonic() + seconds
    journal = Path(journal)
    fixture_sockets(sockets)
    # Directory existence alone consumes the attempt, including a crash
    # before intent publication. Never remove it on failure.
    journal.mkdir(mode=0o700)
    proc = None
    stage = None
    report = {'state': 'incomplete', 'counters': None,
              'error_type': None, 'live_admitted': False, 'public_transport_qualified': False}
    try:
        sync_directory(journal.parent)
        record(journal/'intent.json', {'revision': REVISION, 'root': ROOT,
               'inventory_sha256': INVENTORY_SHA, 'report_sha256': REPORT_SHA,
               'end': end, 'body_reservation': TOTAL, 'scope': 'offline-fixture'})
        if monotonic() >= end:
            raise TimeoutError('deadline before worker launch')
        stage = tempfile.TemporaryFile(dir=journal)
        fds = tuple(s.fileno() for s in sockets)
        cmd = [sys.executable, '-B', '-E', '-s', str(Path(__file__).resolve()),
               '--worker', str(os.getpid()), repr(end),
               str(fixture_ca) if fixture_ca is not None else '', str(stage.fileno()), *map(str, fds)]
        proc = subprocess.Popen(cmd, pass_fds=(*fds, stage.fileno()), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
        for s in sockets:
            s.close()
        remaining = end-monotonic()
        if remaining <= 0:
            raise TimeoutError('deadline during worker launch')
        raw, _ = proc.communicate(timeout=remaining)
        if monotonic() >= end:
            raise TimeoutError('deadline before receipt acceptance')
        if proc.returncode or not 0 < len(raw) <= 4096:
            raise ValueError('worker receipt unavailable')
        receipt = json.loads(raw)
        if (set(receipt) != {'state', 'counters', 'error_type'} or
                receipt['state'] not in ('rejected', 'verified') or type(receipt['counters']) is not dict):
            raise ValueError('worker receipt invalid')
        report.update(receipt)
        if report['state'] == 'verified':
            stage.seek(0)
            raw_bodies = stage.read(BODY_CAP+1)
            return publish(journal, raw_bodies, report, end)
    except (TimeoutError, subprocess.TimeoutExpired) as exc:
        report.update(state='deadline', counters=None, error_type=type(exc).__name__)
    except (OSError, ValueError, KeyError) as exc:
        report.update(state='incomplete', counters=None, error_type=type(exc).__name__)
    finally:
        for s in sockets:
            s.close()
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()
        if stage is not None:
            stage.close()
    record(journal/'result.json', report)
    return report


def worker(parent, end, ca, stage_fd, fds):
    # Linux offline worker: parent loss must not leave a continuing worker.
    # Check parent again after arming to cover death during startup.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
        raise SystemExit(1)
    sockets = [socket.socket(fileno=fd) for fd in fds]
    fixture_sockets(sockets)
    left = end-monotonic()
    if left <= 0:
        raise SystemExit(1)
    c = Acquisition(left)
    c.end = min(c.end, end)
    state = 'rejected'
    error = None
    try:
        result = None
        for s in sockets:
            result = c.exchange(s, fixture_ca=ca or None)
        if result is not None:
            # The parent receives exact raw bodies on a private inherited file.
            with os.fdopen(stage_fd, 'wb') as stage:
                stage.write(encode(c.bodies))
            state = 'verified'
    except Exception as exc:
        error = type(exc).__name__
    finally:
        for s in sockets:
            s.close()
    print(json.dumps({'state': state, 'error_type': error, 'counters': {'attempts': c.attempts,
          'accepted_bodies': c.budget.counts, 'http_sent': c.sent,
          'http_received': c.received, 'tls_sent': c.tls_sent,
          'tls_received': c.tls_received}}, sort_keys=True), flush=True)


if __name__ == '__main__':
    if len(sys.argv) != 10 or sys.argv[1] != '--worker':
        raise SystemExit('offline supervisor worker only')
    worker(int(sys.argv[2]), float(sys.argv[3]), sys.argv[4], int(sys.argv[5]), list(map(int, sys.argv[6:])))
