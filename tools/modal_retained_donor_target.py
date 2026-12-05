"""Independently authenticated target manifest and Git tree, no provider I/O.

No remote fetching here. Require the exact reviewed public manifest seal;
read and hash raw commit/tree objects from an already obtained local Git
object store. No blob downloads, replace refs, lazy fetch or mutable HEAD.
"""
import hashlib
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from time import monotonic
from modal_existing_input_evidence import CAP,MANIFEST_SHA,pins
from modal_offline_repo import Guard,real_directory

PROJECT='prebuilts/build-tools'
UPSTREAM='platform/prebuilts/build-tools'
REVISION='9b6c8c6a2f582a9d7817fd8275c8014959c60cc4'
OID='0018ad1e20f62a4bb426908c9397ee1253954cd5'
EXPECTED_BLOBS=2490
TARGET_PATH='sysroots/aarch64-unknown-linux-musl/include/bits/ipcstat.h'
EXACT_TREE_PROOF={'revision':REVISION,'tree':'ea52996a4beaea187e897b10ce36bcb913b92e02','oid':OID,'path':TARGET_PATH,'unique_blobs':2490,'tree_bytes':283815,'tree_objects':383,'entries':7583}
REFERENCE_CAP=4096
REFERENCE_BYTES=19
REFERENCE_SHA256='d4d0a193a653131def47e5f9e099dc089b1407d8936578def78080a6dce4876d'
EXACT_REFERENCE_PROOF=EXACT_TREE_PROOF|{'bytes':REFERENCE_BYTES,'sha256':REFERENCE_SHA256}
TREE_CAP=2*1024**2
TOTAL_CAP=8*1024**2
HEX=re.compile(r'[0-9a-f]{40}\Z')
PATH=re.compile(r'[A-Za-z0-9_./+-]{1,512}\Z')

def manifest_pin(raw):
    if type(raw) is not bytes or not 0<len(raw)<=CAP:
        raise ValueError('independent manifest outside bound')
    expected=pins(raw)
    matches=[x for x in ET.fromstring(raw).iter('project') if (x.get('path') or x.get('name'))==PROJECT]
    if len(matches)!=1 or matches[0].get('name')!=UPSTREAM or matches[0].get('remote')!='aosp' or expected.get(PROJECT)!=REVISION:
        raise ValueError('independent donor manifest target differs')
    return REVISION

def git_oid(kind,raw):
    return hashlib.sha1(kind.encode()+b' '+str(len(raw)).encode()+b'\0'+raw).hexdigest()

def prove_tree(local,revision,oid,*,deadline,expected_blobs=None):
    real_directory(local)
    if not HEX.fullmatch(revision) or not HEX.fullmatch(oid):
        raise ValueError('invalid content-addressed target')
    seconds=min(20,int(deadline-monotonic()))
    if seconds<=0:raise TimeoutError('independent tree deadline reached')
    g=Guard(seconds,1)
    g.env['GIT_NO_REPLACE_OBJECTS']='1'
    if g.git(local,'rev-parse','--show-object-format')!=b'sha1\n':
        raise ValueError('independent target requires SHA1 Git')
    used=0
    def raw(kind,identity):
        nonlocal used
        if monotonic()>=deadline:raise TimeoutError('independent tree deadline reached')
        size=g.git(local,'--no-replace-objects','cat-file','-s',identity,cap=32).strip()
        if not size.isdigit() or int(size)>TREE_CAP or used+int(size)>TOTAL_CAP:
            raise ValueError('raw Git object reservation exceeded')
        data=g.git(local,'--no-replace-objects','cat-file',kind,identity,cap=int(size))
        if len(data)!=int(size) or git_oid(kind,data)!=identity:
            raise ValueError('raw Git object hash differs')
        used+=len(data)
        return data
    commit=raw('commit',revision)
    first=commit.split(b'\n',1)[0]
    if not re.fullmatch(rb'tree [0-9a-f]{40}',first):
        raise ValueError('invalid raw commit tree anchor')
    root=first[5:].decode()
    stack=[(root,'',0)]
    blobs=set();targets=[];trees=0;entries=0
    while stack:
        identity,prefix,depth=stack.pop()
        trees+=1
        if trees>4096 or depth>64:raise ValueError('raw tree traversal bound')
        data=raw('tree',identity)
        pos=0;names=set()
        while pos<len(data):
            entries+=1
            if entries>100000:raise ValueError('raw tree entry bound')
            end=data.find(b'\0',pos)
            if end<0 or end+21>len(data):raise ValueError('malformed raw tree entry')
            mode,sep,name=data[pos:end].partition(b' ')
            if not sep or not name or name in names or name in (b'.',b'..') or b'/' in name:
                raise ValueError('invalid raw tree entry name')
            names.add(name)
            child=data[end+1:end+21].hex()
            pos=end+21
            path=prefix+name.decode('utf-8',errors='strict')
            if mode==b'40000':
                stack.append((child,path+'/',depth+1))
            elif mode in (b'100644',b'100755',b'120000'):
                blobs.add(child)
                if child==oid and mode in (b'100644',b'100755'):
                    if not PATH.fullmatch(path) or len(targets)>=32:raise ValueError('target path outside bound')
                    targets.append(path)
            elif mode!=b'160000':
                raise ValueError('unsupported raw Git tree mode')
    if expected_blobs is not None and len(blobs)!=expected_blobs:
        raise ValueError('independent inventory count differs from production receipt')
    if not targets:raise ValueError('exact target regular blob absent from independently pinned tree')
    return {'revision':revision,'tree':root,'oid':oid,'path':sorted(targets)[0],
            'unique_blobs':len(blobs),'tree_bytes':used,'tree_objects':trees,'entries':entries}

def target(manifest_raw,local,*,deadline):
    revision=manifest_pin(manifest_raw)
    proof=prove_tree(local,revision,OID,deadline=deadline,expected_blobs=EXPECTED_BLOBS)
    if proof!=EXACT_TREE_PROOF:raise ValueError('exact independently authenticated tree receipt differs')
    return proof

def reference(raw):
    if type(raw) is not bytes or len(raw)!=REFERENCE_BYTES or git_oid('blob',raw)!=OID or hashlib.sha256(raw).hexdigest()!=REFERENCE_SHA256:
        raise ValueError('exact upstream reference blob identity differs')
    return EXACT_TREE_PROOF|{'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
