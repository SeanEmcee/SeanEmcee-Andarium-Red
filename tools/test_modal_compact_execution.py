"""New exact compact command and pinned SDK contract; no provider calls."""
from datetime import datetime,timezone,timedelta
from decimal import Decimal
import hashlib
import importlib.metadata
import inspect
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import patch

import modal_compact_execution as e
import modal_compact_provider as provider
import modal_prepare_once as original
from modal_compact_completion import attempt_receipt,control,make_window
from modal_compact_runtime import PhaseBudget
from modal_compact_topology import CompactCapacity,GIB
from modal_checkpoint_transport import PINS
from modal_dependency_ingress import encode
from test_modal_compact_credit_budget import proof, RATE as CREDIT_RATE

SOURCE='d'*40
PLAN=CompactCapacity(8*1024**2,146*GIB,0,0,0)
RATE=CREDIT_RATE
BUDGET=e.REVIEWED_PHASES
IDENT=PINS|{'phase':'source-prepared','prepared_source_sha256':'a'*64,
    'kernel_sha256':e.KERNEL_SHA,'toolchain_sha256':'b'*64}
ROOT=Path(__file__).resolve().parent

def dashboard():
    return {'workspace':'seanemcee','observed_utc':datetime.now(timezone.utc).isoformat(),
      'storage_upper_bytes':PLAN.storage_used,'egress_upper_bytes':0,
      'storage_allowance_bytes':1024*GIB,'egress_allowance_bytes':1024*GIB,
      'included_compute_usd':30,'monthly_limit_usd':30,'out_of_pocket_limit_usd':0}

def reject(fn,kind=ValueError):
    try:fn()
    except kind:return
    raise AssertionError('unsafe command accepted')

def sdk():
    import modal
    assert importlib.metadata.version('modal')=='1.6.4'
    contracts=[
        (modal.Sandbox.create,{'app','image','name','runtime','cpu','memory','timeout','block_network','volumes','secrets'}),
        (modal.Sandbox.exec,{'timeout','text'}),
        (modal.Sandbox.mount_image,{'self'}),
        (modal.Sandbox.terminate,{'wait'}),
        (modal.Sandbox.poll,{'self'}),
        (modal.Volume.from_name,{'environment_name','create_if_missing'}),
        (modal.Volume.with_mount_options,{'read_only','sub_path'}),
        (modal.Volume.read_file,{'path'}),
        (modal.Volume.batch_upload,{'force'}),
    ]
    for fn,required in contracts:
        actual=set(inspect.signature(fn).parameters)
        assert required<=actual,(fn.__name__,required-actual)
    assert hasattr(modal.Sandbox,'filesystem')
    # The public configuration call on a lazy handle must remain local.
    # Network namespace has no external interfaces; no hydration requested.
    handle=modal.Volume.from_name('andarium-red-cache',environment_name='main',create_if_missing=False)
    assert isinstance(handle.with_mount_options(read_only=False,sub_path='/'),modal.Volume)
    print('PINNED_MODAL_1_6_4_OFFLINE_SDK_CONTRACT_PASS; NO_PROVIDER_ACCESS',flush=True)

