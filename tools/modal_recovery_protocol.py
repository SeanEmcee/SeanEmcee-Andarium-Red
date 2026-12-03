"""Bounded recovery data-plane protocol for an already authorized sandbox.

No Sandbox.create, new authorization, Volume writes, or compiler entrypoint.
Avoid the previous stdin EOF/drain dependency. Only reviewed public manifest
bytes and a small synthetic archive are placed in command arguments.
"""
import base64
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zlib

from modal_existing_input_evidence import MANIFEST, MANIFEST_SHA, SAMPLE, CAP, pins, read_bounded
from modal_restored_base_verify import git, verify_projects
import modal_checkpoint_stage as staging

CHUNK = 16384
ENCODED_CAP = 262144
FIXTURE_CAP = 131072
STAMP = 1700000000123456789


def encode_payload(raw, cap):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= cap:
        raise ValueError('invalid raw payload bounds')
    encoded = base64.b64encode(zlib.compress(raw, 9)).decode('ascii')
    if not 0 < len(encoded) <= ENCODED_CAP:
        raise ValueError('compressed argument payload exceeds reviewed bound')
    return [str(len(raw)), hashlib.sha256(raw).hexdigest(),
            *[encoded[i:i+CHUNK] for i in range(0,len(encoded),CHUNK)]]


def decode_payload(args, cap):
    if not 3 <= len(args) <= 18 or not re.fullmatch(r'[1-9][0-9]{0,6}',args[0]):
        raise ValueError('invalid argument envelope')
    count = int(args[0])
    if not 0 < count <= cap or not re.fullmatch(r'[0-9a-f]{64}',args[1]):
        raise ValueError('invalid argument length or digest')
    chunks = args[2:]
    if any(not 0 < len(c) <= 16384 for c in chunks) or sum(map(len,chunks)) > 262144:
        raise ValueError('invalid argument chunk bounds')
    compressed = base64.b64decode(''.join(chunks),validate=True)
    d = zlib.decompressobj()
    raw = d.decompress(compressed,count+1)
    if len(raw)!=count or not d.eof or d.unconsumed_tail or d.unused_data:
        raise ValueError('compressed argument length or framing mismatch')
    if hashlib.sha256(raw).hexdigest()!=args[1]:
        raise ValueError('argument payload integrity mismatch')
    return raw


def emit(phase, **fields):
    print(json.dumps({'phase':phase,**fields},sort_keys=True),flush=True)


def capture_fixture(fixture):
    fixture.mkdir(mode=0o700,exist_ok=False)
    (fixture/'Case').write_bytes(os.urandom(16384))
    (fixture/'case').write_bytes(b'lowercase')
    (fixture/'Case').chmod(0o751)
    os.utime(fixture/'Case',ns=(1700000000123456789,1700000000123456789))
    os.link(fixture/'Case',fixture/'hard')
    (fixture/'sym').symlink_to('Case')
    archive=subprocess.check_output(['tar','--format=pax','-cf','-','-C',str(fixture.parent),fixture.name],timeout=10)
    if not 0<len(archive)<=131072:
        raise ValueError('fixture archive cap')
    return {'archive':base64.b64encode(archive).decode('ascii'),
            'archive_sha256':hashlib.sha256(archive).hexdigest(),
            'file_sha256':hashlib.sha256((fixture/'Case').read_bytes()).hexdigest()}


def restore_fixture(raw, file_hash):
    import tempfile
    def check(stage):
        p=stage/'andarium-recovery-fixture'
        f=p/'Case'
        if hashlib.sha256(f.read_bytes()).hexdigest()!=file_hash or (p/'case').read_bytes()!=b'lowercase':
            raise ValueError('fixture content mismatch')
        if f.stat().st_mtime_ns!=1700000000123456789 or f.stat().st_mode&0o777!=0o751:
            raise ValueError('fixture metadata mismatch')
        if not os.path.samefile(f,p/'hard') or (p/'sym').readlink()!=Path('Case'):
            raise ValueError('fixture links mismatch')
    with tempfile.TemporaryDirectory() as t:
        archive=Path(t)/'fixture.tar'
        archive.write_bytes(raw)
        stage_archive(archive,t,roots={'andarium-recovery-fixture'},max_bytes=131072,max_entries=20,check=check)


def common_source():
    return ('import base64,hashlib,json,os,platform,re,subprocess,sys,zlib,xml.etree.ElementTree as ET\n'
            'from pathlib import Path,PurePosixPath\n'
            +inspect.getsource(decode_payload)+'\n'+inspect.getsource(emit)+'\n')


