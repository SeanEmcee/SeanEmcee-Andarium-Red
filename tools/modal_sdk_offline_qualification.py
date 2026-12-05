"""Local-only SDK runtime probe; no provider operations or admission authority.
Use the pinned SDK and wheelhouse already verified in a separate installation.
The actual public client talks only to a minimal loopback test endpoint. Internal
protobuf definitions are used solely to generate fixture responses, not as an
adapter or as a supported remote protocol. Requires Linux unshare and libseccomp.
"""
import argparse
import asyncio
import ctypes as C
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from modal_namespace_observer import sample, delta

LIMIT = 128 * 1024
UNCERTAINTY = 4096
REPORT_CAP = 4096


def restrict_threads():
    # Restrict process creation while permitting normal in-process threads.
    # This is a trusted local fixture, not a general hostile-code sandbox.
    libc = C.CDLL(None, use_errno=True)
    header = (C.c_uint32 * 2)(0x20080522, 0)
    data = (C.c_uint32 * 6)()
    if libc.prctl(38, 1, 0, 0, 0) or libc.capset(C.byref(header), C.byref(data)):
        raise OSError(C.get_errno(), 'privilege drop failed')
    sec = C.CDLL('libseccomp.so.2')
    class Compare(C.Structure):
        _fields_ = [('arg', C.c_uint), ('op', C.c_int), ('a', C.c_uint64), ('b', C.c_uint64)]
    sec.seccomp_init.argtypes = [C.c_uint32]
    sec.seccomp_init.restype = C.c_void_p
    sec.seccomp_syscall_resolve_name.argtypes = [C.c_char_p]
    sec.seccomp_rule_add_array.argtypes = [C.c_void_p, C.c_uint32, C.c_int, C.c_uint, C.POINTER(Compare)]
    sec.seccomp_load.argtypes = [C.c_void_p]
    sec.seccomp_release.argtypes = [C.c_void_p]
    ctx = sec.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError('seccomp initialization failed')
    def deny(name, errno=1, compare=None):
        nr = sec.seccomp_syscall_resolve_name(name.encode())
        if nr < 0 or sec.seccomp_rule_add_array(ctx, 0x00050000 | errno, nr, int(compare is not None), C.byref(compare) if compare is not None else None):
            raise RuntimeError('seccomp rule failed: '+name)
    try:
        for name in ('fork','vfork','unshare','setns','setsid','setpgid','execve','execveat'):
            deny(name)
        # clone3 has a pointer to flags that classic seccomp cannot inspect.
        # ENOSYS is the documented libc fallback to clone; ordinary clone
        # must include CLONE_THREAD and no namespace-creation flags.
        deny('clone3', 38)
        deny('clone', compare=Compare(0, 7, 0x10000, 0))
        for flag in (0x80,0x20000,0x02000000,0x04000000,0x08000000,0x10000000,0x20000000,0x40000000):
            deny('clone', compare=Compare(0, 7, flag, flag))
        if sec.seccomp_load(ctx):
            raise RuntimeError('seccomp load failed')
    finally:
        sec.seccomp_release(ctx)


