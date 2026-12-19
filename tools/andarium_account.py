"""One account observation, no authority to read retained data or launch a job."""
from decimal import Decimal
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import zipfile


def require(condition):
    if not condition:
        raise ValueError("observation rejected")


def prepare(tmp):
    # Use the wheel versions from 145504249333 on the disposable runner only.
    from email.parser import BytesParser
    import re
    def canonical(v):
        return re.sub(r'[-_.]+', '-', v).lower()
    expected = {canonical(x.split('==')[0]): x.split('==')[1] for x in
                Path(__file__).with_name('andarium_observer_versions.txt').read_text().splitlines()}
    target = tmp/'observer'
    target.mkdir(mode=0o700)
    for file in sorted((tmp/'wheels').glob('*.whl')):
        with zipfile.ZipFile(file) as z:
            meta, = [p for p in z.namelist() if p.endswith('.dist-info/METADATA')]
            message = BytesParser().parsebytes(z.read(meta))
            require(expected.pop(canonical(message['Name'])) == message['Version'])
            for name in z.namelist():
                path = Path(name)
                require(not path.is_absolute() and '..' not in path.parts)
                if name.endswith('/') or '.data' in path.parts[0]:
                    continue
                require(not (target/path).exists())
                z.extract(name, target)
    require(not expected)


def observe(modal, policy):
    require(os.environ.get('MODAL_TOKEN_ID') and os.environ.get('MODAL_TOKEN_SECRET'))
    require(datetime.now(timezone.utc).strftime('%Y-%m') == '2026-12')
    w = modal.Workspace.from_context()
    w.hydrate()
    require(w.name == 'seanemcee')
    summary = w.billing.summary(cycle='2026-12')
    obs = policy.validate_observation(policy.observation(summary))
    rates = policy.rate_snapshot(w.billing.rates())
    compute = policy.number(obs['compute_upper'])
    gross = policy.number(obs['gross'])
    require(gross >= Decimal('3.01932453') and policy.number(obs['billed']) == 0)
    require(abs(policy.number(obs['resources']['Deployed Apps'])-Decimal('1.31')) < Decimal('.01'))
    print('ACCOUNT_AND_DASHBOARD_RECONCILED; ZERO_BILLED; STORAGE_OFFSET_CONFIRMED')
    reserve = policy.compute_reserve(rates)
    uncertainty = policy.number(obs['uncertainty'])
    projection = compute + uncertainty + policy.PRIOR + policy.ATTEMPT + 2*reserve
    try:
        policy.enforce(obs, obs, reserve, prospective=True)
    except ValueError:
        require(projection > policy.MONTHLY or gross + policy.ATTEMPT > policy.MONTHLY)
        print('PREPARATION_REFUSED_BY_ORIGINAL_FINANCIAL_CONTRACT')
        if Decimal('0.10') <= projection-policy.MONTHLY < Decimal('0.12'):
            print('PROJECTION_CONFIRMS_DASHBOARD_ESTIMATE')
    else:
        print('ARITHMETIC_ONLY_PASSED')
    from andarium_v5_preparation import compare
    exposure = compare(obs, obs, rates)
    require(exposure <= policy.MONTHLY)
    print('PREPARATION_1080_DOUBLE_RESERVE_PASS')
    if Decimal('29.92') <= exposure < Decimal('29.95'):
        print('PROJECTION_IN_REVIEWED_RANGE')
    print('NO_LAUNCH_AUTHORITY; NO_VOLUME_READ; NO_RETRY')


if __name__ == '__main__':
    tmp = Path(os.environ['RUNNER_TEMP'])
    if sys.argv[1:] == ['prepare']:
        prepare(tmp)
    elif sys.argv[1:] != ['observe']:
        raise SystemExit('explicit mode required')
    sys.path.extend([str(Path(__file__).resolve().parent), str(tmp/'observer')])
    import modal
    import modal_compact_credit_budget as policy
    require(modal.__version__ == '1.6.4')
    if sys.argv[1:] == ['prepare']:
        import inspect
        from andarium_v5_preparation import limits, WRITER_SECONDS
        params = inspect.signature(modal.Sandbox.create)
        params.bind('sleep', 'infinity', app=None, image=None, name='check',
                    volumes={}, **limits(WRITER_SECONDS))
        print('SDK_CREATE_SIGNATURE_BIND_PASS')
    if sys.argv[1:] == ['observe']:
        try:
            observe(modal, policy)
        except Exception as error:
            raise SystemExit('ACCOUNT_OBSERVATION_UNAVAILABLE ' + type(error).__name__) from None