def first_source():
    return (common_source()
            +'MANIFEST_SHA='+repr(MANIFEST_SHA)+'\nSAMPLE='+repr(SAMPLE)+'\n'
            +inspect.getsource(pins)+'\n'+inspect.getsource(git)+'\n'
            +inspect.getsource(verify_projects)+'\n'+inspect.getsource(capture_fixture)+'\n'
            +r"""
emit('guest_started')
try:
    if platform.system()!='Linux' or platform.machine()!='x86_64':
        raise ValueError('wrong guest architecture')
    root=Path('/work/aosp17')
    if not (root/'.repo/manifest.xml').is_file():
        raise ValueError('snapshot Repo manifest missing')
    emit('manifest_input_begin')
    expected=pins(decode_payload(sys.argv[1:],2097152))
    emit('manifest_verified',count=len(expected))
    count=verify_projects(root,expected,workers=4,timeout=180,
        progress=lambda done,total,elapsed:emit('base_progress',done=done,total=total,elapsed=elapsed))
    if count!=1239:
        raise ValueError('base verification incomplete')
    free=os.statvfs(root).f_bavail*os.statvfs(root).f_frsize
    if free<300*1024**3:
        raise ValueError('experimental fresh storage floor not met')
    emit('base_identity_complete',count=count,free_bytes=free)
    emit('fixture_ready',**capture_fixture(Path('/tmp/andarium-recovery-fixture')))
except Exception as exc:
    emit('failed',error=type(exc).__name__)
    raise SystemExit(1) from None
""")


def second_source():
    original=Path(staging.__file__).read_text().split("\nif __name__ == '__main__':",1)[0]
    return (original+'\n'+common_source()+inspect.getsource(restore_fixture)+'\n'
            +r"""
emit('guest_started')
try:
    if not re.fullmatch(r'[0-9a-f]{64}',sys.argv[1]):
        raise ValueError('invalid file digest')
    emit('fixture_input_begin')
    raw=decode_payload(sys.argv[2:],131072)
    restore_fixture(raw,sys.argv[1])
    emit('fixture_restored')
except Exception as exc:
    emit('failed',error=type(exc).__name__)
    raise SystemExit(1) from None
""")


class Receipts:
    """Check an ordered, bounded line protocol; never log archive contents."""
    def __init__(self, number, report=print):
        if number not in (1,2):
            raise ValueError('invalid guest number')
        self.number,self.report=number,report
        self.total=0
        self.buffer=''
        self.phases=[]
        self.done=-1
        self.elapsed=0
        self.result=None

    def feed(self,block):
        if not isinstance(block,str):
            raise ValueError('invalid guest output type')
        self.total+=len(block.encode())
        if self.total>262144:
            raise ValueError('guest output cap exceeded')
        self.buffer+=block
        while '\n' in self.buffer:
            line,self.buffer=self.buffer.split('\n',1)
            self.line(line)

    def line(self,line):
        row=json.loads(line)
        if not isinstance(row,dict) or not isinstance(row.get('phase'),str):
            raise ValueError('invalid guest receipt')
        phase=row['phase']
        if phase=='failed':
            if set(row)!={'phase','error'} or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}',row['error']):
                raise ValueError('invalid error receipt')
            self.report('GUEST_FAILURE='+row['error']+' LAST_PHASE='+str(self.phases[-1] if self.phases else 'none'),flush=True)
            raise ValueError('guest reported failure')
        if phase=='base_progress':
            if self.number!=1 or self.phases[-1:]!=['manifest_verified'] or set(row)!={'phase','done','total','elapsed'}:
                raise ValueError('unexpected progress receipt')
            expected=0 if self.done<0 else min(self.done+50,1239)
            if (type(row['done']) is not int or row['done']!=expected or row['done']<=self.done
                or row['total']!=1239 or type(row['elapsed']) not in (float,int)
                or not self.elapsed<=row['elapsed']<=180):
                raise ValueError('invalid or regressing progress')
            self.done,self.elapsed=row['done'],row['elapsed']
            self.report(f'BASE_PROGRESS={self.done}/1239 ELAPSED={self.elapsed}',flush=True)
            return
        order=(['guest_started','manifest_input_begin','manifest_verified','base_identity_complete','fixture_ready']
               if self.number==1 else ['guest_started','fixture_input_begin','fixture_restored'])
        if len(self.phases)>=len(order) or phase!=order[len(self.phases)]:
            raise ValueError('unexpected guest receipt sequence')
        if phase=='manifest_verified':
            if row!={'phase':phase,'count':1239}:
                raise ValueError('invalid manifest receipt')
        elif phase=='base_identity_complete':
            if (set(row)!={'phase','count','free_bytes'} or row['count']!=1239 or self.done!=1239
                or type(row['free_bytes']) is not int or row['free_bytes']<300*1024**3):
                raise ValueError('invalid base completion receipt')
        elif phase=='fixture_ready':
            if set(row)!={'phase','archive','archive_sha256','file_sha256'}:
                raise ValueError('invalid fixture receipt fields')
            if any(not isinstance(row[k],str) or not re.fullmatch(r'[0-9a-f]{64}',row[k])
                   for k in ('archive_sha256','file_sha256')):
                raise ValueError('invalid fixture digest')
            archive=base64.b64decode(row['archive'],validate=True)
            if not 0<len(archive)<=FIXTURE_CAP or hashlib.sha256(archive).hexdigest()!=row['archive_sha256']:
                raise ValueError('invalid fixture payload')
            self.result=(archive,row['archive_sha256'],row['file_sha256'])
        elif set(row)!={'phase'}:
            raise ValueError('unexpected receipt fields')
        self.phases.append(phase)
        self.report('GUEST_PHASE='+phase,flush=True)

    def finish(self,status):
        if self.buffer:
            raise ValueError('unterminated receipt')
        expected='fixture_ready' if self.number==1 else 'fixture_restored'
        if status!=0 or self.phases[-1:]!=[expected]:
            raise ValueError('guest incomplete or failed; no subsequent allocation')
        return self.result