def child(site, mode):
    sys.path.insert(0, str(site))
    restrict_threads()
    status = dict(line.split(':',1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
    assert int(status['CapEff'],16) == int(status['CapPrm'],16) == 0
    assert status['NoNewPrivs'].strip() == '1' and status['Seccomp'].strip() == '2'
    try:
        os.fork()
    except PermissionError:
        pass
    else:
        os._exit(91)
    libc = C.CDLL(None, use_errno=True)
    assert libc.unshare(0x40000000) == -1 and C.get_errno() == 1
    print('READY', flush=True)
    assert sys.stdin.readline() == 'GO\n'
    # Imports and all SDK calls happen only after the parent verified isolation.
    import modal
    from grpclib import GRPCError, Status
    from grpclib.const import Handler, Cardinality
    from grpclib.server import Server
    from google.protobuf.empty_pb2 import Empty
    from modal_proto.api_pb2 import ClientHelloResponse
    from importlib.metadata import version
    assert version('modal') == '1.6.4'
    assert Path(modal.__file__).is_relative_to(site)
    attempts = []
    ids = []
    loop = asyncio.new_event_loop()
    started = threading.Event()
    endpoint = {}
    class HelloFixture:
        def __mapping__(self):
            return {'/modal.client.ModalClient/ClientHello': Handler(self.hello, Cardinality.UNARY_UNARY, Empty, ClientHelloResponse)}
        async def hello(self, stream):
            await stream.recv_message()
            attempts.append(int(stream.metadata['x-retry-attempt']))
            ids.append(stream.metadata['x-idempotency-key'])
            if mode == 'stall':
                print('STALL_RECEIVED '+str(attempts[-1]), flush=True)
                await asyncio.sleep(60)
            if mode == 'exhaust' or (mode == 'recover' and len(attempts)==1):
                raise GRPCError(Status.UNAVAILABLE, 'local fixture')
            await stream.send_message(ClientHelloResponse())
    async def serve():
        server = Server([HelloFixture()])
        await server.start('127.0.0.1', 0)
        endpoint['port'] = server._server.sockets[0].getsockname()[1]
        endpoint['server'] = server
        started.set()
    def thread_main():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(serve())
        loop.run_forever()
        loop.close()
    t = threading.Thread(target=thread_main, name='local-grpc-fixture')
    t.start()
    assert started.wait(2)
    os.environ['MODAL_SERVER_URL'] = f"http://127.0.0.1:{endpoint['port']}"
    # Public SDK methods only; dummy credentials, no real Modal service.
    client = None
    outcome = 'ok'
    try:
        client = modal.Client.from_credentials('offline-test-id','offline-test-secret')
        client.hello()
    except modal.exception.ServiceError:
        outcome = 'service-error'
    finally:
        if client is not None:
            client.close()
        async def stop():
            endpoint['server'].close()
            await endpoint['server'].wait_closed()
        asyncio.run_coroutine_threadsafe(stop(), loop).result(2)
        loop.call_soon_threadsafe(loop.stop)
        t.join(2)
    assert client is not None and client.is_closed() and not t.is_alive()
    expected = [0,1] if mode == 'recover' else [0,1,2,3] if mode == 'exhaust' else [0]
    assert attempts == expected and len(set(ids)) == 1
    assert outcome == ('service-error' if mode == 'exhaust' else 'ok')
    print(json.dumps({'sdk':version('modal'),'mode':mode,'attempts':attempts,'same_idempotency_key':True,'outcome':outcome,'client_closed':True,'fixture_thread_joined':True,'thread_count':len(os.listdir('/proc/self/task'))}), flush=True)
    assert sys.stdin.readline() == 'EXIT\n'


def readline(proc, end):
    data = bytearray()
    while len(data) < REPORT_CAP:
        left = end-time.monotonic()
        if left <= 0 or not select.select([proc.stdout],[],[],left)[0]:
            raise TimeoutError('external deadline')
        byte = os.read(proc.stdout.fileno(),1)
        if not byte:
            raise RuntimeError('worker exited before report')
        if byte == b'\n':
            return data.decode()
        data.extend(byte)
    raise ValueError('report exceeds cap')


def start(site, mode):
    home = site.parent / 'home'
    home.mkdir(exist_ok=True)
    env = {'PATH':'/usr/bin:/bin:/usr/sbin','HOME':str(home),'MODAL_CONFIG_PATH':str(home/'absent.toml'),'LANG':'C','MODAL_DISABLE_API_PROXY':'1'}
    assert not (home/'absent.toml').exists()
    cmd = ['/usr/bin/unshare','--user','--map-root-user','--net','--','/bin/sh','-c','/usr/sbin/ip link set lo up && exec "$@"','offline-sdk',sys.executable,'-I','-B',str(Path(__file__).resolve()),'--child',str(site),mode]
    p = subprocess.Popen(cmd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,start_new_session=True,close_fds=True)
    try:
        if readline(p,time.monotonic()+5) != 'READY':
            raise RuntimeError('invalid readiness')
        before = sample(p.pid)
        assert before[1] == (0,0)
        return p, before
    except BaseException:
        stop(p)
        raise


def stop(p):
    if p.poll() is None:
        os.killpg(p.pid,signal.SIGKILL)
    p.wait(timeout=1)
    p.stdin.close(); p.stdout.close()


def finish(p, before, mode, end):
    try:
        p.stdin.write(b'GO\n'); p.stdin.flush()
        if mode == 'stall':
            assert readline(p,end) == 'STALL_RECEIVED 0'
        try:
            report = json.loads(readline(p,end))
        except TimeoutError:
            if mode != 'stall':
                raise
            after = sample(p.pid,before[0])
            measured = delta(before,after)
            assert measured > 0 and measured+UNCERTAINTY <= LIMIT
            os.killpg(p.pid,signal.SIGKILL)
            assert p.wait(timeout=1) == -9
            return {'mode':mode,'external_timeout':True,'first_attempt_received':True,'killed_and_reaped':True,'last_sample_rx_tx':measured,'final_measurement_complete':False,'live_admitted':False}
        assert mode != 'stall'
        after = sample(p.pid,before[0])
        report['kernel_rx_tx'] = delta(before,after)
        assert 0 < report['kernel_rx_tx'] and report['kernel_rx_tx']+UNCERTAINTY <= LIMIT
        p.stdin.write(b'EXIT\n'); p.stdin.flush()
        assert p.wait(timeout=max(.1,end-time.monotonic())) == 0
        report['live_admitted'] = False
        return report
    finally:
        stop(p)


def probe(site, mode):
    p, before = start(site, mode)
    return finish(p,before,mode,time.monotonic()+(4 if mode == 'stall' else 15))


def paired(site):
    # Both local workers already exist before the stalled call; no retry of work.
    # The second client is a local cleanup-owner capability probe, not remote cleanup.
    cleanup, cb = start(site,'success')
    try:
        work, wb = start(site,'stall')
        try:
            assert cb[0][0] != wb[0][0]
            end = time.monotonic()+15
            failed = finish(work,wb,'stall',end-11)
            assert cleanup.poll() is None and sample(cleanup.pid,cb[0])[1] == (0,0)
            recovered = finish(cleanup,cb,'success',end)
            return {'work':failed,'independent_local_client':recovered,'remote_cleanup_verified':False,'live_admitted':False}
        finally:
            stop(work)
    finally:
        stop(cleanup)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--child',action='store_true')
    p.add_argument('site',type=Path)
    p.add_argument('mode',choices=['recover','exhaust','stall','success','paired'])
    a = p.parse_args()
    if a.child:
        child(a.site.resolve(),a.mode)
    else:
        print(json.dumps(paired(a.site.resolve()) if a.mode == 'paired' else probe(a.site.resolve(),a.mode),sort_keys=True))
