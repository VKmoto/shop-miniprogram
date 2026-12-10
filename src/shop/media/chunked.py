"""Приём крупных файлов кусками — целиком в памяти, без файлов на диске.

Зачем куски: входной прокси Amvera не пропускает тело больше ~10 МБ (проверено:
8 МБ проходит, 12 МБ → 413), а видео бывает до 50 МБ.

Файл НЕ сохраняется на сервере: куски складываются в память процесса и сразу
после сборки уходят в мессенджер, после чего буфер удаляется.
"""
from __future__ import annotations

import uuid
from typing import Optional

# Кусок меньше лимита прокси с запасом на заголовки.
CHUNK_BYTES = 2 * 1024 * 1024
# Потолок сборки: 50 МБ + запас.
MAX_TOTAL_BYTES = 60 * 1024 * 1024
# Больше двух одновременных загрузок держать в памяти не готовы.
MAX_CONCURRENT = 4

_buffers: dict[str, bytearray] = {}


class UploadError(ValueError):
    """Понятная ошибка приёма файла."""


def start() -> str:
    """Начать загрузку: идентификатор, по которому шлём куски."""
    if len(_buffers) >= MAX_CONCURRENT:
        # старейшую недоделанную загрузку выбрасываем, чтобы не копить память
        _buffers.pop(next(iter(_buffers)))
    upload_id = uuid.uuid4().hex
    _buffers[upload_id] = bytearray()
    return upload_id


def _buffer(upload_id: str) -> bytearray:
    if not upload_id or any(c not in "0123456789abcdef" for c in upload_id):
        raise UploadError("некорректный идентификатор загрузки")
    buf = _buffers.get(upload_id)
    if buf is None:
        raise UploadError("загрузка не найдена или уже завершена")
    return buf


def append(upload_id: str, data: bytes, offset: Optional[int] = None) -> int:
    """Дописать кусок; вернуть новый размер. offset защищает от «дырок»."""
    buf = _buffer(upload_id)
    if offset is not None and offset != len(buf):
        raise UploadError(
            f"ожидалось {len(buf)} байт, получено смещение {offset} — повторите кусок"
        )
    if len(buf) + len(data) > MAX_TOTAL_BYTES:
        raise UploadError("файл больше 50 МБ — уменьшите ролик")
    buf.extend(data)
    return len(buf)


def finish(upload_id: str) -> bytes:
    """Забрать собранные байты и освободить память."""
    buf = _buffer(upload_id)
    data = bytes(buf)
    _buffers.pop(upload_id, None)
    if len(data) > MAX_TOTAL_BYTES:
        raise UploadError("файл больше 50 МБ — уменьшите ролик")
    return data


def discard(upload_id: str) -> None:
    _buffers.pop(upload_id, None)


def pending() -> int:
    """Сколько загрузок сейчас в памяти (для диагностики)."""
    return len(_buffers)
