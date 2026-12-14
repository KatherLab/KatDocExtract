from __future__ import annotations

import time

import pytest

from katdocextract.auth import check_key
from katdocextract.errors import ApiError
from katdocextract.filestore import FileStore
from katdocextract.signing import Signer


def test_signer_roundtrip_and_url_resolution() -> None:
    s = Signer(b"k")
    fid = "a" * 32
    exp = int(time.time()) + 60
    assert s.verify(fid, exp, s.sign(fid, exp))
    assert not s.verify(fid, exp + 1, s.sign(fid, exp))
    assert not s.verify("b" * 32, exp, s.sign(fid, exp))
    assert not s.verify(fid, exp, s.sign(fid, exp), now=exp + 1)
    for prefix in ("/v1", "", "/ocr", "/v1/ocr"):
        assert s.resolve_own_url(f"https://any-host{prefix}/files/{fid}/content?{s.query(fid, exp)}") == fid
    assert s.resolve_own_url(f"https://h/v1/files/{fid}/content") is None
    assert s.resolve_own_url(f"https://h/other/files/{fid}/content?{s.query(fid, exp)}") is None
    assert s.resolve_own_url(f"https://h/v1/files/{fid}/content/../x?{s.query(fid, exp)}") is None
    assert s.resolve_own_url(f"file:///v1/files/{fid}/content?{s.query(fid, exp)}") is None


def test_filestore_accounting() -> None:
    store = FileStore(ttl_s=60, max_total_bytes=10)
    a = store.put(b"12345", "a", "", "ocr")
    store.put(b"12345", "b", "", "ocr")
    with pytest.raises(ApiError) as exc:
        store.put(b"1", "c", "", "ocr")
    assert exc.value.status == 429
    assert store.delete(a.id) and not store.delete(a.id)
    assert (store.file_count, store.total_bytes) == (1, 5)
    store.put(b"12345", "c", "", "ocr")


def test_filestore_sweep() -> None:
    store = FileStore(ttl_s=60, max_total_bytes=100)
    f = store.put(b"x", "a", "", "ocr")
    store._files[f.id] = type(f)(**{**f.__dict__, "expires_at": time.time() - 1})
    assert store.sweep() == 1
    assert (store.file_count, store.total_bytes, store.expired_total) == (0, 0, 1)


def test_check_key() -> None:
    keys = frozenset({"alpha", "beta"})
    assert check_key("alpha", keys) and check_key("beta", keys)
    assert not check_key("alph", keys) and not check_key("", keys) and not check_key("alpha ", keys)
