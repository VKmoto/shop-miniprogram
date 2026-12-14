"""Лимиты медиа (shop.media.limits) — чистые, без сети и БД.

Проверяем оба входа (bytes и size+head), сигнатуры jpeg/png/webp/heic и mp4,
а также отсечение по размеру 10 МБ / 50 МБ.
"""
from __future__ import annotations

from shop.media import limits
from shop.media.limits import (
    MAX_PHOTO_BYTES,
    MAX_VIDEO_BYTES,
    detect_content_type,
    validate_photo,
    validate_video,
)

# --- заготовки сигнатур -------------------------------------------------
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
WEBP = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"\x00" * 40
HEIC = b"\x00\x00\x00\x20" + b"ftyp" + b"heic" + b"\x00" * 40
MP4 = b"\x00\x00\x00\x20" + b"ftyp" + b"mp42" + b"\x00" * 40
MP4_ISOM = b"\x00\x00\x00\x20" + b"ftyp" + b"isom" + b"\x00" * 40
MP4_AVC1 = b"\x00\x00\x00\x20" + b"ftyp" + b"avc1" + b"\x00" * 40
MOV = b"\x00\x00\x00\x20" + b"ftyp" + b"qt  " + b"\x00" * 40

GIF = b"GIF89a" + b"\x00" * 40          # не входит в разрешённые фото-форматы
AVI = b"RIFF" + b"\x00\x00\x00\x00" + b"AVI " + b"\x00" * 40


# ---------------------------- фото: валидные ----------------------------

def test_photo_valid_jpeg_bytes():
    assert validate_photo(JPEG, "miod.jpg") is None


def test_photo_valid_png_bytes():
    assert validate_photo(PNG, "trava.png") is None


def test_photo_valid_webp_bytes():
    assert validate_photo(WEBP, "pastila.webp") is None


def test_photo_valid_heic_bytes():
    assert validate_photo(HEIC, "IMG_0001.heic") is None


def test_photo_valid_via_size_head():
    # вход (size:int, head:bytes) — без большого буфера
    assert validate_photo(len(JPEG), "x.jpg", head=JPEG) is None
    assert validate_photo(size=1234, head=PNG) is None


# ---------------------------- фото: невалидные --------------------------

def test_photo_rejects_gif():
    err = validate_photo(GIF, "anim.gif")
    assert err is not None and "не похож на фото" in err


def test_photo_rejects_random_bytes():
    err = validate_photo(b"hello world", "readme.txt")
    assert err is not None and "не похож на фото" in err


def test_photo_rejects_empty():
    assert "пустой" in validate_photo(b"", "a.jpg")


def test_photo_rejects_oversize_by_bytes():
    big = JPEG + b"\x00" * MAX_PHOTO_BYTES  # заведомо > 10 МБ
    err = validate_photo(big, "big.jpg")
    assert err is not None and "слишком большое" in err and "10 МБ" in err


def test_photo_rejects_oversize_by_size_head():
    # «файл» в 11 МБ без реального буфера: только размер + заголовок
    err = validate_photo(MAX_PHOTO_BYTES + 1, "big.jpg", head=JPEG)
    assert err is not None and "слишком большое" in err


def test_photo_boundary_exactly_10mb_ok():
    assert validate_photo(size=MAX_PHOTO_BYTES, head=JPEG) is None


# ---------------------------- видео: валидные ---------------------------

def test_video_valid_mp4():
    assert validate_video(MP4, "video.mp4") is None


def test_video_valid_brands_isom_avc1():
    assert validate_video(MP4_ISOM, "a.mp4") is None
    assert validate_video(MP4_AVC1, "b.mp4") is None


def test_video_valid_via_size_head():
    assert validate_video(size=1024, head=MP4) is None


# ---------------------------- видео: невалидные -------------------------

def test_video_rejects_avi():
    err = validate_video(AVI, "clip.avi")
    assert err is not None and "не похож на видео" in err


def test_video_rejects_jpeg_as_video():
    # jpeg с расширением .mp4 — обман по сигнатуре виден сразу
    assert validate_video(JPEG, "fake.mp4") is not None


def test_video_rejects_empty():
    assert "пустой" in validate_video(b"", "a.mp4")


def test_video_rejects_oversize():
    err = validate_video(size=MAX_VIDEO_BYTES + 1, head=MP4)
    assert err is not None and "слишком большое" in err and "50 МБ" in err


def test_video_boundary_exactly_50mb_ok():
    assert validate_video(size=MAX_VIDEO_BYTES, head=MP4) is None


def test_video_21mb_now_ok():
    # Раньше 21 МБ отбивался лимитом 20 МБ; теперь проходит (лимит 50 МБ).
    assert validate_video(size=21 * 1024 * 1024, head=MP4) is None


def test_video_mov_from_iphone_accepted():
    """MOV с iPhone — QuickTime-бренд «qt  »: MAX его принимает и перекодирует."""
    mov = b"\x00\x00\x00\x20" + b"ftyp" + b"qt  " + b"\x00" * 40
    assert validate_video(mov, "IMG_0001.MOV") is None


def test_video_ftyp_wrong_brand_rejected():
    # ftyp есть, но бренд — не видео-контейнер (mif1 — метаданные HEIF)
    weird = b"\x00\x00\x00\x20" + b"ftyp" + b"mif1" + b"\x00" * 40
    assert validate_video(weird, "old.mov") is not None


# ---------------------------- detect_content_type -----------------------

def test_detect_content_type():
    assert detect_content_type(JPEG) == "image/jpeg"
    assert detect_content_type(PNG) == "image/png"
    assert detect_content_type(MOV) == "video/quicktime"
    assert detect_content_type(WEBP) == "image/webp"
    assert detect_content_type(HEIC) == "image/heic"
    assert detect_content_type(MP4) == "video/mp4"
    assert detect_content_type(b"junkjunkjunk") == "application/octet-stream"


# ---------------------------- вход, которого нет ------------------------

def test_missing_input_raises_typeerror():
    import pytest
    with pytest.raises(TypeError):
        validate_photo(filename="x.jpg")   # ни bytes, ни size
