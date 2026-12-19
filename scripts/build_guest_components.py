"""Compile the actual guest modules without a platform key or system image."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import zipfile

def call(*args):
    subprocess.run(args, check=True, timeout=90)


def package(tmp, tools, jar, platform, module, src, package_name, classes, expected):
    d = tmp / module
    d.mkdir()
    manifest = (src / 'AndroidManifest.xml').read_bytes()
    args = []
    if module == 'TwoyiRedLauncher':
        manifest = runpy.run_path('install_source_overlay.py')['launcher_manifest'](manifest)
        call(tools/'aapt2', 'compile', '--dir', src/'res', '-o', d/'res.zip')
        args = ['-A', src/'assets', d/'res.zip']
    (d/'AndroidManifest.xml').write_bytes(manifest)
    call(tools/'aapt2', 'link', '-I', jar, '--manifest', d/'AndroidManifest.xml',
         '--min-sdk-version', '33', '--target-sdk-version', platform, '-o', d/'linked.apk', *args)
    call('jar', 'cf', d/'classes.jar', '-C', Path('.build/guest-java')/classes, '.')
    call(tools/'d8', '--min-api', '33', '--lib', jar, '--output', d, d/'classes.jar')
    with zipfile.ZipFile(d/'linked.apk', 'a') as z:
        z.write(d/'classes.dex', 'classes.dex')
    out = d / (module + '-unsigned.apk')
    call(tools/'zipalign', '-f', '4', d/'linked.apk', out)
    call(tools/'zipalign', '-c', '4', out)
    name = subprocess.check_output([tools/'aapt2', 'dump', 'packagename', out], text=True).strip()
    if name != package_name:
        raise ValueError('application ID mismatch')
    with zipfile.ZipFile(out) as z:
        dex = z.read('classes.dex')
        if z.testzip() is not None or not dex.startswith(b'dex\n'):
            raise ValueError('corrupt APK')
        for cls in expected:
            if ('L' + name.replace('.', '/') + '/' + cls + ';').encode() not in dex:
                raise ValueError('missing implementation ' + cls)
        if classes == 'launcher':
            for asset in (src/'assets').glob('*.png'):
                if z.read('assets/'+asset.name) != asset.read_bytes():
                    raise ValueError('asset mismatch')
            xml = subprocess.check_output([tools/'aapt2', 'dump', 'xmltree', out,
                                           '--file', 'AndroidManifest.xml'])
            for key in ('android.intent.category.HOME', 'HostNexaris', 'HostURLOS',
                        'HostRapBox', 'HostRapKeys', 'HostSettings'):
                if key.encode() not in xml:
                    raise ValueError('missing launcher declaration ' + key)
    print('GUEST_COMPONENT_VERIFIED', json.dumps(dict(module=module, app=name,
          sha256=hashlib.sha256(out.read_bytes()).hexdigest(), size=out.stat().st_size,
          signed=False, system_image=False)), flush=True)


def main():
    sdk = Path(os.environ['ANDROID_HOME'])
    versions = [p for p in (sdk/'build-tools').iterdir() if re.fullmatch(r'\d+\.\d+\.\d+', p.name)]
    tools = max(versions, key=lambda p: tuple(map(int, p.name.split('.'))))
    jar = Path(subprocess.check_output(['bash','-c',
        'find "$ANDROID_HOME/platforms" -maxdepth 2 -name android.jar -type f | sort -V | tail -1'],
        text=True).strip())
    platform = re.fullmatch(r'android-(\d+)(?:\.\d+)?', jar.parent.name)[1]
    print('Platform', jar, 'tools', tools, flush=True)
    call('bash', 'scripts/preflight_android_guest_java.sh')
    with tempfile.TemporaryDirectory(dir=os.environ['RUNNER_TEMP']) as temp:
        package(Path(temp), tools, jar, platform, 'TwoyiRedLauncher', Path('launcher_src'),
                'dev.twoyi.redlauncher', 'launcher',
                ['MainActivity','HostShortcutActivity','HostLaunchBridgeProvider','HostNetworkBridgeProvider'])
        package(Path(temp), tools, jar, platform, 'TwoyiRedClipboard', Path('guest_clipboard'),
                'dev.twoyi.redclipboard', 'clipboard', ['ClipboardBridgeProvider'])
        if os.environ.get('RETAIN_VERIFIED_GUEST') == '1':
            dest = Path(os.environ['RUNNER_TEMP']) / 'verified-guest'
            dest.mkdir(mode=0o700)
            for module in ('TwoyiRedLauncher', 'TwoyiRedClipboard'):
                name = module + '-unsigned.apk'
                (Path(temp)/module/name).rename(dest/name)
    print('GUEST_COMPONENTS_PASS unsigned compile only')


if __name__ == '__main__':
    main()
