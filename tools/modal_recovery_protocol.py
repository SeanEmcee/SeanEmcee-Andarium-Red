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


# Modal reports a total CMD ARG_MAX of 65536 bytes. Include all UTF-8
# arguments and terminators, with additional margin for provider accounting.
CMD_LIMIT = 60000
PART_SIZE = 30000
STAGED_CAP = 264192


def command_size(command):
    if any(not isinstance(a,str) or '\0' in a for a in command):
        raise ValueError('invalid command argument')
    return sum(len(a.encode('utf-8'))+1 for a in command)


def checked_command(command):
    if command_size(command)>CMD_LIMIT:
        raise ValueError('command exceeds conservative provider ARG_MAX budget')
    return command


def write_part():
    import os,re,sys
    from pathlib import Path
    path,index,count,data=sys.argv[1:]
    if not re.fullmatch(r'/tmp/andarium-recovery-input-[0-9a-f]{24}',path):
        raise ValueError('invalid private staging path')
    if not re.fullmatch(r'[0-8]',index) or not re.fullmatch(r'[1-9]',count):
        raise ValueError('invalid part index')
    i,n=int(index),int(count)
    if i>=n or not 0<len(data)<=30000 or not data.isascii():
        raise ValueError('invalid part bytes')
    root=Path(path)
    if i==0:
        root.mkdir(mode=0o700,exist_ok=False)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('invalid stage directory')
    fd=os.open(root/str(i),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as f:
        f.write(data.encode('ascii'))
    print('STAGED_PART='+index,flush=True)


def load_parts(path,count,length,seal):
    import hashlib,json,os,re,stat
    from pathlib import Path
    if not re.fullmatch(r'/tmp/andarium-recovery-input-[0-9a-f]{24}',path):
        raise ValueError('invalid private staging path')
    if not re.fullmatch(r'[1-9]',count) or not re.fullmatch(r'[1-9][0-9]{0,5}',length) or not re.fullmatch(r'[0-9a-f]{64}',seal):
        raise ValueError('invalid staged envelope')
    n,size=int(count),int(length)
    if not 0<size<=264192 or n!=(size+29999)//30000:
        raise ValueError('invalid staged length')
    root=Path(path)
    if root.is_symlink() or not root.is_dir() or {x.name for x in root.iterdir()}!={str(i) for i in range(n)}:
        raise ValueError('missing or unexpected part')
    raw=bytearray()
    for i in range(n):
        expected=min(30000,size-len(raw))
        fd=os.open(root/str(i),os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ValueError('invalid part type')
            data=f.read(expected+1)
        if len(data)!=expected:
            raise ValueError('staged part length mismatch')
        raw.extend(data)
    if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=seal:
        raise ValueError('staged envelope digest mismatch')
    args=json.loads(raw)
    if not isinstance(args,list) or not 3<=len(args)<=19 or any(not isinstance(a,str) for a in args):
        raise ValueError('invalid staged arguments')
    # Remove only our authenticated temporary parts, never source or Volume.
    for i in range(n):
        (root/str(i)).unlink()
    root.rmdir()
    return args


def staged_commands(source,args,nonce):
    if not re.fullmatch(r'[0-9a-f]{24}',nonce):
        raise ValueError('invalid stage identity')
    envelope=json.dumps(args,ensure_ascii=True,separators=(',',':'))
    if not 0<len(envelope)<=STAGED_CAP:
        raise ValueError('staged argument envelope exceeds cap')
    path='/tmp/andarium-recovery-input-'+nonce
    parts=[envelope[i:i+PART_SIZE] for i in range(0,len(envelope),PART_SIZE)]
    writer=inspect.getsource(write_part)+'\nwrite_part()\n'
    commands=[checked_command(('python3','-B','-c',writer,path,str(i),str(len(parts)),part))
              for i,part in enumerate(parts)]
    # The original guest source and verified parser remain unchanged.
    bootstrap='import sys\n'+inspect.getsource(load_parts)+'\nsys.argv=[sys.argv[0],*load_parts(*sys.argv[1:])]\n'
    final=checked_command(('python3','-B','-c',bootstrap+source,path,str(len(parts)),
                           str(len(envelope)),hashlib.sha256(envelope.encode('ascii')).hexdigest()))
    return commands,final


def stage_and_execute(sandbox,source,args,timeout):
    import secrets
    commands,final=staged_commands(source,args,secrets.token_hex(12))
    for i,command in enumerate(commands):
        proc=sandbox.exec(*command,timeout=15)
        raw=''
        for block in proc.stdout:
            if not isinstance(block,str) or len(raw)+len(block)>128:
                raise ValueError('invalid staging receipt')
            raw+=block
        if proc.wait()!=0 or raw.strip()!='STAGED_PART='+str(i):
            raise ValueError('guest staging command failed')
        print('GUEST_INPUT_PART='+str(i+1)+'/'+str(len(commands))+
              ' CMD_BYTES='+str(command_size(command)),flush=True)
    print('GUEST_FINAL_CMD_BYTES='+str(command_size(final)),flush=True)
    return sandbox.exec(*final,timeout=timeout)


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
    process=stage_and_execute(sandbox,source,args,timeout)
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
    old=('python3','-B','-c',first_source(),*args)
    if command_size(old)<=65536:
        raise ValueError('actual prior oversized command not reproduced')
    import secrets
    nonce=secrets.token_hex(12)
    # Execute the exact staging commands on the free runner against real
    # authenticated bytes. Final command checks the real manifest, not Android.
    verifier=common_source()+ 'MANIFEST_SHA='+repr(MANIFEST_SHA)+'\nSAMPLE='+repr(SAMPLE)+'\n'+inspect.getsource(pins)+'\nprint(len(pins(decode_payload(sys.argv[1:],2097152))))'
    commands,final=staged_commands(verifier,args,nonce)
    live_commands,live_final=staged_commands(first_source(),args,nonce)
    assert commands==live_commands
    for i,cmd in enumerate(commands):
        result=subprocess.check_output(cmd,text=True,timeout=15)
        if result.strip()!='STAGED_PART='+str(i):
            raise ValueError('actual manifest stage failed')
    if subprocess.check_output(final,text=True,timeout=15).strip()!='1239':
        raise ValueError('actual manifest staged verification failed')
    print('REPRODUCED_OLD_FULL_CMD_BYTES='+str(command_size(old)))
    print('STAGED_MANIFEST_PARTS='+str(len(commands)))
    print('MAX_NEW_FULL_CMD_BYTES='+str(max(map(command_size,[*live_commands,live_final]))))
    print('ACTUAL_MANIFEST_STAGED_ROUNDTRIP_PASS; NO_NEW_ALLOCATION; NO_VOLUME_WRITES')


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
    reject(lambda:checked_command(('python3','x'*65536)))
    assert command_size(('é',))==3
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
    print('PASS: bounded staged no-stdin transport, full-command byte guard, split receipt streaming, skipped/regressing/failed receipt rejection and real guest2 subprocess archive recovery; local only')


if __name__=='__main__':
    if sys.argv[1:]==['--selftest']:
        selftest()
    elif sys.argv[1:]==['--inspect-manifest']:
        inspect_manifest()
    else:
        raise SystemExit('no allocation or remote write entrypoint')
