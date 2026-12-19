"""Run the private V5 network check with real, disposable Linux namespaces.

Needs unshare with user namespaces, iproute2, setpriv and /dev/net/tun.
No provider client, traffic generation, or changes to the host network.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from time import monotonic

HERE = Path(__file__).resolve().parent
NAMESPACE = ['unshare', '--mount', '--net', '--pid', '--fork', '--kill-child=SIGKILL',
             '--propagation', 'private', '--mount-proc']


def exercise(guest):
    sys.path.insert(0, str(guest))
    import modal_v5_compile as compiler
    assert Path(compiler.__file__).parent == guest
    parent = compiler.network_identity()
    compiler.probe_network(monotonic()+25)
    assert compiler.network_identity() == parent

    def inspect(mode):
        proc = subprocess.run(NAMESPACE + [sys.executable, '-I', '-B', '-S', __file__,
                                          str(guest), mode, parent],
                              capture_output=True, text=True, check=True, timeout=25)
        print(proc.stdout, end='')
        return proc.stdout

    assert inspect('clean') == 'V5_NETWORK CHILD PASS 1\nV5_NETWORK INSIDE PASS 1\n'
    for mode in ('down', 'up', 'route'):
        status = 'ROUTE' if mode == 'route' else 'EXTRA'
        assert inspect(mode) == f'V5_NETWORK CHILD {status} 2\n'
    assert inspect('same') == ''
    assert compiler.network_identity() == parent
    proc = 'header\nfields\n lo: 0\n'
    lo = [(1,'lo')]
    assert compiler.network_status(proc,lo,'header\n','') == 'PASS'
    assert compiler.network_status(proc,lo,'header\neth0 0','') == 'ROUTE'
    assert compiler.network_status(proc,lo,'header\n','0 eth0') == 'ROUTE'
    assert compiler.network_status(proc,[],'','') == 'INVENTORY'
    assert compiler.network_status('header\nfields\n',[],'','') == 'NO_LOOPBACK'
    assert compiler.network_status(proc+' gre0: 0\n',lo+[(2,'gre0')],'','') == 'FALLBACK'
    print('V5_NETWORK_REAL_NAMESPACE_AND_REFUSALS_PASS')


def child(guest, mode, parent):
    sys.path.insert(0, str(guest))
    import modal_v5_compile as compiler
    assert os.getpid() == 1 and os.geteuid() == 0
    assert compiler.network_identity() != parent
    if mode == 'clean':
        inner = compiler.verify_network('CHILD', parent)
        os.execvp('setpriv', ['setpriv', '--bounding-set=-sys_admin,-sys_chroot,-sys_ptrace,'
                              '-sys_rawio,-mknod,-net_admin,-net_raw', '--no-new-privs',
                              sys.executable, '-I', '-B', '-S', __file__, str(guest),
                              'inside', parent, inner])
    if mode == 'inside':
        assert compiler.verify_network('INSIDE', parent) == sys.argv[4]
        return
    if mode == 'same':
        parent = compiler.network_identity()
    else:
        def ip(*args):
            subprocess.run(['ip', *args], check=True, timeout=4)
        ip('tuntap', 'add', 'dev', 'test0', 'mode', 'tun')
        if mode in ('up','route'):
            ip('link', 'set', 'test0', 'up')
        if mode == 'route':
            ip('route', 'add', '192.0.2.0/24', 'dev', 'test0')
    try:
        compiler.verify_network('CHILD', parent)
    except ValueError as error:
        assert str(error) == ('private network namespace required' if mode == 'same'
                              else 'network isolation missing')
    else:
        raise AssertionError('unexpected network accepted')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('verification requires assertions')
    if len(sys.argv) == 1:
        from andarium_v5_stage import compiler_bundle
        files, _, _ = compiler_bundle(HERE)
        with tempfile.TemporaryDirectory() as temp:
            guest = Path(temp).resolve()
            for name, data in files.items():
                (guest / name).write_bytes(data)
            subprocess.run(['unshare', '--user', '--map-root-user', *NAMESPACE[1:],
                            sys.executable, '-I', '-B', '-S', __file__, str(guest)],
                           timeout=150, check=True)
    elif len(sys.argv) == 2:
        exercise(Path(sys.argv[1]))
    else:
        child(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
