"""Валидация лимитов медиа (SPEC §2.5, Этап 3). ЧИСТЫЕ функции — без сети и БД.

Почему сигнатуры, а не только размер: мини-апп принимает файлы из галереи, и
обычный пользователь может прислать .heic с переименованным расширением или
битый mp4. Смотрим НАСТОЯЩИЕ первые байты — по ним отсечь мусор до загрузки
в мессенджер (загрузка в TG/MAX платная по времени, и битое потом «протухает»
в карточке товара).

Функции принимают ИЛИ полные bytes, ИЛИ (size:int, head:bytes) — второе позволяет
тестировать «файл в 11 МБ», не выделяя 11 МБ, и пригодится прокси, где мы
читаем только заголовок файла.

Возврат: None — всё ок; иначе — русская строка-ошибка (НЕ исключение:
хендлер поднимает MediaUploadError сам, здесь только вердикт).
"""
from __future__ import annotations

from typing import Optional, Union

# Лимиты из задания/SPEC: фото ≤10 МБ, видео ≤50 МБ.
# Видео ограничивает сам Telegram Bot API на приём (send_video — ≤50 МБ), а НЕ
# getFile: видео в мини-аппе отдаётся временной ссылкой (SPEC §5 п.4), поэтому
# «узкое горло getFile ≤20 МБ» к видео неприменимо. MAX тоже принимает ≤50 МБ.
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_VIDEO_BYTES = 50 * 1024 * 1024

# Потолок тела одного HTTP-запроса (multipart-загрузка). aiohttp по умолчанию
# режет тело на 1 МиБ — явно поднимаем под самый крупный файл (видео) + запас на
# границы multipart. Применяется в create_app как web.Application(client_max_size).
MAX_REQUEST_BODY_BYTES = MAX_VIDEO_BYTES + (2 * 1024 * 1024)

_MIB = 1024 * 1024

# Сколько байт заголовка достаточно для всех сигнатур ниже.
HEAD_NEEDED = 12

# Сигнатуры фото.
_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# HEIC/HEIF: 'ftyp' на смещении 4 + бренд among these.
_HEIC_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevm", b"mif1", b"msf1")
# Видео mp4/h264: 'ftyp' на смещении 4 + бренд контейнера (эвристика по brand).
# MOV с iPhone — это тот же ISO-BMFF-контейнер с брендом "qt  " (QuickTime).
# MAX принимает MP4/MOV/MKV/WEBM и сам перекодирует в mp4; разрешаем и MOV,
# чтобы владелице не приходилось конвертировать видео с iPhone.
_MP4_BRANDS = (b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"avc1", b"mp41",
               b"mp42", b"mp4v", b"dash", b"M4V ", b"M4A ", b"free", b"qt  ")
_MOV_BRANDS = (b"qt  ",)


def _split_input(
    data: Union[bytes, bytearray, int, None],
    filename: str,
    size: Optional[int],
    head: Optional[bytes],
) -> tuple[int, bytes, str]:
    """Приводить два режима входа к одному виду (size, head, filename).

    Режим 1: data=bytes (size берём из len, head — из начала).
    Режим 2: data=int или None + head=bytes (для тестов/прокси без полного буфера).
    """
    fname = filename or ""
    if isinstance(data, (bytes, bytearray)):
        buf = bytes(data)
        return len(buf), buf[:HEAD_NEEDED], fname
    # режим (size, head)
    if isinstance(data, int):
        resolved_size = data
    elif size is not None:
        resolved_size = int(size)
    else:
        raise TypeError("нужно передать bytes ИЛИ size:int")
    head_bytes = bytes(head or b"")
    return resolved_size, head_bytes[:HEAD_NEEDED], fname


def _looks_jpeg(head: bytes) -> bool:
    return head[:3] == _JPEG_MAGIC


def _looks_png(head: bytes) -> bool:
    return head[:8] == _PNG_MAGIC


def _looks_webp(head: bytes) -> bool:
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def _ftyp_brand(head: bytes) -> Optional[bytes]:
    """Бренд из ftyp-бокса (смещение 4..8 = 'ftyp', 8..12 = major brand)."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return head[8:12]
    return None


def _looks_heic(head: bytes) -> bool:
    brand = _ftyp_brand(head)
    return brand in _HEIC_BRANDS


def _looks_mp4(head: bytes) -> bool:
    """mp4/h264 по сигнатуре: ftyp-бокс + бренд контейнера (эвристика)."""
    brand = _ftyp_brand(head)
    return brand in _MP4_BRANDS


def validate_photo(
    data: Union[bytes, bytearray, int, None] = None,
    filename: str = "",
    *,
    size: Optional[int] = None,
    head: Optional[bytes] = None,
) -> Optional[str]:
    """Вердикт для фото. None — ок, иначе русская строка-ошибка."""
    real_size, h, fname = _split_input(data, filename, size, head)
    if real_size <= 0:
        return "Файл пустой"
    if real_size > MAX_PHOTO_BYTES:
        mb = real_size / _MIB
        cap = MAX_PHOTO_BYTES // _MIB
        return f"Фото слишком большое: {mb:.1f} МБ, максимум {cap} МБ"
    if not (_looks_jpeg(h) or _looks_png(h) or _looks_webp(h) or _looks_heic(h)):
        hint = f" «{fname}»" if fname else ""
        return (
            f"Файл{hint} не похож на фото: поддерживаются JPEG, PNG, WEBP и HEIC"
        )
    return None


def validate_video(
    data: Union[bytes, bytearray, int, None] = None,
    filename: str = "",
    *,
    size: Optional[int] = None,
    head: Optional[bytes] = None,
) -> Optional[str]:
    """Вердикт для видео. None — ок, иначе русская строка-ошибка.

    mp4/h264 проверяем эвристически: ftyp-бокс в первых байтах + бренд из
    списка контейнеров (isom/mp42/avc1…). Полноценный разбор h264-потока здесь
    избыточен: его всё равно делает мессенджер при отправке.
    """
    real_size, h, fname = _split_input(data, filename, size, head)
    if real_size <= 0:
        return "Файл пустой"
    if real_size > MAX_VIDEO_BYTES:
        mb = real_size / _MIB
        cap = MAX_VIDEO_BYTES // _MIB
        return f"Видео слишком большое: {mb:.1f} МБ, максимум {cap} МБ"
    if not _looks_mp4(h):
        hint = f" «{fname}»" if fname else ""
        return (
            f"Файл{hint} не похож на видео mp4 (h264): запись идёт с телефона "
            "обычно в mp4/mov — попробуйте пересохранить"
        )
    return None


# ------------------------------------------------------------------ content-type
def detect_content_type(data: Union[bytes, bytearray]) -> str:
    """MIME по сигнатуре байт — прокси отдаёт его в Response, чтобы браузер
    показал картинку, а не скачал как .bin."""
    head = bytes(data)[:HEAD_NEEDED]
    if _looks_jpeg(head):
        return "image/jpeg"
    if _looks_png(head):
        return "image/png"
    if _looks_webp(head):
        return "image/webp"
    if _looks_heic(head):
        return "image/heic"
    if _ftyp_brand(head) in _MOV_BRANDS:
        return "video/quicktime"
    if _looks_mp4(head):
        return "video/mp4"
    return "application/octet-stream"
