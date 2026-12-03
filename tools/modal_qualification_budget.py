"""Qualification-only budget arithmetic. No provider allocations or writes."""
from decimal import Decimal
import sys

CPU_CORES = 8
MEMORY_GIB = 64
TIMEOUT_SECONDS = 300
MAX_CREDIT_USD = Decimal('1')
MONTHLY_CAP_USD = Decimal('30')
# Only a planning bound: actual authenticated Sandbox rates must be verified.
PUBLIC_CPU_PER_CORE_SECOND = Decimal('0.00003942')
PUBLIC_RAM_PER_GIB_SECOND = Decimal('0.00000667')


def compute_ceiling(cpu_rate, ram_rate):
    if any(type(rate) is not Decimal or not rate.is_finite() or rate <= 0
           for rate in (cpu_rate, ram_rate)):
        raise ValueError('invalid rate or unit evidence')
    return TIMEOUT_SECONDS * (CPU_CORES * cpu_rate + MEMORY_GIB * ram_rate)


def check_compute_budget(*, metered, billed, eligible_remaining, cpu_rate, ram_rate):
    """Arithmetic only; not a launch receipt or provider limit verification.

    Inputs must come from fresh workspace-wide evidence. Rates must be USD
    per physical CPU core-second and per GiB-second at the Sandbox tier.
    Reserve the entire $1 authorization, including unmetered concurrent use.
    """
    values = (metered, billed, eligible_remaining)
    if any(type(v) is not Decimal or not v.is_finite() for v in values):
        raise ValueError('missing or invalid billing evidence')
    if metered < 0 or billed > 0 or eligible_remaining < MAX_CREDIT_USD:
        raise ValueError('insufficient eligible credit or existing net charges')
    if metered + MAX_CREDIT_USD > MONTHLY_CAP_USD:
        raise ValueError('monthly budget cannot reserve qualification')
    ceiling = compute_ceiling(cpu_rate, ram_rate)
    # Require at least half the authorization left for ancillary uncertainty.
    if ceiling > MAX_CREDIT_USD / 2:
        raise ValueError('compute ceiling leaves inadequate reserve')
    return ceiling, MAX_CREDIT_USD - ceiling


def selftest():
    d = Decimal
    baseline = dict(metered=d('0'), billed=d('0'), eligible_remaining=d('30'),
                    cpu_rate=PUBLIC_CPU_PER_CORE_SECOND,
                    ram_rate=PUBLIC_RAM_PER_GIB_SECOND)
    assert check_compute_budget(**baseline) == (d('0.22267200'), d('0.77732800'))
    assert check_compute_budget(**(baseline | {'metered': d('29'), 'eligible_remaining': d('1')}))[0] == d('0.22267200')
    cases = [dict(eligible_remaining=None), dict(eligible_remaining=d('0.99')),
             dict(metered=d('29.01')), dict(metered=d('-1')), dict(billed=d('0.01')),
             dict(cpu_rate=d('NaN')), dict(ram_rate=d('0')), dict(cpu_rate=d('0.001')),
             dict(eligible_remaining=d('Infinity')), dict(cpu_rate=0.00003942)]
    for changes in cases:
        try:
            check_compute_budget(**(baseline | changes))
        except ValueError:
            pass
        else:
            raise AssertionError('invalid evidence accepted')
    print('PASS: 12 qualification budget cases; no allocation or admission')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    else:
        raise SystemExit('QUALIFICATION_NOT_ADMITTED: no automatic launch path')
