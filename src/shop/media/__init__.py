"""Медиа-конвейер (Этап 3): загрузка, прокси и лимиты фото/видео.

Медиа живёт в мессенджерах (Telegram/MAX), в БД — только идентификаторы
(tg_file_id / max_token). Здесь три слоя, каждый тестируется без сети и БД:

- limits  — чистые валидаторы (размер + сигнатуры mp4/h264 и jpeg/png/webp/heic);
- upload  — байты → адаптер.upload_media → MediaRef → строка ProductMedia;
- proxy   — GET /media/{id}: план источника + выгрузка свежих байт/ссылки.

Никакой реальной сети в этих модулях на уровне чистых функций: сетевые helpers
(fetch_tg_bytes / fetch_max_url) изолированы и подменяются фейком в тестах.
"""
from __future__ import annotations

from shop.media.limits import (
    MAX_PHOTO_BYTES,
    MAX_REQUEST_BODY_BYTES,
    MAX_VIDEO_BYTES,
    detect_content_type,
    validate_photo,
    validate_video,
)
from shop.media.upload import (
    MediaUploadError,
    delete_media,
    mark_broken,
    replace_media,
    save_product_media,
    upload_chat_photo,
)
from shop.media.proxy import (
    RedirectInfo,
    fetch_chat_photo,
    fetch_media_bytes,
    plan_source,
)

__all__ = [
    "MAX_PHOTO_BYTES",
    "MAX_REQUEST_BODY_BYTES",
    "MAX_VIDEO_BYTES",
    "detect_content_type",
    "validate_photo",
    "validate_video",
    "MediaUploadError",
    "save_product_media",
    "replace_media",
    "delete_media",
    "mark_broken",
    "upload_chat_photo",
    "RedirectInfo",
    "fetch_media_bytes",
    "fetch_chat_photo",
    "plan_source",
]
