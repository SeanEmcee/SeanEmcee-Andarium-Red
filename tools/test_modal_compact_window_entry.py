"""Regression for exact guest entry and sealed compact admission; local mocks only."""
import hashlib
from unittest.mock import patch,Mock
from pathlib import Path
from modal_dependency_ingress import encode
import modal_compact_entry as entry
import modal_compact_topology as topology
import modal_compact_execution as execution
import modal_compact_guest as guest

def main():
    raw=encode({'fixture':'entry only'}).decode()
    digest=hashlib.sha256(raw.encode()).hexdigest()
    class Stop(Exception):pass
    # Reproduce the original entry's missing provider_root=True keyword
    # without touching the kernel or the provider. Stop before local writes.
    def expected(path,*,readonly,provider_root=False):
        assert path==Path('/andarium-volume')
        assert readonly is False and provider_root is True
    with patch.object(topology,'mount_identity',side_effect=expected) as mount,          patch.object(execution,'checked_request',side_effect=Stop) as request,          patch.object(guest,'run_guest') as run:
        try:entry.main([raw,digest])
        except Stop:pass
        else:raise AssertionError('guest entry did not reach checked request')
        mount.assert_called_once_with(Path('/andarium-volume'),readonly=False,provider_root=True)
        request.assert_called_once()
        run.assert_not_called()
    print('COMPACT_GUEST_ENTRY_EFFECTIVE_PROVIDER_ROOT_PASS; NO_MOUNTS_OR_PROVIDER_ACCESS',flush=True)

if __name__=='__main__':main()
