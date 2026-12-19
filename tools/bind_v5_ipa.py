"""Prepare two files outside the checkout only after a successful Android readback.

The inactive template has no GitHub trigger. The generated job separately
checks the producer and its log via GitHub before accessing the Volume.
"""
from pathlib import Path
import argparse
import re
import subprocess

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent


def require(ok, why):
    if not ok:
        raise ValueError(why)


def receipt(log):
    require(0 < log.stat().st_size <= 4194304, 'producer log size')
    lines = []
    for raw in log.read_text(encoding='utf-8-sig').splitlines():
        m = re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z (.+)', raw)
        if m:
            lines.append(m[1])
    require(not any(x.startswith(('STOP_', 'CREDIT_MONITOR_STOP', 'GUEST_EXIT', '##[error]'))
                    for x in lines), 'producer reported failure')
    cursor = -1

    def one(pattern):
        nonlocal cursor
        matches = [(i,m) for i,line in enumerate(lines) if (m:=re.fullmatch(pattern,line))]
        require(len(matches)==1 and matches[0][0]>cursor,'missing, reordered or repeated producer evidence')
        cursor,m = matches[0]
        return m

    one('RETAINED_PACK_AUTHENTICATED')
    one(r'ADMISSION_PASS INCLUDED_ONLY MAX_PROVIDER_SECONDS \d+ PENDING_INCLUSIVE_USD [0-9.]+ PRIOR_TERMINATED \d+')
    one('ONE_CREATE_REQUEST')
    writer = one(r'BOUND_SANDBOX (sb-[A-Z0-9]+)')[1]
    one('SEALED_COMPILER_DELIVERED')
    one('SOURCE_INPUT_DELIVERED')
    seal = one(r'OUTPUT_COMMITTED ([0-9a-f]{64})')[1]
    one('TERMINATED '+writer)
    one('RECONCILED_ZERO_BILLED_KEEP_PENDING_RESERVE')
    proof = one(r'INDEPENDENT_VOLUME_READBACK_PASS proof\.zip ([1-9]\d{0,9}) ([0-9a-f]{64})')
    require(int(proof[1]) <= 1536*1024**2-65536,'excessive output')
    one('PROOF_RECEIPT_SHA256 '+seal)
    return writer,seal


def git(*args, data=None):
    return subprocess.check_output(['git',*args],cwd=REPO,input=data,timeout=20).decode().strip()


def render(log,controller,run,job,out):
    writer,seal=receipt(log)
    require(re.fullmatch('[0-9a-f]{40}',controller) and
            all(re.fullmatch('[1-9][0-9]{1,16}',x) for x in (run,job)), 'producer identity')
    head=git('rev-parse','HEAD')
    git('merge-base','--is-ancestor',controller,head)
    require(git('rev-parse','HEAD:host')==git('rev-parse',controller+':host')==
            '9ea3fc022434a042d1308edd56d0e4aaa5de2d90','device host changed')
    parent = git('rev-parse',controller+'^')[:7]
    prefix = 'andarium-v5-1001-'+parent
    require(("PREFIX = '"+prefix+"'") in git('show',controller+':tools/modal_v5_export.py').splitlines(),
            'unexpected producer generation')
    source = TOOLS/'andarium_v5_pull.py'
    require(git('hash-object',str(source))=='b316f5886f5a1ba1303acb39c4122ac651f55a74','reader drift')
    code=source.read_text().replace('andarium-v5-1001-eef27f3',prefix).replace(
        'sb-01MA65TYJYSVX0NG2T1CHHK9K8',writer)
    require(("WRITER = '"+writer+"'") in code.splitlines() and
            ("ROOT = '"+prefix+"/'") in code.splitlines(),'reader binding')
    compile(code,'andarium_v5_pull.py','exec')
    workflow=(TOOLS/'andarium_v5_ipa.yml.in').read_text()
    for key,value in {'P':head,'S':seal,'W':writer,'SHA':controller,'RUN':run,'JOB':job,
                      'PULL':git('hash-object','--stdin',data=code.encode())}.items():
        marker='@@'+key+'@@'
        require(marker in workflow,'missing template field')
        workflow=workflow.replace(marker,value)
    require('@@' not in workflow and not out.resolve().is_relative_to(REPO),
            'refuse to arm or overwrite a workflow')
    out.mkdir(mode=0o700,exist_ok=False)
    for name,content in [('andarium-v5-ipa.yml',workflow),('andarium_v5_pull.py',code)]:
        with (out/name).open('x') as f:
            f.write(content)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    cmds=p.add_subparsers(dest='action',required=True)
    verify=cmds.add_parser('verify')
    verify.add_argument('log',type=Path)
    verify.add_argument('writer')
    verify.add_argument('seal')
    prepare=cmds.add_parser('prepare')
    prepare.add_argument('log',type=Path)
    prepare.add_argument('controller')
    prepare.add_argument('run')
    prepare.add_argument('job')
    prepare.add_argument('out',type=Path)
    a=p.parse_args()
    if a.action=='verify':
        require(receipt(a.log)==(a.writer,a.seal),'independent log mismatch')
        print('VERIFIED_ANDROID_JOB_AND_READBACK')
    else:
        render(a.log,a.controller,a.run,a.job,a.out)
