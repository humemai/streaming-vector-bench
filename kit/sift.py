"""Convert the BIGANN SIFT 10M prefix and 10K public queries to the driver's float32 files."""

import argparse
import hashlib
import os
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
        if digest.hexdigest() != expected or dest.stat().st_size != 8 + rows * DIM * 4:
            sys.exit(f"{source}: SHA256 or converted size mismatch")
    print(f"{source.name}: {rows} rows of {DIM}, SHA256 {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "queries", "directory"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    pool = args.directory / "sift_base_prefix10M.bin"
    queries = args.directory / "sift_query.bin"
    for dest in (pool, queries):
        if dest.exists() or dest.is_symlink():
            sys.exit(f"{dest} already exists")
    # Expose only complete, verified files. A hard link also refuses a concurrent writer's output.
    with tempfile.TemporaryDirectory(dir=args.directory) as tmp:
        staged = Path(tmp)
        convert(args.queries, staged / queries.name, QUERIES)
        convert(args.base, staged / pool.name, BASE)
        original = (staged / queries.name).stat()
        try:
            queries.hardlink_to(staged / queries.name)
            try:
                pool.hardlink_to(staged / pool.name)
            except OSError:
                # A concurrent writer may already have removed, replaced, or edited the query file.
                if os.path.lexists(queries):
                    current = queries.lstat()
                    if (
                        os.path.samestat(original, current)
                        and original.st_size == current.st_size
                        and original.st_mtime_ns == current.st_mtime_ns
                    ):
                        queries.unlink()
                raise
        except FileExistsError as exc:
            sys.exit(f"output already exists: {exc}")
        except OSError as exc:
            sys.exit(f"cannot install the files in {args.directory}; use a filesystem with hard links: {exc}")


if __name__ == "__main__":
    main()
