"""Run after make with uv run --no-project python adapters/scann/smoke_direct.py."""

import ctypes as ct
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory

LIB = ct.CDLL(str(Path(__file__).resolve().parent / "build/libbk_scann.so"))
LIB.bk_last_error.restype = ct.c_char_p
DIM = 8
ROWS = 1024


def check(rc, handle=None):
    assert rc == 0, LIB.bk_last_error(handle)


def stats(handle, bits, live):
    buf = ct.create_string_buffer(1024)
    check(LIB.bk_stats(handle, buf, ct.c_size_t(len(buf)), None), handle)
    result = json.loads(buf.value)
    assert result["reorder"] == "none"
    assert result["reorder_candidates"] == result["retrains"] == 0
    assert result["partitions"] == (0 if bits == 16 else ROWS // 200)
    assert result["code_bits"] == bits
    assert result["live"] == live
    assert result["bytes_held"] == live * DIM * bits // 8


def search(handle, query):
    ids = (ct.c_uint64 * 10)()
    distances = (ct.c_float * 10)()
    count = ct.c_uint32()
    check(LIB.bk_search(handle, query, 10, ct.c_double(5000), ids, distances, ct.byref(count)), handle)
    assert count.value == 10 and len(set(ids)) == 10
    assert list(distances) == sorted(distances)
    return list(zip(ids, distances))


def exercise(metric, bits, integer=False):
    params = json.dumps({"reorder": "none", "code_bits": bits}).encode()
    handle = ct.c_void_p()
    check(LIB.bk_open(DIM, metric, params, 2, ct.byref(handle)))
    rng = random.Random(42)
    ids = (ct.c_uint64 * ROWS)(*range(ROWS))
    data = (ct.c_float * (ROWS * DIM))(*(rng.randrange(128) if integer else rng.gauss(0, 1) for _ in range(ROWS * DIM)))
    check(LIB.bk_build(handle, ct.c_uint64(ROWS), ids, data), handle)
    stats(handle, bits, ROWS)
    query = (ct.c_float * DIM)(*data[:DIM])
    first = search(handle, query)
    assert first[0][0] == 0
    if bits == 8 and not integer:
        # A direct AH score should differ from exact float32 on at least one query.
        assert any(search(handle, (ct.c_float * DIM)(*data[i : i + DIM]))[0][1] != 0 for i in range(0, 8 * DIM, DIM))
    check(LIB.bk_remove(handle, ct.c_uint64(0)), handle)
    assert 0 not in dict(search(handle, query))
    check(LIB.bk_add(handle, ct.c_uint64(ROWS), query), handle)
    assert search(handle, query)[0][0] == ROWS
    check(LIB.bk_update(handle, ct.c_uint64(ROWS), (ct.c_float * DIM)(*(-x for x in query))), handle)
    assert ROWS not in dict(search(handle, query))
    stats(handle, bits, ROWS)
    before = search(handle, query)
    with TemporaryDirectory() as tmp:
        target = bytes(Path(tmp) / "index")
        check(LIB.bk_save(handle, target), handle)
        check(LIB.bk_close(handle))
        assert not (Path(tmp) / "index" / "dataset.npy").exists() or bits == 32
        assert LIB.bk_load(target, DIM, metric, b"{}", 2, ct.byref(ct.c_void_p())) < 0
        check(LIB.bk_load(target, DIM, metric, params, 2, ct.byref(handle)))
        stats(handle, bits, ROWS)
        assert search(handle, query) == before
        check(LIB.bk_remove(handle, ct.c_uint64(before[0][0])), handle)
        stats(handle, bits, ROWS - 1)
        check(LIB.bk_close(handle))


if __name__ == "__main__":
    for invalid in (
        b'{"reorder":"none","reorder_k":10}',
        b'{"reorder":"none","incremental":"online"}',
        b'{"reorder":"none","code_bits":16,"leaves":4}',
    ):
        assert LIB.bk_open(DIM, 0, invalid, 2, ct.byref(ct.c_void_p())) < 0
    for metric in (0, 1):
        for bits in (8, 16, 32):
            exercise(metric, bits)
    exercise(0, 8, integer=True)
