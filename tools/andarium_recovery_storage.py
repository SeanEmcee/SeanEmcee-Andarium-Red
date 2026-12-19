"""Read current GitHub capacity before acquiring the single build-tools project.

Read-only. No write or transfer authority survives this process. Recheck before
any subsequent transfer and publication, including duplicate-key protection.
"""
import http.client
import json
import os
from pathlib import Path
from time import monotonic

REPO = "SeanEmcee/SeanEmcee-Andarium-Red"
PREFIX = "andarium-build-tools-9b6c8c6a"
RESERVE = 2 * 1024**3


def check(ok, message):
    if not ok:
        raise ValueError(message)


def natural(n):
    check(type(n) is int and n >= 0, 'invalid size or count')
    return n


def capacity(get):
    usage = get('cache/usage')
    check(usage['full_name'] == REPO, 'repository mismatch')
    used = natural(usage['active_caches_size_in_bytes'])
    count = natural(usage['active_caches_count'])
    check(count < 100, 'cannot prove complete inventory within one page')
    inventory = get('caches?per_page=100')
    rows = inventory['actions_caches']
    check(len(rows) == natural(inventory['total_count']) == count == len({r['id'] for r in rows}),
          'stale or incomplete inventory')
    check(not any(r['key'].startswith(PREFIX) for r in rows), 'existing recovery material must be reconciled')
    used = max(used, sum(natural(row['size_in_bytes']) for row in rows))
    limit = natural(get('cache/storage-limit')['max_cache_size_gb'])
    check(0 < limit <= 10 and used + RESERVE < limit * 10**9, 'free storage not established')
    return used, limit


def inspect():
    env = os.environ
    event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_bytes())
    check(env['GITHUB_REPOSITORY'] == event['repository']['full_name'] == REPO
          and event['repository']['visibility'] == 'public' and event['repository']['private'] is False
          and env['HOST_TYPE'] == 'github-hosted' and env['GITHUB_RUN_ATTEMPT'] == '1'
          and event['after'] == env['GITHUB_SHA'] and event['forced'] is False
          and event['ref'] == env['GITHUB_REF'] == 'refs/heads/build/andarium-v5-guest-20261218',
          'unexpected execution context')
    end = monotonic() + 35

    def get(path):
        remaining = end - monotonic()
        check(remaining > 0, 'deadline exceeded')
        c = http.client.HTTPSConnection('api.github.com', timeout=min(10, remaining))
        try:
            c.request('GET', '/repos/' + REPO + '/actions/' + path,
                      headers={'Authorization': 'Bearer ' + env['GH_TOKEN'],
                               'Accept': 'application/vnd.github+json',
                               'User-Agent': 'Andarium-recovery-storage'})
            response = c.getresponse()
            print(path, 'HTTP', response.status, flush=True)
            check(response.status == 200, 'capacity not independently verified')
            data = response.read(262145)
            check(len(data) <= 262144 and monotonic() < end, 'response beyond limits')
            return json.loads(data)
        finally:
            c.close()

    capacity(get)
    print('RECOVERY_STORAGE_OBSERVED_WITHIN_FREE_LIMIT; NO_TRANSFER_OR_CACHE_WRITE')


if __name__ == '__main__':
    inspect()
