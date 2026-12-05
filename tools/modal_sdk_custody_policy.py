"""Offline SDK custody integration; never a live provider controller.
Uses actual public SDK calls against a local fixture, external namespace counters
and the existing bounded application transport. Fixture state is NOT provider state.
"""
import asyncio
import base64
from decimal import Decimal as D
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

from modal_application_boundary import OfflineBoundary
from modal_namespace_observer import sample, delta
from modal_sdk_offline_qualification import restrict_threads, readline
from modal_volume_inspection_contract import (
    PHASES, RECEIPT, INSPECTION, CHECKPOINT_STORAGE, CHECKPOINT_EGRESS,
    lifecycle_screen, capacity_screen, financial_screen,
)

APP = 'offline-custody-fixture'
APP_ID = 'ap-0000000000000000000000'
IMAGE = 'im-0000000000000000000000'
SANDBOX = 'sb-01OFFLINECUSTODYFIXTURE0000'
ENV = 'offline'
MANAGEMENT = 128*1024
UNCERTAINTY = 4096
# Six readiness bytes per worker, plus framing counted by OfflineBoundary.
READY_ALLOWANCE = 6
ACTIVE = ('create_readiness', 'termination', 'reconciliation')


def write_new(path, value):
    # Immutable local receipt; fsync directory before the next action.
    with path.open('x') as f:
        json.dump(value, f, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    fd = os.open(path.parent, os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def read(path):
    return json.loads(path.read_text())


def fixture(site, root, mode, phase, fd):
    restrict_threads()
    sock = socket.socket(fileno=fd)
    print('READY', flush=True)
    with sock, sock.makefile('rb') as stream:
        n = struct.unpack('!I', stream.read(4))[0]
        if n > 65536: raise ValueError('request cap')
        req = json.loads(stream.read(n))
        intent = read(root/'intent.json')
        if req['name'] != intent['name'] or req['phase'] != phase:
            raise ValueError('intent mismatch')
        sys.path.insert(0, str(site))
        import modal
        from importlib.metadata import version
        from grpclib import GRPCError, Status
        from grpclib.const import Handler, Cardinality
        from grpclib.server import Server
        from google.protobuf.empty_pb2 import Empty
        from modal_proto import api_pb2 as p
        assert version('modal') == '1.6.4' and Path(modal.__file__).is_relative_to(site)
        assert os.environ['MODAL_SANDBOX_V2'] == '1'
        methods = ['ClientHello','AppGetOrCreate','ImageFromId','AuthTokenGet',
                   'SandboxCreateV2','SandboxGetFromNameV2','SandboxTagsGetV2',
                   'SandboxTerminateV2','SandboxWaitV2']
        trace = []
        allocated = root/'fixture-allocation.json'
        terminated = root/'fixture-termination.json'
        meta = p.SandboxHandleMetadata(app_id=APP_ID)

        async def dispatch(method, stream):
            r = await stream.recv_message()
            trace.append([method, int(stream.metadata['x-retry-attempt']),
                          stream.metadata['x-idempotency-key']])
            if method == 'ClientHello': out = p.ClientHelloResponse()
            elif method == 'AppGetOrCreate':
                assert r.app_name == APP and r.environment_name == ENV
                assert not r.object_creation_type
                out = p.AppGetOrCreateResponse(app_id=APP_ID)
            elif method == 'ImageFromId':
                assert r.image_id == IMAGE
                out = p.ImageFromIdResponse(image_id=IMAGE)
            elif method == 'AuthTokenGet':
                token = base64.urlsafe_b64encode(json.dumps({'exp': time.time()+3600}).encode()).decode().rstrip('=')
                out = p.AuthTokenGetResponse(token='fixture.'+token+'.fixture')
            elif method == 'SandboxCreateV2':
                assert phase == ACTIVE[0] and r.app_id == APP_ID
                assert r.definition.name == intent['name'] and r.definition.image_id == IMAGE
                assert r.definition.timeout_secs == 300 and r.definition.runtime == 'vm'
                assert r.definition.network_access.network_access_type == p.NetworkAccess.BLOCKED
                assert r.definition.resources.milli_cpu == r.definition.resources.milli_cpu_max == 1000
                assert r.definition.resources.memory_mb == r.definition.resources.memory_mb_max == 2048
                tags = {t.tag_name:t.tag_value for t in r.tags}
                assert tags == {'custody':intent['name']}
                if not allocated.exists(): write_new(allocated, {'id':SANDBOX,'name':intent['name'],'tags':tags})
                # The fixture, not the SDK, ensures one simulated allocation.
                if mode == 'crash': os._exit(72)
                if mode != 'success': raise GRPCError(Status.UNAVAILABLE, 'fixture response lost')
                out = p.SandboxCreateV2Response(sandbox_id=SANDBOX, metadata=meta)
            elif method == 'SandboxGetFromNameV2':
                assert r.app_name == APP and r.environment_name == ENV and r.sandbox_name == intent['name']
                if mode == 'missing' or not allocated.exists(): raise GRPCError(Status.NOT_FOUND, 'fixture lookup absent')
                out = p.SandboxGetFromNameResponse(sandbox_id=SANDBOX, metadata=meta)
            elif method == 'SandboxTagsGetV2':
                assert r.sandbox_id == SANDBOX and allocated.exists()
                tags = read(allocated)['tags'] if mode != 'foreign' else {'custody':'different'}
                out = p.SandboxTagsGetResponse(tags=[p.SandboxTag(tag_name=k,tag_value=v) for k,v in tags.items()])
            elif method == 'SandboxTerminateV2':
                assert phase == 'termination' and r.sandbox_id == SANDBOX and allocated.exists()
                write_new(terminated, {'id':SANDBOX})
                out = p.SandboxTerminateResponse()
            elif method == 'SandboxWaitV2':
                assert r.sandbox_id == SANDBOX and allocated.exists()
                out = p.SandboxWaitResponse(metadata=meta)
                if terminated.exists(): out.result.status = p.GenericResult.GENERIC_STATUS_TERMINATED
            else: raise AssertionError(method)
            await stream.send_message(out)

        class Service:
            def __mapping__(self):
                result = {}
                for name in methods:
                    method = p.DESCRIPTOR.services_by_name['ModalClient'].methods_by_name[name]
                    async def call(stream, name=name): await dispatch(name, stream)
                    cls = lambda d: Empty if d.name == 'Empty' else getattr(p, d.name)
                    result['/modal.client.ModalClient/'+name] = Handler(call, Cardinality.UNARY_UNARY, cls(method.input_type), cls(method.output_type))
                return result
        loop = asyncio.new_event_loop(); ready = threading.Event(); endpoint = {}
        async def serve():
            server = Server([Service()]); await server.start('127.0.0.1',0)
            endpoint.update(server=server,port=server._server.sockets[0].getsockname()[1]); ready.set()
        def run():
            asyncio.set_event_loop(loop); loop.run_until_complete(serve()); loop.run_forever(); loop.close()
        thread = threading.Thread(target=run); thread.start()
        assert ready.wait(3)
        os.environ['MODAL_SERVER_URL'] = f"http://127.0.0.1:{endpoint['port']}"
        c = None; report = {'phase':phase, 'id':None, 'terminal':False, 'error':None}
        try:
            c = modal.Client.from_credentials('offline-id','offline-secret'); c.hello()
            app = modal.App.lookup(APP,environment_name=ENV,client=c,create_if_missing=False)
            if app.app_id != APP_ID: raise ValueError('app identity mismatch')
            if phase == ACTIVE[0]:
                sb = modal.Sandbox.create('true',app=app,name=intent['name'],tags={'custody':intent['name']},
                     image=modal.Image.from_id(IMAGE,client=c),cpu=(1,1),memory=(2048,2048),timeout=300,
                     runtime='vm',block_network=True,client=c)
                report['id'] = sb.object_id
            else:
                known = req['known_id']
                sb = (modal.Sandbox.from_id(known,client=c) if known else
                      modal.Sandbox.from_name(APP,intent['name'],environment_name=ENV,include_terminated=True,client=c))
                if sb.get_tags() != {'custody':intent['name']}: raise ValueError('custody tag mismatch')
                report['id'] = sb.object_id
                if phase == 'termination':
                    # Preserve identity before requesting termination, even if its reply is lost.
                    write_new(root/'cleanup-id.json', {'id':sb.object_id,'name':intent['name']})
                    if sb.poll() is None: sb.terminate(wait=False)
                report['terminal'] = sb.poll() is not None
        except Exception as exc: report['error'] = type(exc).__name__+': '+str(exc)[:256]
        finally:
            if c is not None: c.close()
            async def shutdown():
                endpoint['server'].close(); await endpoint['server'].wait_closed()
            asyncio.run_coroutine_threadsafe(shutdown(),loop).result(3)
            loop.call_soon_threadsafe(loop.stop); thread.join(3)
            assert not thread.is_alive()
        report['trace'] = trace
        raw = json.dumps(report).encode(); sock.sendall(struct.pack('!I',len(raw))+raw)
        # Keep namespace alive for final external sample; no further SDK calls.
        sys.stdin.read(1)


def run(site, root, mode):
    if mode not in ('success','lost','missing','foreign','crash'):
        raise ValueError('unknown fixture mode')
    root.mkdir(mode=0o700)
    intent = {'name':'offline-'+uuid.uuid4().hex,'app':APP,'app_id':APP_ID,'environment':ENV}
    write_new(root/'intent.json', intent)
    app_caps = dict.fromkeys(PHASES,65536); app_caps['receipt']=4*RECEIPT
    lifecycle_screen({p:app_caps[p]+MANAGEMENT for p in PHASES},receipt_bytes=RECEIPT,receipt_allowances=4,retries=0)
    capacity_screen(storage_used=156873680487,egress_used=10737419,outstanding_storage=0,outstanding_egress=0,checkpoint_storage=CHECKPOINT_STORAGE,checkpoint_egress=CHECKPOINT_EGRESS)
    financial_screen(gross=D('3.01932453'),compute_upper=D('1.17'),uncertainty=D('.02'),billed=D(0),cpu_hour=D('.141912'),memory_gib_hour=D('.024012'),egress_gib=D('.09'),other_upper=D('.01'))
    boundary = OfflineBoundary(app_caps,seconds=45,cleanup_seconds=22,reconciliation_seconds=10)
    # Only create/custody and cleanup are exercised, not billing or archive work.
    boundary.next_phase = 2
    workers = {}; results = {}; measured = {}; known = None
    try:
        for phase in ACTIVE:
            a,b = socket.socketpair()
            env = {'PATH':'/usr/bin:/bin:/usr/sbin','HOME':str(root),'MODAL_CONFIG_PATH':str(root/'absent.toml'),
                   'LANG':'C','MODAL_DISABLE_API_PROXY':'1','MODAL_SANDBOX_V2':'1'}
            cmd = ['/usr/bin/unshare','--user','--map-root-user','--net','--','/bin/sh','-c',
                   '/usr/sbin/ip link set lo up && exec "$@"','offline-custody',sys.executable,'-I','-B',str(Path(__file__).resolve()),
                   '--child',str(site),str(root),mode,phase,str(b.fileno())]
            try: proc = subprocess.Popen(cmd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,start_new_session=True,close_fds=True,pass_fds=(b.fileno(),))
            finally: b.close()
            workers[phase]=(proc,a)
            assert readline(proc,min(time.monotonic()+5,boundary.work_end))=='READY'
        baselines = {p:sample(w[0].pid) for p,w in workers.items()}
        assert len({v[0][0] for v in baselines.values()})==3 and all(v[1]==(0,0) for v in baselines.values())
        for phase in ACTIVE:
            if phase=='termination': boundary.abandon_work()
            if phase=='reconciliation' and (root/'cleanup-id.json').exists():
                custody=read(root/'cleanup-id.json')
                if custody['name'] != intent['name'] or (known is not None and known != custody['id']):
                    raise ValueError('cleanup identity drift')
                if known is None:
                    known=custody['id']; write_new(root/'known-id.json',custody)
            proc,a=workers[phase]
            if phase==ACTIVE[0]: write_new(root/'create-attempt.json',intent)
            try:
                raw=boundary.exchange(phase,json.dumps({'phase':phase,'name':intent['name'],'known_id':known}).encode(),a)
                results[phase]=json.loads(raw)
                if results[phase]['phase'] != phase: raise ValueError('phase receipt mismatch')
                # The frame is received only after client closure. Sample before reaping.
                measured[phase]=delta(baselines[phase],sample(proc.pid,baselines[phase][0]))
                if measured[phase]+UNCERTAINTY+READY_ALLOWANCE>MANAGEMENT: raise ValueError('management threshold exceeded')
                if results[phase]['id'] and not results[phase]['error']:
                    if known is not None and known!=results[phase]['id']: raise ValueError('resource identity drift')
                    if known is None:
                        known=results[phase]['id']; write_new(root/'known-id.json',{'id':known,'name':intent['name']})
            except Exception as exc:
                results.setdefault(phase,{})['controller_error']=type(exc).__name__+': '+str(exc)
            finally:
                a.close()
                if proc.poll() is None: os.killpg(proc.pid,9)
                proc.wait(timeout=1); proc.stdout.close(); proc.stdin.close()
        app=boundary.report()
        total=app['total']+sum(measured.values())+len(measured)*(UNCERTAINTY+READY_ALLOWANCE)
        terminal_evidence=(known is not None and all(
            results[p].get('id')==known and results[p].get('terminal') and not results[p].get('error') and not results[p].get('controller_error')
            for p in ACTIVE[1:]))
        confirmed = terminal_evidence and len(measured)==3 and total<=INSPECTION and not any(r.get('controller_error') for r in results.values())
        # A recovered orphan does not turn failed creation into a successful work result.
        return {'mode':mode,'results':results,'management_rx_tx':measured,'application_bytes':app['total'],
                'partial_plus_allowances':total,'fixture_cleanup_confirmed':confirmed,
                'fixture_terminal_evidence':terminal_evidence,'measurement_complete_for_exercised_phases':len(measured)==3,
                'unexercised_phases':[p for p in PHASES if p not in ACTIVE],'live_admitted':False,
                'remote_cleanup_verified':False,'full_lifecycle_qualified':False,'reservation':INSPECTION}
    finally:
        for proc,a in workers.values():
            a.close()
            if proc.poll() is None: os.killpg(proc.pid,9)
            proc.wait(timeout=1); proc.stdout.close(); proc.stdin.close()


if __name__=='__main__':
    if sys.argv[1]=='--child': fixture(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4],sys.argv[5],int(sys.argv[6]))
    else: print(json.dumps(run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3]),sort_keys=True))
