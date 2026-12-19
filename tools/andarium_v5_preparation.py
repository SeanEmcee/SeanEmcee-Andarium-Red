"""V5 fixed preparation limits. A cost comparison confers no execution authority."""
import modal_compact_credit_budget as budget

WRITER_SECONDS = 1080
CPU = 8
RAM_GIB = 64


def writer_timeout(duration, remaining):
    if type(duration) is not int or duration < budget.MIN_PROVIDER_SECONDS:
        raise ValueError('insufficient writer duration')
    return min(WRITER_SECONDS, duration, budget.provider_seconds(remaining))


def limits(seconds):
    if type(seconds) is not int or not budget.MIN_PROVIDER_SECONDS <= seconds <= WRITER_SECONDS:
        raise ValueError('invalid V5 provider timeout')
    return dict(cpu=(CPU, CPU), memory=(RAM_GIB * 1024, RAM_GIB * 1024),
                timeout=seconds, block_network=True, runtime='vm', secrets=[])


def compare(initial, current, rates):
    """Use the maximum launch shape even if the remaining window is shorter."""
    shape = limits(WRITER_SECONDS)
    cpu, ram = budget.rates_per_second(budget.rate_snapshot(rates))
    reserve = shape['timeout'] * (max(shape['cpu']) * cpu + max(shape['memory']) * ram / 1024)
    if not 0 < reserve <= budget.ATTEMPT / 2:
        raise ValueError('V5 reservation exceeds half of attempt allowance')
    return budget.enforce(initial, current, reserve, prospective=True)
