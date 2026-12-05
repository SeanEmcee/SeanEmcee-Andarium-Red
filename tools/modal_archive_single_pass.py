"""Local bounded Zstandard stream. No provider transport or admission authority."""
import ctypes as C
import hashlib
import os
import stat

CHUNK=65536

class In(C.Structure):
    _fields_=[('src',C.c_void_p),('size',C.c_size_t),('pos',C.c_size_t)]

class Out(C.Structure):
    _fields_=[('dst',C.c_void_p),('size',C.c_size_t),('pos',C.c_size_t)]


def library():
    lib=C.CDLL('libzstd.so.1')
    for name,args,rest in (
        ('ZSTD_createDCtx',[],C.c_void_p),
        ('ZSTD_freeDCtx',[C.c_void_p],C.c_size_t),
        ('ZSTD_DCtx_setParameter',[C.c_void_p,C.c_int,C.c_int],C.c_size_t),
        ('ZSTD_decompressStream',[C.c_void_p,C.POINTER(Out),C.POINTER(In)],C.c_size_t),
        ('ZSTD_isError',[C.c_size_t],C.c_uint),
    ):
        fn=getattr(lib,name);fn.argtypes=args;fn.restype=rest
    return lib


class SinglePass:
    """One forward-only read, bounded chunks and a 128 MiB decoder window.

    The enclosing caller must enforce an external process timeout, actual
    read-only mount confinement and authenticated provider accounting.
    No EOF probe or seek: an exact regular-file length is checked at entry
    and exit. A partial prefix digest is not a full archive seal.
    """
    def __init__(self,raw,size,check):
        self.raw=raw;self.size=size;self.check=check
        self.before=os.fstat(raw.fileno())
        if not stat.S_ISREG(self.before.st_mode) or self.before.st_size!=size or raw.tell()!=0:
            raise ValueError('compressed input identity or offset differs')
        self.count=self.decoded=0;self.digest=hashlib.sha256()
        self.lib=library();self.ctx=self.lib.ZSTD_createDCtx()
        if not self.ctx:raise MemoryError('zstd context allocation failed')
        try:self.checked(self.lib.ZSTD_DCtx_setParameter(self.ctx,100,27)) # ZSTD_d_windowLogMax
        except BaseException:self.close();raise
        self.input=In(None,0,0);self.buffer=None;self.ret=None

    def checked(self,value):
        if self.lib.ZSTD_isError(value):raise ValueError('zstd integrity or window failure')
        return value

    def close(self):
        if self.ctx:
            self.lib.ZSTD_freeDCtx(self.ctx);self.ctx=None

    def stable(self):
        now=os.fstat(self.raw.fileno())
        def identity(s):return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if identity(now)!=identity(self.before) or self.raw.tell()!=self.count:
            raise ValueError('compressed input changed during scan')

    def read(self,n):
        if type(n) is not int or not 0<n<=CHUNK:raise ValueError('unbounded decoder read')
        out=bytearray()
        while len(out)<n:
            self.check()
            if self.input.pos==self.input.size:
                if self.count==self.size and self.ret==0:break
                if self.count<self.size:
                    want=min(CHUNK,self.size-self.count)
                    data=self.raw.read(want)
                    if not isinstance(data,bytes) or not 0<len(data)<=want:raise ValueError('truncated compressed input')
                    self.count+=len(data);self.digest.update(data)
                    self.buffer=C.create_string_buffer(data,len(data))
                    self.input=In(C.cast(self.buffer,C.c_void_p),len(data),0)
                    self.check()
                else:self.input=In(None,0,0)
            buf=C.create_string_buffer(n-len(out));ob=Out(C.cast(buf,C.c_void_p),len(buf),0)
            prev=self.input.pos
            self.ret=self.checked(self.lib.ZSTD_decompressStream(self.ctx,C.byref(ob),C.byref(self.input)))
            out.extend(buf.raw[:ob.pos]);self.decoded+=ob.pos
            self.check()
            if self.input.pos==prev and not ob.pos:
                if self.ret==0 and self.count==self.size and self.input.pos==self.input.size:break
                raise ValueError('truncated or stalled zstd stream')
        return bytes(out)
