"""Bound a checkpoint byte stream before publication; local filesystem only.

The compiler must not have access to the destination. A caller must account
for every retained generation and other workspace storage before using this.
A successful local receipt is not proof of a Modal volume commit or restore.
"""
import hashlib
import os
import sys
from pathlib import Path


def write_bounded(source, destination, byte_limit):
    if type(byte_limit) is not int or byte_limit <= 0:
        raise ValueError("invalid byte limit")
    destination = Path(destination)
    total = 0
    digest = hashlib.sha256()
    # Exclusive create: never truncate an existing or previous generation.
    with destination.open("xb") as output:
        try:
            while True:
                block = source.read(min(1024 * 1024, byte_limit - total + 1))
                if not block:
                    break
                if len(block) > byte_limit - total:
                    raise ValueError("checkpoint exceeds reserved bytes")
                if output.write(block) != len(block):
                    raise OSError("short checkpoint write")
                total += len(block)
                digest.update(block)
            if total == 0:
                raise ValueError("empty checkpoint")
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            output.close()
            destination.unlink()
            raise
    return total, digest.hexdigest()


def selftest():
    import io
    import tempfile
    with tempfile.TemporaryDirectory() as directory:
        p = Path(directory) / "candidate.partial"
        old = Path(directory) / "previous.tar"
        old.write_bytes(b"previous")
        assert write_bounded(io.BytesIO(b"abcd"), p, 4) == (4, hashlib.sha256(b"abcd").hexdigest())
        assert p.read_bytes() == b"abcd"
        try:
            write_bounded(io.BytesIO(b"x"), p, 1)
        except FileExistsError:
            pass
        else:
            raise AssertionError("overwrote previous file")
        assert p.read_bytes() == b"abcd"
        p.unlink()
        for data, limit in ((b"abcde", 4), (b"", 4), (b"abc", 0), (b"abc", -1)):
            try:
                write_bounded(io.BytesIO(data), p, limit)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid checkpoint accepted")
            assert not p.exists()
        class BrokenStream:
            calls = 0
            def read(self, size):
                self.calls += 1
                if self.calls == 1:
                    return b"a"
                raise OSError("interrupted")
        try:
            write_bounded(BrokenStream(), p, 4)
        except OSError:
            pass
        else:
            raise AssertionError("interrupted stream accepted")
        assert not p.exists() and old.read_bytes() == b"previous"
    print("PASS: 7 local bounded checkpoint cases")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        raise SystemExit("local test only; no checkpoint publication authorized")
