"""Convert the BIGANN SIFT 10M prefix and 10K public queries to the driver's float32 files."""

import argparse
import contextlib
import hashlib
import os
import signal
import struct
import sys
import tempfile
from array import array
from pathlib import Path

DIM = 128
# SHA256 of the original bytes, including the header. The base prefix retains the 1B header.
BASE = (1_000_000_000, 10_000_000, "24f9c72cb7cf4cb388a2e6e2eeb939f671739be16e84edc9b3b52813063c918f")
QUERIES = (10_000, 10_000, "eca755831fc9a8004e14886df48b81109a8ed3bfc6b632509c93c0460a30d552")


def convert(source, dest, spec):
    declared, rows, expected = spec
    size = 8 + rows * DIM
    with source.open("rb") as src:
        head = src.read(8)
        if head != struct.pack("<II", declared, DIM) or source.stat().st_size != size:
            sys.exit(f"{source}: expected header ({declared}, {DIM}) and exactly {rows} uint8 rows")
        digest = hashlib.sha256(head)
        with dest.open("xb") as out:
            out.write(struct.pack("<II", rows, DIM))
            while block := src.read(1 << 20):
                digest.update(block)
                values = array("f", iter(block))
                if sys.byteorder != "little":
                    values.byteswap()
                values.tofile(out)
            out.flush()
            os.fsync(out.fileno())
        if digest.hexdigest() != expected or dest.stat().st_size != 8 + rows * DIM * 4:
            sys.exit(f"{source}: SHA256 or converted size mismatch")
    print(f"{source.name}: {rows} rows of {DIM}, SHA256 {expected}")


@contextlib.contextmanager
def staging(directory):
    global stopping
    with tempfile.TemporaryDirectory(dir=directory, prefix=".sift-stage-") as tmp:
        try:
            yield tmp
        finally:
            # The CLI exits after this one conversion. Do not interrupt rmtree.
            stopping = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "queries", "directory"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    pool = args.directory / "sift_base_prefix10M.bin"
    queries = args.directory / "sift_query.bin"
    if pool.exists() or pool.is_symlink():
        sys.exit(f"{pool} already exists")
    # Only complete, verified files get linked. A retry can reuse a matching query file
    # after interruption between links. Never unlink a path another writer could replace.
    with staging(args.directory) as tmp:
        staged = Path(tmp)
        staged_queries = staged / queries.name
        convert(args.queries, staged_queries, QUERIES)
        resume = queries.exists() or queries.is_symlink()
        convert(args.base, staged / pool.name, BASE)
        if resume:
            if queries.is_symlink() or not queries.is_file():
                sys.exit(f"{queries} must be a regular file to resume")
            expected = staged_queries.read_bytes()
            with queries.open("rb") as current:
                if current.read(len(expected) + 1) != expected:
                    sys.exit(f"{queries} differs from the verified queries")
        try:
            if not resume:
                queries.hardlink_to(staged_queries)
            pool.hardlink_to(staged / pool.name)
        except FileExistsError as exc:
            sys.exit(f"output already exists: {exc}")
        except OSError as exc:
            sys.exit(f"cannot install the files in {args.directory}; use a filesystem with hard links: {exc}")

        fd = os.open(args.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


stopping = False


def interrupted(signum, _frame):
    # Let the temporary directory unwind on terminal hangup and ordinary termination.
    global stopping
    if not stopping:
        stopping = True
        raise SystemExit(128 + signum)


if __name__ == "__main__":
    for sig in (signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGHUP", None)):
        if sig is not None and signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, interrupted)
    main()
