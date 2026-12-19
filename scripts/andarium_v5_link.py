"""Link the genuine device target before delivery of the independent Android disk."""
import hashlib
from pathlib import Path
import plistlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host_firstboot import PROJECT_ANCHOR, BUNDLE_ORDER, validate_existing


def require(value, reason):
    if not value:
        raise ValueError(reason)


def verify(app):
    require(app.name == 'Andarium.app' and app.is_dir() and not app.is_symlink(), 'app')
    with (app/'Info.plist').open('rb') as f:
        info = plistlib.load(f)
    for key, value in [('CFBundleIdentifier','dev.andarium.red'),('CFBundleDisplayName','Andarium Red'),
                       ('CFBundleExecutable','Andarium'),('CFBundleSupportedPlatforms',['iPhoneOS'])]:
        require(info.get(key) == value, key)
    require(not (app/'andarium-system').exists() and not (app/'andarium-system').is_symlink(), 'unexpected guest')
    names = set(BUNDLE_ORDER[1:])
    require({p.relative_to(app).as_posix() for p in app.rglob('*.apk')} == names, 'app payload')
    for name in sorted(names):
        validate_existing(name,app/name)
    binaries = [app/'Andarium'] + [app/'Frameworks'/(n+'.framework')/n for n in
                                   ('KRuntime_Android_6_18_4K','MesaEGL','MesaGallium','KosmicKrisp')]
    for path in binaries:
        require(path.is_file() and not path.is_symlink(), 'binary')
        def show(*args):
            return subprocess.check_output(['xcrun',*args,str(path)], text=True).strip()
        require(show('lipo','-archs') == 'arm64', 'architecture')
        require(['platform','IOS'] in [s.split() for s in show('vtool','-show-build').splitlines()], 'platform')
        print('DEVICE_ARM64',path.name,hashlib.sha256(path.read_bytes()).hexdigest())
    print('DEVICE_LINK_PASS SIX_APKS_VERIFIED GUEST_STILL_REQUIRED')


def link(k):
    require(k == ROOT/'.build/Kernarium' and not (k/'.build/andarium-system').exists(), 'workspace')
    project = k/'Andarium/Andarium.xcodeproj/project.xcproj'
    old = project.read_bytes()
    anchor = (PROJECT_ANCHOR+'\n').encode()
    require(old.count(anchor)==1 and old.count(b'andarium-system')==1,'resource definition')
    changed = old.replace(anchor,b'')
    output = k/'.build/DeviceLink'
    require(not output.exists(), 'fresh derived data required')
    # Defer only the directory copy. No placeholder images, signing or IPA.
    try:
        project.write_bytes(changed)
        subprocess.run(['xcodebuild','-quiet','-project','Andarium/Andarium.xcodeproj','-scheme','Andarium',
                        '-configuration','Release','-destination','generic/platform=iOS',
                        '-derivedDataPath',str(output),'PRODUCT_BUNDLE_IDENTIFIER=dev.andarium.red',
                        'INFOPLIST_KEY_CFBundleDisplayName=Andarium Red','CODE_SIGNING_ALLOWED=NO',
                        'CODE_SIGNING_REQUIRED=NO','build'],cwd=k,check=True)
        require(project.read_bytes()==changed,'project drift')
    finally:
        project.write_bytes(old)
    require(project.read_bytes()==old,'project restoration')
    verify(output/'Build/Products/Release-iphoneos/Andarium.app')


if __name__ == '__main__':
    link(Path(sys.argv[1]).resolve(strict=True))
