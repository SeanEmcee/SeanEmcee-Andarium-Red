"""Read only the build-1001 result from the existing Volume after external receipt verification."""
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sys
from time import monotonic

TOOLS = Path(__file__).resolve().parent
sys.path.extend([str(TOOLS), str(TOOLS.parent/'scripts')])
from andarium_v5_proof import receipt_info, need
from modal_existing_input_evidence import read_bounded
import modal_compact_credit_budget as billing
from modal_vm_qualification import inspect_provider, VOLUME

ROOT = 'andarium-v5-1001-eef27f3/'
WRITER = 'sb-01MA65TYJYSVX0NG2T1CHHK9K8'
VOLUME_ID = 'vo-qMUpcfTdKql3qArt9rksTX'


def billing_check(ws, cycle):
    need(datetime.now(timezone.utc).strftime('%Y-%m') == cycle, 'billing month changed')
    current = billing.validate_observation(billing.observation(ws.billing.summary(cycle=cycle)))
    used = billing.number(current['resources']['Deployed Apps'])
    credit = -billing.number(current['adjustments']['Credits'])
    need(billing.number(current['billed']) == 0 and billing.number(current['gross']) < billing.MONTHLY
         and billing.number(current['compute_upper']) <= billing.D('23.32')
         and used > 0 and abs(used-credit) <= billing.D('.02'), 'credit mismatch')
    return current


def fetch(modal, work, seal):
    need(re.fullmatch('[a-f0-9]{64}',seal) and modal.__version__=='1.6.4', 'requires authenticated receipt')
    need(os.environ['MODAL_ENVIRONMENT']=='main' and os.environ['GITHUB_RUN_ATTEMPT']=='1' and
         os.environ['GITHUB_REPOSITORY']=='SeanEmcee/SeanEmcee-Andarium-Red' and
         os.environ['GITHUB_ACTOR_ID']=='89365477' and os.environ['GITHUB_EVENT_NAME']=='push' and
         os.environ['GITHUB_REF']=='refs/heads/build/andarium-v5-guest-20261218', 'scope')
    ws = modal.Workspace.from_context()
    ws.hydrate()
    need(ws.name=='seanemcee', 'workspace')
    end = monotonic()+600

    cycle = datetime.now(timezone.utc).strftime('%Y-%m')

    def check():
        value = billing_check(ws, cycle)
        need(monotonic() < end, 'deadline')
        return value

    initial = check()
    inspect_provider(modal)
    writer = modal.Sandbox.from_id(WRITER)
    need(writer.object_id==WRITER and type(writer.poll()) is int, 'writer still active')
    volume = modal.Volume.from_name(VOLUME,environment_name='main',create_if_missing=False)
    volume.hydrate()
    need(volume.object_id==VOLUME_ID, 'volume identity')
    work.mkdir(mode=0o700,exist_ok=False)
    receipt = work/'receipt.json'
    with receipt.open('xb') as f:
        f.write(read_bounded(volume,ROOT+'receipt.json',2048))
    fields = receipt_info(receipt,seal)
    size,expected = fields['proof.zip']
    count = 0
    checksum = hashlib.sha256()
    with (work/'proof.zip').open('xb') as out:
        for block in volume.read_file(ROOT+'proof.zip'):
            count += len(block)
            need(count<=size and monotonic()<end and out.write(block)==len(block),'overflow or timeout')
            checksum.update(block)
    need(count==size and checksum.hexdigest()==expected,'proof changed')
    final = check()
    need(billing.number(final['compute_upper'])>=billing.number(initial['compute_upper']) and
         not list(modal.Sandbox.list()), 'reconciliation')
    print('AUTHENTICATED_ANDROID_17_PROOF', count, expected)


if __name__ == '__main__':
    tmp = Path(os.environ['RUNNER_TEMP'])
    sys.path.append(str(tmp/'observer'))
    import modal
    try:
        fetch(modal,tmp/'android-result',sys.argv[1])
    except Exception as exc:
        raise SystemExit('PROOF_TRANSFER_REJECTED '+type(exc).__name__) from None