def execute_existing(sandbox, number, raw, *, file_hash=None):
    """No allocation; caller must enforce single-use admission and termination."""
    if number==1:
        pins(raw)
        source=first_source()
        args=encode_payload(raw,CAP)
        timeout=220
    elif number==2:
        if not isinstance(file_hash,str) or not re.fullmatch(r'[0-9a-f]{64}',file_hash):
            raise ValueError('missing independent fixture file digest')
        source=second_source()
        args=[file_hash,*encode_payload(raw,FIXTURE_CAP)]
        timeout=60
    else:
        raise ValueError('invalid VM number')
    process=sandbox.exec('python3','-B','-c',source,*args,timeout=timeout)
    receipts=Receipts(number)
    for block in process.stdout:
        receipts.feed(block)
    return receipts.finish(process.wait())


def inspect_manifest():
    import modal
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    v=modal.Volume.from_name('andarium-red-cache',environment_name='main',create_if_missing=False)
    raw=read_bounded(v,MANIFEST,CAP)
    pins(raw)
    args=encode_payload(raw,CAP)
    if decode_payload(args,CAP)!=raw:
        raise ValueError('real manifest roundtrip mismatch')
    print('LIVE_MANIFEST_RAW_BYTES='+str(len(raw)))
    print('LIVE_MANIFEST_ARGUMENT_BYTES='+str(sum(map(len,args))))
    print('LIVE_MANIFEST_ARGUMENT_COUNT='+str(len(args)))
    print('ACTUAL_MANIFEST_ARGUMENT_ENVELOPE_PASS; NO_NEW_ALLOCATION; NO_VOLUME_WRITES')


def selftest():
    import tempfile
    def reject(fn):
        try: fn()
        except (ValueError,zlib.error,TypeError): return
        raise AssertionError('invalid protocol accepted')
    compile(first_source(),'<guest1>','exec')
    compile(second_source(),'<guest2>','exec')
    raw=b'public manifest fixture'*1000
    args=encode_payload(raw,CAP)
    assert decode_payload(args,CAP)==raw
    reject(lambda:decode_payload([str(len(raw)-1),*args[1:]],CAP))
    reject(lambda:decode_payload([args[0],'0'*64,*args[2:]],CAP))
    reject(lambda:decode_payload([*args,'AAAA'],CAP))
    reject(lambda:decode_payload(args,10))
    with tempfile.TemporaryDirectory() as t:
        fixture=capture_fixture(Path(t)/'andarium-recovery-fixture')
        archive=base64.b64decode(fixture['archive'])
        # Real subprocess, no stdin, actual original extraction implementation.
        class Process:
            def __init__(self,args,timeout):
                self.timeout=timeout
                self.p=subprocess.Popen([sys.executable,*args[1:]],stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
                self.stdout=self.p.stdout
            def wait(self):
                return self.p.wait(timeout=self.timeout)
        class Local:
            def exec(self,*args,timeout):
                return Process(args,timeout)
        assert execute_existing(Local(),2,archive,file_hash=fixture['file_sha256']) is None
        messages=[{'phase':'guest_started'},{'phase':'manifest_input_begin'},
                  {'phase':'manifest_verified','count':1239}]
        messages.extend({'phase':'base_progress','done':n,'total':1239,'elapsed':n/100}
                        for n in [*range(0,1201,50),1239])
        messages.extend([{'phase':'base_identity_complete','count':1239,'free_bytes':300*1024**3},
                         {'phase':'fixture_ready',**fixture}])
        transcript=''.join(json.dumps(m)+'\n' for m in messages)
        r=Receipts(1,report=lambda *a,**k:None)
        for i in range(0,len(transcript),137):
            r.feed(transcript[i:i+137])
        assert r.finish(0)==(archive,fixture['archive_sha256'],fixture['file_sha256'])
        reject(lambda:r.finish(-1))
        for rows in (messages[:-2]+messages[-1:],messages[:3]+messages[4:],
                     messages[:3]+[{'phase':'failed','error':'TimeoutError'}]):
            def invalid():
                p=Receipts(1,report=lambda *a,**k:None)
                p.feed(''.join(json.dumps(x)+'\n' for x in rows));p.finish(0)
            reject(invalid)
    print('PASS: bounded no-stdin transport, split receipt streaming, skipped/regressing/failed receipt rejection and real guest2 subprocess archive recovery; local only')


if __name__=='__main__':
    if sys.argv[1:]==['--selftest']:
        selftest()
    elif sys.argv[1:]==['--inspect-manifest']:
        inspect_manifest()
    else:
        raise SystemExit('no allocation or remote write entrypoint')