def command_protocol():
    files=e.source_bundle(ROOT)
    expected=e.seals(files)
    assert e.GEN==provider.GEN
    now=datetime.now(timezone.utc)
    evidence=make_window(dashboard()|{'observed_utc':now.isoformat()},now,now+timedelta(seconds=1600))
    credit=proof(evidence);writer_end=(now+timedelta(seconds=1200)).isoformat()
    def request(window=evidence,seconds=1100,end=writer_end,phases=BUDGET):
        return e.request(SOURCE,PLAN,window,1600,RATE,phases,seconds,files,
                         credit_budget=proof(window),writer_expires_utc=end)
    raw=request()
    digest=hashlib.sha256(raw).hexdigest()
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve();tools=root/'tools';tools.mkdir();vol=root/'volume';vol.mkdir()
        for name,data in files.items():(tools/name).write_bytes(data)
        attempt=vol/control(e.GEN)/'attempt.json'
        attempt.parent.mkdir(parents=True)
        attempt.write_bytes(attempt_receipt(SOURCE,e.GEN,8*GIB,PLAN,1600,RATE,credit_budget=credit))
        plan,budget,deadline,doc=e.checked_request(raw,digest,tools,vol)
        assert plan==PLAN and budget==BUDGET and doc['sources']==expected
        assert 0<deadline-monotonic()<=1100
        # Admission was fresh, but 15 minutes have elapsed in transit/runtime.
        # A relative 1000-second guest request must not renew the original
        # absolute expiry; a viable shorter phase window remains.
        delayed_now=datetime.now(timezone.utc)
        observed=delayed_now-timedelta(minutes=11)
        delayed=make_window(dashboard()|{'observed_utc':observed.isoformat()},
                            observed,observed+timedelta(minutes=30))
        delayed_writer=(delayed_now+timedelta(seconds=840)).isoformat()
        late=request(delayed,1200,delayed_writer)
        attempt.write_bytes(attempt_receipt(SOURCE,e.GEN,8*GIB,PLAN,1600,RATE,credit_budget=proof(delayed)))
        _,_,late_end,_=e.checked_request(late,hashlib.sha256(late).hexdigest(),tools,vol)
        assert 990<late_end-monotonic()<=1020
        expired=make_window(dashboard()|{'observed_utc':(delayed_now-timedelta(minutes=31)).isoformat()},
                            delayed_now-timedelta(minutes=31),delayed_now-timedelta(minutes=1))
        stale=request(expired,1100,writer_end)
        reject(lambda:e.checked_request(stale,hashlib.sha256(stale).hexdigest(),tools,vol))
        attempt.write_bytes(attempt_receipt(SOURCE,e.GEN,8*GIB,PLAN,1600,RATE,credit_budget=credit))
        reject(lambda:e.checked_request(raw,'0'*64,tools,vol))
        reject(lambda:request(seconds=600))
        reject(lambda:request(phases=PhaseBudget(90,20,90)))
        # Add a substantial extension, avoiding scheduling jitter at a one-second boundary.
        too_long=request(end=(now+timedelta(seconds=1300)).isoformat())
        reject(lambda:e.checked_request(too_long,hashlib.sha256(too_long).hexdigest(),tools,vol))
        entry=tools/e.ENTRY
        entry.write_bytes(files[e.ENTRY]+b'\n')
        reject(lambda:e.checked_request(raw,digest,tools,vol))
        entry.write_bytes(files[e.ENTRY])
        attempt.write_bytes(b'tampered')
        reject(lambda:e.checked_request(raw,digest,tools,vol))
        # Import the actual isolated delivery bundle, without repository
        # source on sys.path. No local guest writes or original preparation.
        subprocess.run([sys.executable,'-I','-B','-c',
            'import sys;sys.path.insert(0,sys.argv[1]);import modal_compact_entry,modal_compact_guest,modal_compact_execution',str(tools)],
            check=True,timeout=20)
    result={'request_sha256':digest,'identity':IDENT,'manifest_sha256':'c'*64,'encoded_bytes':123}
    line='COMPACT_LOCAL_RESULT='+encode(result).decode().strip()
    assert e.result_from_output(line,PLAN,digest)['encoded_bytes']==123
    reject(lambda:e.result_from_output(line+'\n'+line,PLAN,digest))
    reject(lambda:e.result_from_output(line,PLAN,'0'*64))
    reject(lambda:e.result_from_output('COMPACT_LOCAL_RESULT='+encode(result|{'encoded_bytes':True}).decode().strip(),PLAN,digest))
    copied={};commands=[]
    def copy(p,path):copied[path]=p.read_bytes()
    def text_exec(sb,args,end,cap=1024**2):
        commands.append((args,end,cap))
        if args[0]=='sha256sum':
            return hashlib.sha256(copied[args[1]]).hexdigest()+'  '+args[1]+'\n'
        assert args[:3]==['python3','-B',str(e.TOOLS/e.ENTRY)]
        doc=json.loads(args[3]);assert hashlib.sha256(args[3].encode()).hexdigest()==args[4]
        assert 0<doc['seconds']<=1280
        return 'COMPACT_LOCAL_RESULT='+encode(result|{'request_sha256':args[4]}).decode().strip()
    sb=NS(filesystem=NS(copy_from_local=copy))
    end=monotonic()+1300
    writer_deadline=monotonic()+1100
    writer_expiry=(datetime.now(timezone.utc)+timedelta(seconds=1100)).isoformat()
    with patch.object(original,'text_exec',side_effect=text_exec):
        out=e.stage_and_execute(sb,files,source=SOURCE,plan=PLAN,evidence=evidence,
            duration=1600,estimate=RATE,budget=BUDGET,deadline=end,writer_deadline=writer_deadline,
            writer_expires_utc=writer_expiry,credit_budget=credit)
    assert out['encoded_bytes']==123
    assert len(copied)==len(e.NAMES) and len(commands)==len(e.NAMES)+1
    assert commands[-1][1]==min(writer_deadline,end-BUDGET.independent_seconds) and commands[-1][2]==e.OUTPUT_CAP
    # Actual provider entry remains locked; no bound writer required.
    reject(lambda:provider.execute_bound(None,BUDGET))
    print('EXACT_COMPACT_GUEST_SOURCE_REQUEST_RESULT_AND_DEADLINE_PASS; RUNTIME_LOCK_PRESERVED',flush=True)

if __name__=='__main__':
    sdk()
    command_protocol()
