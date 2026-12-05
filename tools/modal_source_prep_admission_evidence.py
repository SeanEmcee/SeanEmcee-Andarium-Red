"""Read-only evidence for the newly authorized source-preparation phase.

Never allocate, build an Image, mount a Volume, change settings, or write
provider resources. Cost breakdown is not proof of remaining egress bytes.
"""
from decimal import Decimal
import inspect
import json
import re
import subprocess

from modal_qualification_admission import rates_per_second
from modal_vm_qualification import inspect_provider


def numeric_fields(label, values):
    if not isinstance(values, dict):
        raise ValueError('unknown billing mapping schema')
    for key,value in sorted(values.items()):
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',key):
            raise ValueError('unreviewed billing field')
        if type(value) is not Decimal or not value.is_finite():
            raise ValueError('invalid billing value')
        print(label+' '+key+'='+str(value),flush=True)


def verify_retained_manifest(raw,proof):
    import hashlib
    from modal_checkpoint_transport import identity,SHA
    if not isinstance(raw,bytes) or not 0<len(raw)<=16384 or hashlib.sha256(raw).hexdigest()!=proof['manifest_sha256']:
        raise ValueError('retained synthetic manifest seal differs')
    m=json.loads(raw)
    if not isinstance(m,dict) or set(m)!={'schema','identity','chunks','bytes','sha256'} or m['schema']!=1:
        raise ValueError('retained synthetic manifest schema differs')
    identity(m['identity'])
    if m['identity']['prepared_source_sha256']!=proof['logical_sha256'] or m['bytes']!=proof['encoded_bytes'] or not SHA.fullmatch(m['sha256']):
        raise ValueError('retained synthetic manifest identity differs')
    if len(m['chunks'])!=1 or set(m['chunks'][0])!={'bytes','sha256'} or m['chunks'][0]['bytes']!=m['bytes'] or m['chunks'][0]['sha256']!=m['sha256']:
        raise ValueError('retained synthetic manifest chunk differs')
    if proof['synthetic_only'] is not True or proof['wire_quota_verified'] is not False:
        raise ValueError('synthetic scope differs')
    return m


