"""Test the private V5 Soong policy in disposable local clones and an empty environment.

Arguments are existing local Red, Kernarium and LineageOS android_build_soong
Git repositories. Requires Go, Git and bash. Does not compile Android.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import modal_v5_compile as compiler
from modal_v5_export import compiler_event


def run(*args, success=True, **opts):
    result = subprocess.run(args, timeout=120, capture_output=True, **opts)
    if success:
        result.check_returncode()
    elif not result.returncode:
        raise AssertionError('expected refusal')
    return result


def clone(source, root, revision):
    run('git', 'clone', '--local', '--no-hardlinks', '--no-checkout', source, root)
    run('git', '-C', root, 'checkout', '--detach', revision)


def test_policy(red, k, soong, root):
    source = root/'aosp'
    host = source/'build/soong'
    vendor = root/'Kernarium'
    clone(soong,host,compiler.SOONG_REV)
    clone(k,vendor,'fbe12ee72d195f0241c4fc24090a98b259026604')
    main = host/'cmd/soong_build/main.go'
    original = compiler.pinned(main,compiler.SOONG_MAIN)
    policy = root/'policy.py'
    policy.write_text(compiler.host_policy(red))
    assert hashlib.sha256(policy.read_bytes()).hexdigest() == '22750f72096c9779148b081274336f43c078d4b86883532a94ae55721076d63a'
    audit = root/'limits.txt'
    apply = (policy,'apply','--workspace',source,'--audit',audit)
    restore = (policy,'restore','--workspace',source)
    run(sys.executable,'-B','-O',*apply,success=False)
    assert main.read_text() == original
    run(sys.executable,'-B',*apply)
    modified = main.read_text()
    assert modified != original and 'Go 32GiB, GC 20%, GOMAXPROCS=21' in audit.read_text()
    run(sys.executable,'-B',*apply,success=False)
    run('gofmt',main)
    main.write_text(modified+'\n')
    run(sys.executable,'-B',*restore,success=False)
    assert main.read_text() == modified+'\n'
    main.write_text(modified)
    run(sys.executable,'-B',*restore)
    assert main.read_text() == original
    # Compile exactly the inserted prologue and inspect the Go runtime, without
    # relying on any inherited variables or running the Android build.
    prologue = modified[modified.index('func main() {'):modified.index('flag.Parse()\n',modified.index('func main() {'))]
    fixture = root/'probe.go'
    fixture.write_text('package main\nimport ("fmt"; "os"; "runtime"; "runtime/debug"; "time")\n'
                       +prologue+'fmt.Println(debug.SetMemoryLimit(-1),debug.SetGCPercent(20),runtime.GOMAXPROCS(0))\n}\n')
    run('go','build','-o',root/'probe',fixture,env=os.environ|{'GOPROXY':'off','GOTOOLCHAIN':'local'})
    result = run(root/'probe',env={})
    assert result.stdout.strip()==b'34359738368 20 21'
    assert compiler_event(result.stderr.decode().strip()) == 'V5_SOONG_RUNTIME_ACTIVE'

    # Exercise the real reviewed driver's apply and restore commands separately
    # from the vendor build. Test both the exit trap and normal verification path.
    driver = vendor/compiler.VENDOR
    temp = driver.with_name('build-aosp.andarium-host-ci.sh')
    run(sys.executable,'-B',red/'scripts/create_verified_soong_build_driver.py',
        '--original',driver,'--derived',temp,'--audit',root/'audit.txt')
    run('bash','-n',temp)
    script = temp.read_text()
    apply_script = script[script.index('# CI-only Soong host'):script.index('SOONG_BUILD_GRAPH=')]
    start = script.index('# Restore pinned Soong')
    restore_script = script[start:script.index('"$VERIFIER" --android-root',start)]
    env = os.environ | dict(ANDARIUM_RED_MEMORY_PATCH_SCRIPT=str(policy),
                            ANDARIUM_RED_MEMORY_AUDIT=str(audit),AOSP_SOURCE=str(source))
    for fail in (True,False):
        body = apply_script + ('\nexit 39\n' if fail else '\n'+restore_script)
        proc = run('bash','-euc',body,env=env,success=not fail)
        assert proc.returncode == (39 if fail else 0)
        assert b'ANDARIUM_SOONG_HOST_SOURCE_RESTORED' in proc.stdout
        assert main.read_text() == original and not run('git','-C',host,'status','--porcelain').stdout
    print('REAL_PINNED_SOONG_HOST_POLICY_EMPTY_ENV_AND_RESTORATION_PASS')


def diagnostics():
    failed = 'FAILED: out/andarium-red-userdebug/soong/build.lineage_andarium.ninja'
    assert hashlib.sha256(failed.encode()).hexdigest() == 'f0a346271ae9765d5eb89472cea7047298e2e9a9a9498b7fcb0938538ea482a8'
    assert compiler_event(failed) == 'V5_SOONG_GRAPH_FAILED'
    assert compiler_event('Killed') == 'V5_COMPILER_KILLED'
    assert compiler_event('panic: private detail') == 'V5_COMPILER_RUNTIME_ERROR'
    assert compiler_event('error: confidential/Android.bp:1') == 'V5_COMPILER_BLUEPRINT_ERROR'
    stats = 'V5_COMPILER_RESOURCES CHILD_MAXRSS_KIB 224 VM_OOM_KILLS 0'
    assert compiler_event(stats) == stats and compiler_event(stats+' private detail') is None
    assert compiler_event('FAILED: private detail') is None
    print('SOONG_FAILURE_STAGE_AND_DIAGNOSTIC_REDACTION_PASS')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('verification requires assertions')
    diagnostics()
    with tempfile.TemporaryDirectory() as tmp:
        test_policy(*(Path(x).resolve(strict=True) for x in sys.argv[1:]),Path(tmp).resolve())
