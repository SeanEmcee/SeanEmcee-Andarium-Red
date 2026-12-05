"""Git protocol v2 object-info metadata codec; no I/O or Git checkout imports."""
import re
META_CAP=1024*1024
EXPECTED_BLOBS=2490
OID_RE=re.compile(r'[0-9a-f]{40}\Z')

def packets(raw):
    if type(raw) is not bytes or not 0<len(raw)<=META_CAP:
        raise ValueError('packet response bound')
    pos=0;lines=[]
    while pos<len(raw):
        size=raw[pos:pos+4]
        if not re.fullmatch(rb'[0-9a-fA-F]{4}',size):
            raise ValueError('invalid packet length')
        n=int(size,16);pos+=4
        if n==0:
            if pos!=len(raw):raise ValueError('trailing bytes after flush')
            return lines
        if not 4<n<=65520 or pos+n-4>len(raw):
            raise ValueError('truncated or unsupported packet')
        body=raw[pos:pos+n-4];pos+=n-4
        # gitprotocol-common: accept text pkt-lines with or without LF.
        # Strip exactly one optional LF; reject embedded control bytes.
        line=body[:-1] if body.endswith(b'\n') else body
        if not line or any(b<32 or b>126 for b in line):
            raise ValueError('invalid packet line')
        lines.append(line)
    raise ValueError('missing final flush')

def capabilities(raw):
    # HTTP smart v2 advertises version 2 directly.
    rows=packets(raw)
    if not rows or rows[0]!=b'version 2':
        raise ValueError('upstream did not advertise Git protocol v2')
    caps={}
    for row in rows[1:]:
        key,sep,value=row.partition(b'=')
        if not re.fullmatch(rb'[A-Za-z0-9-]+',key) or key in caps:
            raise ValueError('invalid or duplicate advertised capability')
        caps[key]=value
    if caps.get(b'object-format',b'sha1')!=b'sha1':
        raise ValueError('upstream object format differs')
    return caps

def size_request(ids):
    if not ids or len(ids)>EXPECTED_BLOBS or ids!=sorted(set(ids)) or any(not OID_RE.fullmatch(x) for x in ids):
        raise ValueError('invalid exact object request')
    def pkt(s):return ('%04x'%(len(s)+4)).encode()+s
    return pkt(b'command=object-info\n')+b'0001'+pkt(b'size\n')+b''.join(pkt(('oid '+x+'\n').encode()) for x in ids)+b'0000'

def sizes(raw,ids):
    size_request(ids)
    lines=packets(raw)
    if not lines or lines[0]!=b'size' or len(lines)!=len(ids)+1:
        raise ValueError('incomplete object-info response')
    found={}
    for line in lines[1:]:
        m=re.fullmatch(rb'([0-9a-f]{40}) (0|[1-9][0-9]{0,19})',line)
        if not m:raise ValueError('missing or malformed object size')
        oid=m[1].decode()
        if oid not in ids or oid in found:raise ValueError('unexpected or duplicate object size')
        found[oid]=int(m[2])
    if set(found)!=set(ids):raise ValueError('incomplete object membership')
    return found