def inspect_only():
    import modal
    import importlib.metadata
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK version drift')
    w=modal.Workspace.from_context()
    w.hydrate()
    if w.name!='seanemcee':
        raise ValueError('workspace mismatch')
    containers=json.loads(subprocess.check_output(
        ['modal','container','list','--env','main','--json'],text=True,timeout=30))
    if containers!=[]:
        raise ValueError('active containers')
    inspect_provider(modal)
    summary=w.billing.summary(cycle='2026-12')
    for name in ('metered_cost','billed_cost'):
        value=getattr(summary,name)
        if type(value) is not Decimal or not value.is_finite():
            raise ValueError('invalid billing evidence')
        print(name.upper()+'_USD='+str(value),flush=True)
    numeric_fields('METERED_RESOURCE_USD',summary.metered_cost_breakdown)
    numeric_fields('ADJUSTMENT_USD',summary.adjustments)
    # CLI JSON may contain usage/allowance quantities in addition to USD.
    # Print only finite numeric leaf fields with explicitly relevant keys.
    raw=subprocess.check_output(['modal','billing','summary','--for','2026-12','--json'],timeout=30)
    if len(raw)>262144:
        raise ValueError('billing JSON exceeds bound')
    obj=json.loads(raw,parse_float=Decimal)
    def walk(v,path=()):
        if len(path)>8:
            raise ValueError('billing JSON too deep')
        if isinstance(v,dict):
            for k,item in v.items():
                if isinstance(k,str) and re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',k):
                    walk(item,path+(k,))
        elif type(v) in (int,Decimal) and Decimal(v).is_finite():
            key='/'.join(path)
            if re.search(r'egress|allowance|storage|volume|credit',key,re.I):
                print('BILLING_QUANTITY_FIELD '+key+'='+str(v),flush=True)
    walk(obj)
    cpu,ram=rates_per_second(w.billing.rates())
    ceiling=1800*(8*cpu+64*ram)
    gross=max(summary.metered_cost,Decimal('1.61507752'))
    print('SOURCE_PREP_30_MIN_COMPUTE_CEILING_USD='+str(ceiling),flush=True)
    print('CONSERVATIVE_GROSS_WITH_FOUR_PRIOR_RESERVES_AND_NEW_AUTH='+str(gross+Decimal(7)),flush=True)
    if ceiling>Decimal('1.50') or gross+Decimal(7)>30 or summary.billed_cost>0:
        raise ValueError('budget gate failed')
    print('COMPUTE_ARITHMETIC_PASS_NOT_LAUNCH_ADMISSION')
    # Read-only qualification uses a separate $1 cap and 300-second limit.
    # This calculation does not authorize a create or prove current capacity.
    probe=300*(8*cpu+64*ram)
    if probe>Decimal('0.50') or gross+Decimal(7)+probe>Decimal(30):
        raise ValueError('five-minute read-only qualification reserve unavailable')
    print('READ_ONLY_300S_COMPUTE_RESERVE_USD='+str(probe),flush=True)
    print('READ_ONLY_PROBE_BUDGET_ARITHMETIC_PASS_NOT_ADMISSION',flush=True)
    for method,keys in (
        ('snapshot_directory',('path','timeout','ttl')),
        ('mount_image',('path','image')),
        ('create',('timeout','cpu','memory','runtime','block_network','outbound_domain_allowlist')),
        ('exec',('timeout','text'))):
        params=inspect.signature(getattr(modal.Sandbox,method)).parameters
        for key in keys:
            print('SDK_'+method.upper()+'_'+key.upper()+'='+str(key in params).upper())
    # Fresh observations only. No large payload reads, recursive listing,
    # internal RPC guesses or conversion of discounted dollars into bytes.
    from datetime import datetime, timezone
    from modal_existing_input_evidence import read_bounded
    from modal_next_preparation_admission import verify_prior_attempts
    from modal_vm_qualification import VOLUME
    from modal_compact_provider import compute_reserve,check_compact_reservation,GEN as PREPARATION,control
    from modal_authenticated_recovery import READONLY_VM,WRITABLE_VM,authenticate_writable_runtime
    from modal_prepare_once import absent
    from modal_checkpoint_transport import prefix
    from modal_writable_runtime_retry import FAILED_VM,FAILED_GEN,CONSUMED_GEN
    from time import monotonic
    proof=authenticate_writable_runtime(monotonic()+60)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    vol.hydrate()
    if not isinstance(vol.object_id,str) or not re.fullmatch(r'vo-[A-Za-z0-9]+',vol.object_id):
        raise ValueError('existing Volume identity unavailable')
    verify_prior_attempts(lambda key,cap:read_bounded(vol,key,cap),
                          lambda vm:modal.Sandbox.from_id(vm).poll())
    print('BOTH_PRIOR_TERMINATIONS_CURRENTLY_VERIFIED',flush=True)
    for vm in (READONLY_VM,FAILED_VM,WRITABLE_VM):
        handle=modal.Sandbox.from_id(vm)
        if handle.object_id!=vm or type(handle.poll()) is not int:
            raise ValueError('prior runtime qualification termination not verified')
    absent(vol,prefix(FAILED_GEN))
    absent(vol,prefix(CONSUMED_GEN))
    absent(vol,prefix(PREPARATION))
    absent(vol,control(PREPARATION))
    # This exact synthetic generation is expected to exist. Do not download
    # its payload again; authenticate only its small immutable manifest.
    manifest=read_bounded(vol,prefix(proof['generation'])+'manifest.json',16384)
    verify_retained_manifest(manifest,proof)
    print('THREE_RUNTIME_QUALIFICATIONS_TERMINATED; PRIOR_FAILED_AND_PREPARATION_SCOPES_ABSENT',flush=True)
    print('RETAINED_SYNTHETIC_MANIFEST_AUTHENTICATED; NOT_NEW_FULL_PAYLOAD_VERIFICATION',flush=True)
    print('PREPARATION_VOLUME_ID='+vol.object_id,flush=True)
    print('COMPACT_COMBINED_RESERVATION_CHECK_START',flush=True)
    reserve=compute_reserve(w.billing.rates())
    check_compact_reservation(w,summary.metered_cost,reserve)
    print('COMPACT_COMBINED_RESERVATION_CHECK_PASS USD='+str(reserve),flush=True)
    # Volume list reports token-visible resource metadata, not a guarantee
    # of complete workspace billing/storage quota. Only emit relevant
    # field names and finite values, never handles, tokens or arbitrary rows.
    raw=subprocess.check_output(['modal','volume','list','--env','main','--json'],timeout=30)
    if len(raw)>262144:
        raise ValueError('volume inventory JSON exceeds bound')
    rows=json.loads(raw,parse_float=Decimal)
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        raise ValueError('unexpected visible volume inventory')
    row=rows[0]
    for key,value in sorted(row.items()):
        if isinstance(key,str) and re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',key) and re.search(r'size|bytes|storage|usage',key,re.I):
            if type(value) in (int,Decimal) and Decimal(value).is_finite():
                print('VOLUME_NUMERIC_FIELD '+key+'='+str(value),flush=True)
            elif isinstance(value,str) and re.fullmatch(r'[0-9., ]+(?:B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)',value):
                print('VOLUME_DISPLAY_FIELD '+key+'='+value,flush=True)
            else:
                print('VOLUME_CAPACITY_FIELD_UNQUALIFIED '+key,flush=True)
    print('VOLUME_INVENTORY_FIELDS='+','.join(sorted(k for k in row if re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',k))),flush=True)
    containers=json.loads(subprocess.check_output(
        ['modal','container','list','--env','main','--json'],text=True,timeout=30))
    if containers!=[] or list(modal.Sandbox.list()):
        raise ValueError('active runtime inventory changed')
    print('OBSERVATION_UTC='+datetime.now(timezone.utc).isoformat(),flush=True)
    print('ACTIVE_CONTAINERS=0; ACTIVE_SANDBOXES=0',flush=True)
    print('NO_ALLOCATION; AGGREGATE_TRANSFER_AND_ACTUAL_ANDROID_PERSISTENCE_UNVERIFIED')


def failed_compact_diagnosis():
    """Read only the consumed attempt, exact VM and retained control metadata.

    The Volume donor is not the mounted immutable snapshot. Its HEAD is
    diagnostic evidence only, never a replacement source identity or pin.
    """
    import hashlib
    import importlib.metadata
    from time import monotonic
    import modal
    from modal.exception import NotFoundError
    from modal_existing_input_evidence import read_bounded, SNAPSHOT
    from modal_compact_provider import REVIEWED_VOLUME_ID, control
    from modal_compact_completion import CONSUMED_GEN as GEN
    from modal_compact_completion import attempt_receipt
    from modal_compact_topology import CompactCapacity
    # Original failed pin remains diagnostic evidence, never the retry pin.
    REPO='83eb32ef8758d5f89bdc7237b7513e40cadd1409'
    REPO_TREE='466b0476f47aa62e4f64e385214cc55e315aa028'
    from modal_prepare_once import verify_idle
    from modal_vm_qualification import VOLUME
    from modal_checkpoint_transport import prefix
    from modal_compact_acceptance import RunEvidence
    from modal_authenticated_recovery import github_read, ROOT, META_CAP

    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK drift')
    source='e94e6fbae1ea523571ede427d2355dd4ab328a44'
    run_id=47437569346
    job_id=145406612270
    sid='sb-01M91JG2G3JEJ19EA63KX1JDVD'
    deadline=monotonic()+100
    run=json.loads(github_read(ROOT+'runs/'+str(run_id),META_CAP,deadline))
    if (run.get('head_sha'),run.get('run_attempt'),run.get('conclusion'),run.get('event'),
        run.get('repository',{}).get('full_name'))!=(source,1,'failure','push','SeanEmcee/SeanEmcee-Andarium-Red'):
        raise ValueError('failed preparation run identity differs')
    jobs=json.loads(github_read(ROOT+'runs/'+str(run_id)+'/jobs?filter=all&per_page=100',META_CAP,deadline))
    if jobs.get('total_count')!=2 or len(jobs.get('jobs',[]))!=2:
        raise ValueError('failed preparation job inventory differs')
    rows=[j for j in jobs['jobs'] if j.get('id')==job_id and j.get('head_sha')==source
          and j.get('run_attempt')==1 and j.get('conclusion')=='failure' and j.get('name')=='prepare']
    if len(rows)!=1:
        raise ValueError('failed preparation job differs')
    logs=github_read(ROOT+'jobs/'+str(job_id)+'/logs',8*1024**2,deadline).decode()
    for marker in ('COMPACT_PREPARATION_WRITER_ID='+sid,
                   'ValueError: Git root or independent revision/tree mismatch: /andarium-lower/.repo/repo',
                   'FINAL_BILLING_AND_IDLE_OBSERVATION_PASS; NOT_SETTLED_INVOICE'):
        if not any(line.partition(' ')[2]==marker for line in logs.splitlines()):
            raise ValueError('missing authenticated failed-attempt evidence')
    workspace=modal.Workspace.from_context();workspace.hydrate()
    if workspace.name!='seanemcee':
        raise ValueError('workspace differs')
    verify_idle()
    if list(modal.Sandbox.list()):
        raise ValueError('active Sandbox inventory')
    handle=modal.Sandbox.from_id(sid)
    status=handle.poll()
    if handle.object_id!=sid or type(status) is not int:
        raise ValueError('failed preparation termination unverified')
    print('FAILED_PREPARATION_TERMINATED='+sid+' STATUS='+str(status),flush=True)
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if vol.object_id!=REVIEWED_VOLUME_ID:
        raise ValueError('Volume differs')
    receipt=read_bounded(vol,control(GEN)+'attempt.json',4096)
    parsed=json.loads(receipt)
    plan=CompactCapacity(234881024,156873680487,536870912,10737419,16777216)
    if receipt!=attempt_receipt(source,GEN,8*1024**3,plan,parsed['timeout'],Decimal(parsed['compute_ceiling_usd'])):
        raise ValueError('consumed attempt receipt differs')
    print('CONSUMED_PREPARATION_ATTEMPT_SHA256='+hashlib.sha256(receipt).hexdigest(),flush=True)

    def optional(path,cap):
        try:return read_bounded(vol,path,cap)
        except (NotFoundError,FileNotFoundError):return None

    for label,key,cap in (('RESULT',control(GEN)+'result.json',8192),
                          ('MANIFEST',prefix(GEN)+'manifest.json',65536)):
        if optional(key,cap) is not None:
            raise ValueError('unexpected failed-generation '+label)
        print('FAILED_PREPARATION_'+label+'_ABSENT',flush=True)
    base='aosp17/.repo/repo/.git/'
    head=optional(base+'HEAD',256)
    revision=None
    if head is not None:
        value=head.decode('ascii').strip()
        if re.fullmatch(r'[0-9a-f]{40}',value):
            revision=value
        elif re.fullmatch(r'ref: refs/heads/[A-Za-z0-9_/-]+',value) and '..' not in value:
            ref=value.removeprefix('ref: ')
            raw=optional(base+ref,256)
            if raw is not None:
                revision=raw.decode('ascii').strip()
            else:
                packed=optional(base+'packed-refs',65536)
                if packed is not None:
                    candidates=[m[1] for line in packed.decode('ascii').splitlines()
                                if (m:=re.fullmatch(r'([0-9a-f]{40}) '+re.escape(ref),line))]
                    if len(candidates)==1:revision=candidates[0]
        if revision is not None and not re.fullmatch(r'[0-9a-f]{40}',revision):
            raise ValueError('invalid retained donor HEAD')
    print('INDEPENDENT_REPO_COMMIT='+REPO+' TREE='+REPO_TREE,flush=True)
    print('RETAINED_VOLUME_REPO_HEAD='+str(revision or 'UNRESOLVED'),flush=True)
    print('RETAINED_VOLUME_REPO_HEAD_MATCH='+str(revision==REPO).upper(),flush=True)
    print('SNAPSHOT_MOUNT_ROOT_HEAD_TREE_NOT_INDEPENDENTLY_READ; NO_PIN_CHANGE',flush=True)
    verify_idle()
    if list(modal.Sandbox.list()):
        raise ValueError('workspace no longer idle')
    summary=workspace.billing.summary(cycle='2026-12')
    m,b=summary.metered_cost,summary.billed_cost
    if any(type(v) is not Decimal or not v.is_finite() for v in (m,b)) or m<0 or b!=0:
        raise ValueError('billing safeguard rejected')
    print('CURRENT_GROSS_USD='+str(m)+' BILLED_USD='+str(b)+'; NOT_SETTLED_INVOICE',flush=True)
    print('CONSERVATIVE_GROSS_PLUS_PRIOR_AND_RETRY_RESERVE_USD='+str(max(m,Decimal('1.61507752'))+16),flush=True)
    print('FAILED_COMPACT_READ_ONLY_DIAGNOSIS_COMPLETE; NO_ALLOCATION_OR_PROVIDER_WRITES',flush=True)



def free_credit_projection(meter,rates):
    """Prospective only: retain all USD25 prior reserves and USD2 new reserve.
    No claim of credit eligibility, capacity, settled invoice or launch authority.
    """
    if type(meter) is not Decimal or not meter.is_finite() or meter<0:
        raise ValueError('invalid authenticated gross meter')
    from modal_compact_launcher import PRECHECK_SECONDS,MIN_PRODUCER_SECONDS,CREATE_MARGIN,PHASES
    from modal_compact_provider import PRIOR_COMPACT_EXPOSURE
    from modal_compact_completion import SIXTH_GROSS_FLOOR
    if PRIOR_COMPACT_EXPOSURE!=Decimal('25'):
        raise ValueError('historical reserve differs')
    cpu,ram=rates_per_second(rates)
    per_second=8*cpu+64*ram
    minimum=PRECHECK_SECONDS+MIN_PRODUCER_SECONDS+PHASES.publish_seconds
    maximum=1200
    controller_min=minimum+PHASES.independent_seconds+CREATE_MARGIN
    prior=Decimal('25');attempt=Decimal('2');limit=Decimal('30')
    gross_at_max=meter+per_second*maximum
    exposure=max(SIXTH_GROSS_FLOOR,gross_at_max)+prior+attempt
    return {'meter':meter,'rate_per_second':per_second,'minimum_provider_seconds':minimum,
            'minimum_controller_seconds':controller_min,'maximum_provider_seconds':maximum,
            'initial_exposure':max(meter,SIXTH_GROSS_FLOOR)+prior+attempt,
            'maximum_exposure':exposure,'maximum_compute':per_second*maximum,
            'meter_ceiling_for_full_timeout':limit-prior-attempt-per_second*maximum,
            'feasible':minimum<=maximum and 2*per_second*maximum<=attempt and exposure<=limit}


def test_free_credit_projection():
    rates={'cpu_hour_cost_sandbox':Decimal('0.141912'),'mem_gib_hour_cost_sandbox':Decimal('0.024012')}
    p=free_credit_projection(Decimal('2.81932453'),rates)
    assert p['minimum_provider_seconds']==1020 and p['minimum_controller_seconds']==1230
    assert p['maximum_compute']==Decimal('0.89068800')
    assert p['initial_exposure']==Decimal('29.83932453')
    assert p['maximum_exposure']==Decimal('30.71001253') and not p['feasible']
    edge=p['meter_ceiling_for_full_timeout']
    assert edge==Decimal('2.10931200')
    assert free_credit_projection(edge,rates)['feasible']
    assert not free_credit_projection(edge+Decimal('0.00000001'),rates)['feasible']
    assert not free_credit_projection(edge,rates|{'cpu_hour_cost_sandbox':Decimal('0.5')})['feasible']
    for bad in (Decimal('-1'),Decimal('NaN'),Decimal('Infinity')):
        try: free_credit_projection(bad,rates)
        except ValueError: pass
        else: raise AssertionError('invalid meter accepted')
    print('FREE_CREDIT_PROSPECTIVE_BOUNDARY_REGRESSION_PASS; NO_PROVIDER_ACCESS',flush=True)


def failed_retry_diagnosis(*,third=False,fourth=False,fifth=False):
    """Authenticate consumed attempts. Read-only, no Sandbox allocation."""
    import hashlib
    import importlib.metadata
    from datetime import timedelta
    from time import monotonic
    import modal
    from modal.exception import NotFoundError
    from modal_authenticated_recovery import github_read, ROOT, REPO, BRANCH, META_CAP, LOG_CAP
    from modal_compact_acceptance import timestamp
    from modal_compact_provider import REVIEWED_VOLUME_ID, verify_failed_attempt, verify_failed_attempts, verify_all_failed_attempts, verify_four_failed_attempts, compute_reserve
    from modal_compact_completion import RETRY_GEN, THIRD_GEN, FOURTH_GEN, FIFTH_GEN, attempt_receipt, control
    from modal_compact_topology import CompactCapacity
    from modal_existing_input_evidence import read_bounded
    from modal_checkpoint_transport import prefix
    from modal_prepare_once import verify_idle
    from modal_vm_qualification import VOLUME
    source='c2db9b895742f740f0a4b8e6e550a5e4f269b5d5'
    rid=47444217669
    jid=145429508755
    sid='sb-01M91N47TMDDPF12HEHXAZ0N9W'
    route_id=145429419466
    generation=RETRY_GEN
    if third:
        source='c1664a16376a14c59c067bc361ba7a4f66ae0f99'
        rid=47447187780
        jid=145439605634
        sid='sb-01M91PBZMH9WXFVP8XZ2VY89HW'
        route_id=145439553443
        generation=THIRD_GEN
    if fourth:
        if third:raise ValueError('ambiguous consumed attempt selection')
        source='98c70016ea68561105f7c0ef0d4ca0b67e896c4d'
        rid=47450645976
        jid=145451288312
        sid='sb-01M91QYV3834PRGAEQ162X11A7'
        route_id=145451228353
        generation=FOURTH_GEN
    if fifth:
        if third or fourth:raise ValueError('ambiguous consumed attempt selection')
        source='9112cfa2bca4cb6f45c5919ce449dcad9e7ca393'
        rid=47456587501
        jid=145471523157
        sid='sb-01M91TR5A4K9H392VGQQQEWKWG'
        route_id=145471475492
        generation=FIFTH_GEN
    deadline=monotonic()+100
    def get(path,cap):
        raw=github_read(ROOT+path,cap,deadline)
        if not isinstance(raw,bytes) or not 0<len(raw)<=cap:
            raise ValueError('retry evidence outside bound')
        return raw
    def meta():
        row=json.loads(get('runs/'+str(rid),META_CAP))
        expected={'id':rid,'head_sha':source,'path':'.github/workflows/andarium-compact-preparation-once.yml',
                  'head_branch':BRANCH,'event':'push','run_attempt':1,'status':'completed','conclusion':'failure'}
        if any(row.get(k)!=v for k,v in expected.items()) or any(row.get(k,{}).get('full_name')!=REPO for k in ('repository','head_repository')):
            raise ValueError('failed retry run identity differs')
    meta()
    data=json.loads(get('runs/'+str(rid)+'/jobs?filter=all&per_page=100',META_CAP))
    rows=data.get('jobs')
    if data.get('total_count')!=2 or not isinstance(rows,list) or len(rows)!=2:
        raise ValueError('failed retry job inventory differs')
    for name,expected_id,conclusion in (('route',route_id,'success'),('prepare',jid,'failure')):
        matched=[j for j in rows if j.get('name')==name]
        if len(matched)!=1 or any(matched[0].get(k)!=v for k,v in {'id':expected_id,'head_sha':source,'run_id':rid,'run_attempt':1,'status':'completed','conclusion':conclusion}.items()):
            raise ValueError('failed retry job identity differs')
    prep=next(j for j in rows if j['id']==jid)
    steps=[s for s in prep['steps'] if s['name']=='Single compact preparation and bounded independent persistence']
    if len(steps)!=1 or steps[0].get('status')!='completed' or steps[0].get('conclusion')!='failure':
        raise ValueError('failed retry execution step differs')
    start=timestamp(steps[0]['started_at']);end=timestamp(steps[0]['completed_at'])+timedelta(seconds=1)
    if not 0<(end-start).total_seconds()<=1832:
        raise ValueError('failed retry step outside bound')
    expected=(
        'COMPACT_PREPARATION_WRITER_ID='+sid,
        'QUALIFIED_REPO_CONTROL_IDENTITY_PASS revision=d7c431b9968d928373fe9b463a51d304d3b2c48a tree=ef07fad6abcb54fef7e459f24031d8ce7bc64081',
        '/andarium-tools/modal_offline_host.sh: line 31: /dev/fd/63: No such file or directory',
        'FINAL_AUTHENTICATED_METER_OBSERVED_USD=2.03932453 BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD=0.03000000',
    )
    if third:
        expected=(
            'COMPACT_PREPARATION_WRITER_ID='+sid,
            'ACTUAL_OFFLINE_SEALED_HOST_INSTALL_PASS bytes=167168688',
            'ACTUAL_OFFLINE_PINNED_KERNEL_DELIVERY_PASS files=7 bytes=32445860',
            'kernel artifact verifier: artifact directory basename differs from its manifest',
            'FINAL_AUTHENTICATED_METER_OBSERVED_USD=2.12932453 BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD=0.07000000',
        )
    if fourth:
        expected=(
            'COMPACT_PREPARATION_WRITER_ID='+sid,
            'ACTUAL_OFFLINE_SEALED_HOST_INSTALL_PASS bytes=167168688',
            'ACTUAL_OFFLINE_PINNED_KERNEL_DELIVERY_PASS files=7 bytes=32445860',
            'PINNED_GIT_BLOBS path=external/cpuinfo total=564 missing=0',
            'ValueError: offline command report exceeded bound',
            'FINAL_AUTHENTICATED_METER_OBSERVED_USD=2.54932453 BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD=0.38000000',
        )
    if fifth:
        expected=(
            'COMPACT_PREPARATION_WRITER_ID='+sid,
            'git version 2.39.5',
            'ACTUAL_OFFLINE_SEALED_HOST_INSTALL_PASS bytes=167168688',
            'ACTUAL_OFFLINE_PINNED_KERNEL_DELIVERY_PASS files=7 bytes=32445860',
            'PINNED_GIT_INVENTORY_BEGIN path=prebuilts/build-tools',
            'warning: lazy fetching disabled; some objects may not be available',
            'fatal: could not fetch 0018ad1e20f62a4bb426908c9397ee1253954cd5 from promisor remote',
            'FINAL_AUTHENTICATED_METER_OBSERVED_USD=2.83932453 BILLED_USD=0 ATTEMPT_OBSERVED_DELTA_USD=0.33000000',
        )
    logs=get('jobs/'+str(jid)+'/logs',LOG_CAP).decode().splitlines()
    if fifth:
        inventory=[line.partition(' ')[2] for line in logs if line.partition(' ')[2].startswith('PINNED_GIT_BLOBS path=')]
        if len(inventory)!=1021 or inventory[-1]!='PINNED_GIT_BLOBS path=prebuilts/bazel/common total=31 missing=0':
            raise ValueError('fifth inventory evidence differs')
    if fourth:
        inventory=[line.partition(' ')[2] for line in logs if line.partition(' ')[2].startswith('PINNED_GIT_BLOBS path=')]
        if len(inventory)!=410 or inventory[-1]!=expected[3]:
            raise ValueError('fourth inventory evidence differs')
    times=[]
    for marker in expected:
        found=[timestamp(line.partition(' ')[0]) for line in logs if line.partition(' ')[2]==marker]
        count=2 if (third or fourth or fifth) and marker==expected[-1] else 1
        if len(found)!=count or any(not start<=t<end for t in found) or found!=sorted(set(found)):
            raise ValueError('failed retry marker missing or outside step')
        times.extend(found)
    if times!=sorted(times) or len(set(times))!=len(times):
        raise ValueError('failed retry chronology differs')
    final=[timestamp(line.partition(' ')[0]) for line in logs if line.partition(' ')[2]=='FINAL_BILLING_AND_IDLE_OBSERVATION_PASS; NOT_SETTLED_INVOICE']
    if len(final)!=2 or not times[-1]<final[-1]<end or any(not start<=t<end for t in final) or ((third or fourth or fifth) and not times[-2]<final[0]<times[-1]):
        raise ValueError('failed retry final reconciliation evidence differs')
    meta()
    if importlib.metadata.version('modal')!='1.6.4':
        raise ValueError('SDK drift')
    workspace=modal.Workspace.from_context();workspace.hydrate()
    if workspace.name!='seanemcee':
        raise ValueError('workspace differs')
    if [x.name for x in modal.Environment.objects.list()]!=['main'] or [x.name for x in modal.Volume.objects.list()]!=[VOLUME]:
        raise ValueError('exclusive workspace scope differs')
    verify_idle()
    if list(modal.Sandbox.list()):
        raise ValueError('active Sandbox inventory')
    vol=modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False);vol.hydrate()
    if vol.object_id!=REVIEWED_VOLUME_ID:
        raise ValueError('Volume differs')
    if fifth:
        verify_four_failed_attempts(modal,vol,lambda key,cap:read_bounded(vol,key,cap))
        print('FIRST_FOUR_FAILED_COMPACT_RECEIPTS_AND_TERMINATIONS_REVERIFIED',flush=True)
    elif fourth:
        verify_all_failed_attempts(modal,vol,lambda key,cap:read_bounded(vol,key,cap))
        print('FIRST_THREE_FAILED_COMPACT_RECEIPTS_AND_TERMINATIONS_REVERIFIED',flush=True)
    elif third:
        verify_failed_attempts(modal,vol,lambda key,cap:read_bounded(vol,key,cap))
        print('FIRST_TWO_FAILED_COMPACT_RECEIPTS_AND_TERMINATIONS_REVERIFIED',flush=True)
    else:
        verify_failed_attempt(modal,vol,lambda key,cap:read_bounded(vol,key,cap))
        print('ORIGINAL_FAILED_COMPACT_RECEIPT_AND_TERMINATION_REVERIFIED',flush=True)
    handle=modal.Sandbox.from_id(sid);status=handle.poll()
    if handle.object_id!=sid or type(status) is not int or status!=137:
        raise ValueError('failed retry termination differs')
    raw=read_bounded(vol,control(generation)+'attempt.json',4096)
    obj=json.loads(raw)
    plan=CompactCapacity(234881024,156873680487,536870912,10737419,16777216)
    if raw!=attempt_receipt(source,generation,8*1024**3,plan,obj['timeout'],Decimal(obj['compute_ceiling_usd'])):
        raise ValueError('failed retry receipt differs')
    label='FIFTH' if fifth else 'FOURTH' if fourth else 'THIRD' if third else 'RETRY'
    for name,key,cap in (('RESULT',control(generation)+'result.json',8192),('MANIFEST',prefix(generation)+'manifest.json',65536)):
        try:read_bounded(vol,key,cap)
        except (NotFoundError,FileNotFoundError):pass
        else:raise ValueError('unexpected failed retry '+name)
        print('FAILED_'+label+'_'+name+'_ABSENT',flush=True)
    verify_idle()
    if list(modal.Sandbox.list()):
        raise ValueError('workspace no longer idle')
    summary=workspace.billing.summary(cycle='2026-12')
    m,b=summary.metered_cost,summary.billed_cost
    if any(type(v) is not Decimal or not v.is_finite() for v in (m,b)) or m<0 or b!=0:
        raise ValueError('billing safeguard rejected')
    reserve=compute_reserve(workspace.billing.rates())
    # A failed fifth attempt must be authenticated even when the old USD30
    # cap blocks another launch. Report the next proposed exposure, not a
    # new billing permission. The production cap and owner records stay
    # unchanged; no provider mutation or new authorization is performed.
    exposure=max(m,Decimal('2.83932453' if fifth else '2.54932453' if fourth else '2.12932453' if third else '2.03932453'))+Decimal('28' if fifth else '25' if fourth else '22' if third else '19')
    if not fifth and exposure>30:
        raise ValueError('combined next-attempt exposure exceeds monthly cap')
    if fifth:
        print('EXISTING_PRODUCTION_MONTHLY_CAP_USD=30; NO_CAP_CHANGE',flush=True)
        print('SIXTH_PROPOSED_EXPOSURE_EXCEEDS_EXISTING_CAP='+str(exposure>30).upper(),flush=True)
        print('REVISED_OWNER_CEILING_USD=42.50; PROVIDER_CREDIT_ALLOWANCE_AND_LIMIT_NOT_VERIFIED',flush=True)
    print('FAILED_'+label+'_TERMINATED='+sid+' STATUS='+str(status),flush=True)
    print('CONSUMED_'+label+'_ATTEMPT_SHA256='+hashlib.sha256(raw).hexdigest(),flush=True)
    print('CURRENT_GROSS_USD='+str(m)+' BILLED_USD='+str(b)+'; NOT_SETTLED_INVOICE',flush=True)
    print(('SIXTH_PROPOSED_CONSERVATIVE_EXPOSURE_USD=' if fifth else 'FIFTH_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=' if fourth else 'FOURTH_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=' if third else 'THIRD_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=')+str(exposure)+' COMPUTE_RESERVE_USD='+str(reserve),flush=True)
    print(('ALL_FIVE_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED' if fifth else 'ALL_FOUR_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED' if fourth else 'ALL_THREE_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED' if third else 'BOTH_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED')+'; NO_ALLOCATION_OR_PROVIDER_WRITES',flush=True)
    return m,workspace.billing.rates()


def summarize_attribution(rows,start,end):
    """Only complete hourly buckets; no allocation or reservation release."""
    from datetime import datetime,timedelta,timezone
    if not isinstance(rows,list) or len(rows)>4096:
        raise ValueError('billing report inventory outside reviewed bound')
    seen=set(); totals={}; grand=Decimal(0)
    for row in rows:
        oid=row.object_id; stamp=row.interval_start; cost=row.cost
        if not isinstance(oid,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}',oid):
            raise ValueError('unreviewed report object identity')
        if not isinstance(stamp,datetime):
            raise ValueError('invalid report interval')
        if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
        if stamp.utcoffset()!=timedelta(0) or not start<=stamp<end or stamp.minute or stamp.second or stamp.microsecond:
            raise ValueError('invalid report interval')
        if type(cost) is not Decimal or not cost.is_finite() or cost<0:
            raise ValueError('invalid report cost')
        key=(oid,stamp)
        if key in seen:raise ValueError('duplicate report object-hour')
        seen.add(key)
        totals[oid]=totals.get(oid,Decimal(0))+cost
        grand+=cost
    return grand,totals


def test_attribution():
    from datetime import datetime,timedelta,timezone
    from types import SimpleNamespace
    start=datetime(2026,12,1,tzinfo=timezone.utc);end=start+timedelta(hours=2)
    row=SimpleNamespace(object_id='ap-fixture',interval_start=start,cost=Decimal('0.25'))
    other=SimpleNamespace(object_id='vo-fixture',interval_start=start,cost=Decimal('0.10'))
    total,objects=summarize_attribution([row,other],start,end)
    assert total==Decimal('0.35') and objects=={'ap-fixture':Decimal('0.25'),'vo-fixture':Decimal('0.10')}
    for bad in ([row,row],[SimpleNamespace(object_id='ap-fixture',interval_start=end,cost=Decimal(1))],
                [SimpleNamespace(object_id='ap-fixture',interval_start=start,cost=Decimal('NaN'))],
                [SimpleNamespace(object_id='ap-fixture',interval_start=start,cost=Decimal('-1'))]):
        try:summarize_attribution(bad,start,end)
        except ValueError:pass
        else:raise AssertionError('invalid attribution accepted')
    print('FREE_CREDIT_ATTRIBUTION_BOUNDARY_REGRESSION_PASS; NO_PROVIDER_ACCESS',flush=True)


def resource_credit_projection(summary,report_total,rates):
    """Separate credit-funded compute from independently offset ancillary use.
    Diagnostic only: original gross guard, historical receipts and reservations
    remain binding. Never subtract compute credits from metered compute.
    """
    from modal_compact_completion import SIXTH_GROSS_FLOOR
    p=free_credit_projection(summary.metered_cost,rates)
    resources=summary.metered_cost_breakdown;adjustments=summary.adjustments
    rkeys={'Deployed Apps','LLM Tokens','Network Egress','Volumes'}
    akeys={'Credits','Free Storage','Network Egress Allowance','Plan Cost','Reservation Adjustment'}
    if type(resources) is not dict or set(resources)!=rkeys or type(adjustments) is not dict or set(adjustments)!=akeys:
        raise ValueError('unreviewed billing categories')
    for value in (*resources.values(),*adjustments.values(),summary.billed_cost,report_total):
        if type(value) is not Decimal or not value.is_finite():
            raise ValueError('nonfinite billing amount')
    if any(v<0 for v in resources.values()) or summary.billed_cost!=0 or report_total<0:
        raise ValueError('invalid or paid resource usage')
    residual=summary.metered_cost-sum(resources.values(),Decimal(0))
    # Gross may round to cents; never remove the unexplained difference.
    if abs(residual)>Decimal('0.01'):
        raise ValueError('resource breakdown does not reconcile')
    if (resources['LLM Tokens']!=0 or resources['Network Egress']!=0 or
        adjustments['Free Storage']!=-resources['Volumes'] or
        adjustments['Network Egress Allowance']!=0 or adjustments['Plan Cost']!=0 or
        adjustments['Reservation Adjustment']!=0 or adjustments['Credits']>0):
        raise ValueError('ancillary allowance or adjustment not fully supported')
    compute=max(resources['Deployed Apps'],report_total,-adjustments['Credits'],
                summary.metered_cost-resources['Volumes'])
    # Keep the entire observed gross-floor difference as unattributed exposure.
    # This is not proof of historical compute settlement or a release of reserves.
    unknown=max(Decimal(0),SIXTH_GROSS_FLOOR-summary.metered_cost)
    prospective=compute+unknown+Decimal('25')+Decimal('2')+p['maximum_compute']
    return {'compute_meter_upper':compute,'storage_gross':resources['Volumes'],
            'storage_offset':-adjustments['Free Storage'],'historical_unattributed_margin':unknown,
            'prospective_compute_exposure':prospective,
            'prospective_compute_arithmetic_pass':prospective<=Decimal('30'),
            'original_gross_exposure':p['maximum_exposure'],
            'original_gross_guard_pass':p['feasible'],
            'launch_authorized':False}


def test_resource_credit_projection():
    from types import SimpleNamespace
    rates={'cpu_hour_cost_sandbox':Decimal('0.141912'),'mem_gib_hour_cost_sandbox':Decimal('0.024012')}
    resources={'Deployed Apps':Decimal('1.16928529'),'LLM Tokens':Decimal(0),
               'Network Egress':Decimal(0),'Volumes':Decimal('1.64932453')}
    adjustments={'Credits':Decimal('-1.17'),'Free Storage':Decimal('-1.64932453'),
                 'Network Egress Allowance':Decimal(0),'Plan Cost':Decimal(0),'Reservation Adjustment':Decimal(0)}
    doc={'metered_cost':Decimal('2.81932453'),'billed_cost':Decimal(0),
         'metered_cost_breakdown':resources,'adjustments':adjustments}
    report=Decimal('1.16928530')
    p=resource_credit_projection(SimpleNamespace(**doc),report,rates)
    assert p['compute_meter_upper']==Decimal('1.17')
    assert p['historical_unattributed_margin']==Decimal('0.02')
    assert p['prospective_compute_exposure']==Decimal('29.08068800')
    assert p['prospective_compute_arithmetic_pass'] and not p['original_gross_guard_pass'] and not p['launch_authorized']
    for invalid in ({'billed_cost':Decimal('0.01')},
                    {'adjustments':adjustments|{'Free Storage':Decimal('-1')}},
                    {'adjustments':adjustments|{'Plan Cost':Decimal('1')}},
                    {'metered_cost_breakdown':resources|{'Unknown':Decimal(0)}},
                    {'metered_cost_breakdown':resources|{'Network Egress':Decimal('0.01')}},
                    {'metered_cost':Decimal('3')}):
        try:resource_credit_projection(SimpleNamespace(**(doc|invalid)),report,rates)
        except ValueError:pass
        else:raise AssertionError('ambiguous resource evidence accepted')
    print('FREE_CREDIT_RESOURCE_SEPARATION_REGRESSION_PASS; ORIGINAL_GROSS_GUARD_PRESERVED',flush=True)


def charge_attribution_diagnosis():
    import modal
    from datetime import datetime,timezone
    from modal_prepare_once import verify_idle
    meter,rates=failed_retry_diagnosis(fifth=True)
    w=modal.Workspace.from_context();w.hydrate()
    if w.name!='seanemcee':raise ValueError('workspace identity differs')
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('active Sandbox inventory')
    start=datetime(2026,12,1,tzinfo=timezone.utc)
    end=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
    if not start<end<datetime(2027,1,1,tzinfo=timezone.utc):raise ValueError('billing cycle differs')
    before=w.billing.summary(cycle='2026-12')
    rows=w.billing.report(start=start,end=end,resolution='h')
    total,objects=summarize_attribution(rows,start,end)
    after=w.billing.summary(cycle='2026-12')
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('workspace no longer idle')
    for summary in (before,after):
        if any(type(x) is not Decimal or not x.is_finite() for x in (summary.metered_cost,summary.billed_cost)) or summary.metered_cost<0 or summary.billed_cost!=0:
            raise ValueError('billing safeguard rejected')
    print('ATTRIBUTION_COMPLETE_HOURS_START='+start.isoformat()+' END='+end.isoformat(),flush=True)
    print('ATTRIBUTION_ROW_COUNT='+str(len(rows)),flush=True)
    for oid,cost in sorted(objects.items()):
        print('ATTRIBUTION_OBJECT '+oid+' USD='+str(cost),flush=True)
    print('ATTRIBUTION_REPORT_TOTAL_USD='+str(total),flush=True)
    print('ATTRIBUTION_SUMMARY_BEFORE_USD='+str(before.metered_cost)+' AFTER_USD='+str(after.metered_cost),flush=True)
    numeric_fields('ATTRIBUTION_RESOURCE_USD',after.metered_cost_breakdown)
    numeric_fields('ATTRIBUTION_ADJUSTMENT_USD',after.adjustments)
    print('ATTRIBUTION_UNRECONCILED_GROSS_USD='+str(after.metered_cost-total),flush=True)
    print('ATTRIBUTION_OBSERVED_UTC='+datetime.now(timezone.utc).isoformat(),flush=True)
    projection=resource_credit_projection(after,total,rates)
    for key,value in projection.items():
        print('RESOURCE_CREDIT_'+key.upper()+'='+str(value),flush=True)
    print('OBJECT_HOUR_REPORT_NOT_PER_SANDBOX_FINAL_SETTLEMENT; NO_RESERVATION_RELEASE_OR_LAUNCH_AUTHORITY',flush=True)


def production_credit_readonly():
    """Read-only actual new budget arithmetic. No fabricated dashboard seal."""
    import modal
    from datetime import datetime,timezone
    from modal_prepare_once import verify_idle
    from modal_compact_credit_budget import observation,compute_reserve as new_reserve,enforce
    from modal_vm_qualification import VOLUME
    failed_retry_diagnosis(fifth=True)
    w=modal.Workspace.from_context();w.hydrate()
    if w.name!='seanemcee':raise ValueError('workspace differs')
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('active Sandbox inventory')
    if [x.name for x in modal.Environment.objects.list()]!=['main'] or [x.name for x in modal.Volume.objects.list(environment_name='main')]!=[VOLUME]:
        raise ValueError('workspace scope differs')
    summary=w.billing.summary(cycle='2026-12')
    obs=observation(summary);rates=w.billing.rates()
    from collections.abc import Mapping
    from modal_compact_credit_budget import RATE_KEYS
    from modal._workspace import _WorkspaceBillingRates
    if not isinstance(rates,_WorkspaceBillingRates) or not isinstance(rates,Mapping):
        raise ValueError('unreviewed actual SDK rate response type')
    print('PRODUCTION_CREDIT_SDK_RATE_TYPE='+type(rates).__module__+'.'+type(rates).__qualname__,flush=True)
    for key in sorted(RATE_KEYS):
        value=rates.get(key)
        print('PRODUCTION_CREDIT_RATE_FIELD '+key+' type='+type(value).__name__+
              (' value='+str(value) if type(value) is Decimal and value.is_finite() else ''),flush=True)
    reserve=new_reserve(rates)
    exposure=enforce(obs,obs,reserve,prospective=True)
    print('PRODUCTION_CREDIT_COMPUTE_METER_UPPER='+obs['compute_upper'],flush=True)
    print('PRODUCTION_CREDIT_GROSS_USD='+obs['gross']+' BILLED_USD='+obs['billed'],flush=True)
    print('PRODUCTION_CREDIT_RESERVE_USD='+str(reserve),flush=True)
    print('PRODUCTION_CREDIT_MAXIMUM_EXPOSURE_USD='+str(exposure),flush=True)
    numeric_fields('PRODUCTION_CREDIT_RESOURCE_USD',summary.metered_cost_breakdown)
    numeric_fields('PRODUCTION_CREDIT_ADJUSTMENT_USD',summary.adjustments)
    raw=subprocess.check_output(['modal','billing','summary','--for','2026-12','--json'],timeout=30)
    if not 0<len(raw)<=262144:raise ValueError('billing response outside bound')
    data=json.loads(raw,parse_float=Decimal)
    fields=[]
    def walk(v,path=()):
        if len(path)>8:raise ValueError('billing response nested too deeply')
        if isinstance(v,dict):
            for key,item in v.items():
                if isinstance(key,str) and re.fullmatch(r'[A-Za-z0-9_. /()-]{1,100}',key):
                    walk(item,path+(key,))
        elif type(v) in (int,Decimal) and Decimal(v).is_finite():
            key='/'.join(path)
            if re.search(r'allowance|credit|storage|egress|spend|limit|usage|bytes',key,re.I):
                fields.append((key,v))
    walk(data)
    for key,value in sorted(fields):print('PRODUCTION_CREDIT_BILLING_NUMERIC_FIELD '+key+'='+str(value),flush=True)
    verify_idle()
    if list(modal.Sandbox.list()):raise ValueError('workspace no longer idle')
    print('PRODUCTION_CREDIT_OBSERVED_UTC='+datetime.now(timezone.utc).isoformat(),flush=True)
    print('PRODUCTION_CREDIT_ARITHMETIC_PASS; NO_ALLOCATION_OR_PROVIDER_WRITES',flush=True)
    print('FRESH_OWNER_DASHBOARD_CAPACITY_AND_EXCLUSIVE_AUTHORIZATION_REQUIRED; NO_LAUNCH_AUTHORITY',flush=True)

def free_credit_diagnosis():
    from datetime import datetime,timezone
    meter,rates=failed_retry_diagnosis(fifth=True)
    p=free_credit_projection(meter,rates)
    for key,value in p.items():
        print('FREE_CREDIT_'+key.upper()+'='+str(value),flush=True)
    print('FREE_CREDIT_OBSERVATION_UTC='+datetime.now(timezone.utc).isoformat(),flush=True)
    print('CREDIT_ALLOWANCE_STORAGE_EGRESS_AND_INVOICE_SETTLEMENT_NOT_AUTHENTICATED; NO_LAUNCH_AUTHORITY',flush=True)



if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--failed-compact-diagnosis']:
        failed_compact_diagnosis()
    elif sys.argv[1:]==['--failed-retry-diagnosis']:
        failed_retry_diagnosis()
    elif sys.argv[1:]==['--failed-third-diagnosis']:
        failed_retry_diagnosis(third=True)
    elif sys.argv[1:]==['--failed-fourth-diagnosis']:
        failed_retry_diagnosis(fourth=True)
    elif sys.argv[1:]==['--failed-fifth-diagnosis']:
        failed_retry_diagnosis(fifth=True)
    elif sys.argv[1:]==['--free-credit-sixth-diagnosis']:
        free_credit_diagnosis()
    elif sys.argv[1:]==['--test-free-credit-projection']:
        test_free_credit_projection()
    elif sys.argv[1:]==['--test-charge-attribution']:
        test_attribution()
    elif sys.argv[1:]==['--test-resource-credit-projection']:
        test_resource_credit_projection()
    elif sys.argv[1:]==['--charge-attribution-diagnosis']:
        charge_attribution_diagnosis()
    elif sys.argv[1:]==['--production-credit-readonly']:
        production_credit_readonly()
    elif not sys.argv[1:]:
        inspect_only()
    else:
        raise SystemExit('explicit read-only mode required')
