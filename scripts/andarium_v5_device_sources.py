#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile actual device sources before the Android image and runtime link stage."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

KERNARIUM = 'fbe12ee72d195f0241c4fc24090a98b259026604'
TREE = '4bbe785cc473594874a0067b6281aa7c9d81f179'
RED = Path(__file__).resolve().parents[1]


def run(*args, cwd, capture=False):
    result = subprocess.run(args, cwd=cwd, check=True, text=True, timeout=540,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout.strip() if capture else None


def device_sources(root, out):
    def read(*args):
        return run(*args, cwd=root, capture=True)

    if (platform.system() != 'Darwin' or platform.machine() != 'arm64'
            or read('git', 'rev-parse', 'HEAD') != KERNARIUM
            or read('git', 'rev-parse', 'HEAD^{tree}') != TREE
            or not read('xcodebuild', '-version').startswith('Xcode 27')):
        raise ValueError('unreviewed platform or checkout')
    sdk = read('xcrun', '--sdk', 'iphoneos', '--show-sdk-path')
    sdk_version = read('xcrun', '--sdk', 'iphoneos', '--show-sdk-version')
    if tuple(map(int, sdk_version.split('.')[:2])) < (27, 2):
        raise ValueError('live motion permission checks require the iOS 27.2 SDK')
    target = 'arm64-apple-ios27.0'
    app = root/'Andarium'
    out.mkdir(mode=0o700)
    # Use the real package manifests and resources. No simulator products.
    scratch = out/'packages'
    run('xcrun', 'swift', 'build', '--package-path', app/'AndariumCore',
        '--scratch-path', scratch, '--configuration', 'release', '--target', 'AndariumCore',
        '--sdk', sdk, '--triple', target, cwd=root)
    # Xcode 27 may emit a module directory with an architecture-specific
    # member, or a single module file. Only accept products in this fresh build.
    imports = []
    for name in ('AndariumCore', 'GuestHostCore'):
        paths = sorted(scratch.rglob(name+'.swiftmodule'))
        print('SWIFT_PRODUCT', name, [str(p.relative_to(scratch)) for p in paths], flush=True)
        found = []
        for path in paths:
            if path.is_dir():
                members = [path/'arm64-apple-ios.swiftmodule', path/'arm64.swiftmodule']
            else:
                members = [path]
            for member in members:
                if member.is_file() and member.stat().st_size and member.resolve().is_relative_to(scratch.resolve()):
                    found.append(path.parent)
        if not found:
            raise ValueError('no arm64 iPhoneOS module for '+name)
        # swiftc will also reject simulator and macOS modules for this target.
        for folder in found:
            if folder not in imports:
                imports.append(folder)
    flags = [arg for folder in imports for arg in ('-I', str(folder))]
    compression = root/'.build/dependencies/ios-zstd/LibZstd.xcframework/ios-arm64'
    library = compression/'LibZstd.framework/LibZstd'
    if read('xcrun', 'lipo', '-archs', library) != 'arm64':
        raise ValueError('missing arm64 LibZstd')
    flags.extend(['-F', str(compression)])
    sources = []
    for directory in (app/'Andarium/Shared', app/'Andarium/Live', root/'GuestHost/Sources'):
        group = sorted(directory.rglob('*.swift'))
        if not group:
            raise ValueError('missing target folder '+str(directory))
        sources.extend(group)
    sys.path.insert(0, str(RED))
    from red_runtime_overlay import ADD_SWIFT
    live = ('RedClipboardCodec.swift', 'RedClipboardControls.swift',
            'RedHostRouteRuntime.swift', 'RedHostTransportRelay.swift')
    for name in (*ADD_SWIFT, *live):
        host = RED/'host'/name
        staged = app/'Andarium'/('Live' if name in live else 'Shared')/name
        if staged not in sources or staged.read_bytes() != host.read_bytes():
            raise ValueError('unmatched modified host source '+host.name)
    print('DEVICE_SOURCE_COUNT', len(sources), flush=True)
    loader = root/'GuestHost/Sources/KernariumRuntimeLoader.mm'
    run('xcrun', '--sdk', 'iphoneos', 'clang++', '-target', target, '-isysroot', sdk,
        '-std=c++20', '-fobjc-arc', '-fmodules', '-c', loader, '-o', out/'RuntimeLoader.o',
        cwd=root)
    run('xcrun', 'swiftc', '-module-name', 'Andarium', '-parse-as-library',
        '-sdk', sdk, '-target', target, *flags, '-swift-version', '5',
        '-default-isolation', 'MainActor', '-enable-upcoming-feature', 'MemberImportVisibility',
        '-enable-upcoming-feature', 'NonisolatedNonsendingByDefault',
        '-enable-upcoming-feature', 'InferIsolatedConformances',
        '-D', 'WHATS_NEW_TRACK_BETA', '-import-objc-header', app/'Config/Andarium-Bridging-Header.h',
        '-whole-module-optimization', '-emit-object', '-o', out/'Andarium.o', *sources, cwd=root)
    proof = dict(kernarium=KERNARIUM, red=read('git','-C',RED,'rev-parse','HEAD'),
                 compiler=read('xcrun','swiftc','-version'), sdk=sdk_version, target=target,
                 swift_files=len(sources), linked=False, objects={},
                 zstd_sha256=hashlib.sha256(library.read_bytes()).hexdigest())
    for path in (out/'RuntimeLoader.o', out/'Andarium.o'):
        if read('xcrun', 'lipo', '-archs', path) != 'arm64':
            raise ValueError('non-device architecture')
        platform_record = read('xcrun', 'otool', '-l', path)
        if not any(line.split() in (['platform', 'IOS'], ['platform', '2'], ['platform', 'iOS']) for line in platform_record.splitlines()):
            raise ValueError('device target missing '+platform_record[:300])
        proof['objects'][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    (out/'device.json').write_text(json.dumps(proof, sort_keys=True, indent=2)+'\n')
    print('IPHONEOS_DEVICE_OBJECTS_PASS', json.dumps(proof, sort_keys=True))


if __name__ == '__main__':
    device_sources(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]))
