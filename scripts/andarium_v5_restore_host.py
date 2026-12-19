"""Restore only the authenticated device-host build and its six original APK resources."""
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tarfile
import zipfile

from andarium_v5_link import BUNDLE_ORDER, require, verify

ZIP_HASH = '9faf4ee73c92ba278b231c1a067a18b65f76a292cd9d43a8fa4b5ed8d957cd2d'
TAR_HASH = '075a5d6e51e7ae30b3c457751e7fbb629d5f55a028a2d7fbfd7391907e6b37c1'
BINARY = 'e96fb8370d4e5940159cc0d1042fb11b5f76b05766718e3de02540cdbb6075a2'


def digest(file):
    return hashlib.file_digest(file,'sha256').hexdigest()


def restore(archive,root):
    require(archive.is_file() and not archive.is_symlink() and archive.stat().st_size==274393851,'host size')
    require(root.resolve(strict=True)==root,'invalid build directory')
    host = root/'device-host'
    apks = root/'verified-official-apks'
    require(not os.path.lexists(host) and not os.path.lexists(apks),'existing output')
    with archive.open('rb') as source:
        require(digest(source)==ZIP_HASH,'unrecognized device artifact')
        source.seek(0)
        with zipfile.ZipFile(source) as z:
            require(z.namelist()==['device-host.tar.gz'],'host archive membership')
            with z.open('device-host.tar.gz') as s:
                require(digest(s)==TAR_HASH,'device host tar checksum')
            host.mkdir(mode=0o700)
            seen = set()
            with z.open('device-host.tar.gz') as s, tarfile.open(fileobj=s,mode='r|gz') as tar:
                for member in tar:
                    path = Path(member.name)
                    require(path.parts and path.parts[0]=='Andarium.app' and '..' not in path.parts
                            and path not in seen and (member.isfile() or member.isdir()), 'invalid host member')
                    seen.add(path)
                    target = host/path
                    if member.isdir():
                        target.mkdir(parents=True,exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True,exist_ok=True)
                        with tar.extractfile(member) as src,target.open('xb') as dst:
                            shutil.copyfileobj(src,dst,1024**2)
                        require(target.stat().st_size==member.size,'host file size')
                        target.chmod(member.mode & 0o777)
    app = host/'Andarium.app'
    require(len(seen)==70 and not (app/'andarium-system').exists(),'unexpected device bundle')
    with (app/'Andarium').open('rb') as f:
        require(digest(f)==BINARY,'host executable differs')
    apks.mkdir(mode=0o700)
    for filename in BUNDLE_ORDER[1:]:
        os.link(app/filename,apks/filename)
    return app


if __name__ == '__main__':
    verify(restore(Path(sys.argv[1]),Path(sys.argv[2])))
