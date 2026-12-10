"""Приём файла частями: память вместо диска, проверка смещения и лимитов."""
from __future__ import annotations

import pytest

from shop.media import chunked


@pytest.fixture(autouse=True)
def _clean():
    chunked._buffers.clear()
    yield
    chunked._buffers.clear()


def test_start_append_finish():
    upload_id = chunked.start()
    assert chunked.append(upload_id, b"abc", offset=0) == 3
    assert chunked.append(upload_id, b"de", offset=3) == 5
    assert chunked.finish(upload_id) == b"abcde"
    # после завершения загрузки нет
    with pytest.raises(chunked.UploadError):
        chunked.finish(upload_id)


def test_offset_mismatch_rejected():
    upload_id = chunked.start()
    chunked.append(upload_id, b"abc", offset=0)
    with pytest.raises(chunked.UploadError):
        chunked.append(upload_id, b"x", offset=1)


def test_empty_chunk_and_unknown_id():
    upload_id = chunked.start()
    chunked.append(upload_id, b"", offset=0)
    with pytest.raises(chunked.UploadError):
        chunked.append("deadbeef", b"x")
    with pytest.raises(chunked.UploadError):
        chunked.append("../../etc/passwd", b"x")


def test_total_limit(monkeypatch):
    monkeypatch.setattr(chunked, "MAX_TOTAL_BYTES", 10)
    upload_id = chunked.start()
    chunked.append(upload_id, b"12345", offset=0)
    with pytest.raises(chunked.UploadError):
        chunked.append(upload_id, b"123456", offset=5)


def test_concurrent_limit_drops_oldest(monkeypatch):
    monkeypatch.setattr(chunked, "MAX_CONCURRENT", 2)
    first = chunked.start()
    chunked.start()
    chunked.start()
    assert chunked.pending() == 2
    with pytest.raises(chunked.UploadError):
        chunked.append(first, b"x")


def test_discard_frees_memory():
    upload_id = chunked.start()
    chunked.discard(upload_id)
    assert chunked.pending() == 0
