"""Контракт адаптеров мессенджеров (SPEC §4).

Хендлеры и сервисы знают ТОЛЬКО эти типы и методы — ни aiogram, ни MAX API.
Проверка «домен не знает о мессенджерах» держится здесь: импорт aiogram/aiohttp
есть только в telegram.py / max.py.

Кнопки (ButtonSpec) — единый язык, адаптеры translate-ют его:
  callback        → tg: callback_data / max: type=callback (payload — JSON-строка)
  link            → tg: url / max: type=link
  web_app         → tg: web_app / max: type=open_app (deep link mini-app)
  request_contact → tg: request_contact / max: type=request_contact
  clipboard       → tg: copy_text / max: type=clipboard (копирует текст в буфер)
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal, Optional, Protocol, runtime_checkable

ButtonKind = Literal["callback", "link", "web_app", "request_contact", "clipboard"]

# Лимиты MAX: ≤7 кнопок в ряду (для link/open_app/request_* — ≤3), рядов ≤30.
MAX_BUTTONS_PER_ROW = 7
MAX_INTERACTIVE_PER_ROW = 3
MAX_ROWS = 30
# Telegram: callback_data ≤ 64 байт UTF-8.
TG_CALLBACK_MAX_BYTES = 64


class ButtonError(ValueError):
    """Кнопка не проходит лимиты мессенджеров — чинится на этапе сборки UI."""


@dataclass(frozen=True)
class ButtonSpec:
    kind: ButtonKind
    text: str
    payload: dict = field(default_factory=dict)   # для callback
    url: str = ""                                  # для link
    app_path: str = ""                             # для web_app/open_app
    copy_text: str = ""                            # для clipboard

    def callback_data(self) -> str:
        """Компактный callback_data для TG с проверкой лимита 64 байта."""
        data = json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))
        if len(data.encode("utf-8")) > TG_CALLBACK_MAX_BYTES:
            raise ButtonError(
                f"callback_data {len(data.encode('utf-8'))} байт > {TG_CALLBACK_MAX_BYTES}: {data}"
            )
        return data

    def callback_payload_str(self) -> str:
        """payload строкой для MAX (там лимит мягче, JSON-строка как есть)."""
        return json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))


def validate_rows(rows: list[list[ButtonSpec]]) -> None:
    if len(rows) > MAX_ROWS:
        raise ButtonError(f"слишком много рядов: {len(rows)} > {MAX_ROWS}")
    for row in rows:
        if not row:
            raise ButtonError("пустой ряд кнопок")
        if len(row) > MAX_BUTTONS_PER_ROW:
            raise ButtonError(f"кнопок в ряду {len(row)} > {MAX_BUTTONS_PER_ROW}")
        interactive = [b for b in row if b.kind != "callback"]
        if len(interactive) > MAX_INTERACTIVE_PER_ROW:
            raise ButtonError(
                f"интерактивных (link/web_app/request_contact/clipboard) в ряду "
                f"{len(interactive)} > {MAX_INTERACTIVE_PER_ROW}"
            )


# Единый вид входящего события после нормализации адаптером.
@dataclass(frozen=True)
class NormalizedUpdate:
    kind: Literal["message", "callback", "started"]
    platform: str
    chat_id: str
    user_id: str
    text: str = ""
    data: dict = field(default_factory=dict)   # payload callback'а
    callback_id: Optional[str] = None
    message_id: Optional[str] = None
    is_owner: bool = False


@dataclass(frozen=True)
class MediaRef:
    """Ссылка на медиа, которую храним в БД (фото/видео живут в мессенджерах).

    messenger_mid — id сообщения мессенджера, где опубликовано медиа. Нужен MAX:
    свежая ссылка на фото берётся через GET /messages по message_id (эндпоинт
    GET /videos/{token} принимает ТОЛЬКО видео-токены). У Telegram не используется.
    """
    kind: Literal["photo", "video"]
    tg_file_id: Optional[str] = None
    max_token: Optional[str] = None
    messenger_mid: Optional[str] = None
    # Превью видео, которое мессенджер сделал сам (Telegram отдаёт thumbnail).
    # Хранится отдельной строкой-постером, чтобы в списках был первый кадр.
    poster_tg_file_id: Optional[str] = None


@runtime_checkable
class MessengerAdapter(Protocol):
    platform: str

    # --- исходящие ---
    async def send_text(
        self, chat_id: str, text: str, buttons: Optional[list[list[ButtonSpec]]] = None
    ) -> str: ...

    async def edit_text(
        self, chat_id: str, message_id: str, text: str,
        buttons: Optional[list[list[ButtonSpec]]] = None,
    ) -> bool: ...

    async def send_media(
        self, chat_id: str, media: MediaRef, caption: str = "",
        buttons: Optional[list[list[ButtonSpec]]] = None,
    ) -> str: ...

    async def send_media_group(
        self, chat_id: str, media: list[MediaRef], caption: str = "",
    ) -> str: ...

    async def upload_media(
        self, data: bytes, filename: str, kind: str, owner_chat_id: str
    ) -> MediaRef: ...

    async def send_document(
        self, chat_id: str, filename: str, data: bytes, caption: str = ""
    ) -> bool:
        """Отправить файл (например выгрузку остатков) в чат/диалог."""
        ...

    async def answer_callback(
        self, callback_id: str, text: Optional[str] = None,
        notification: Optional[str] = None,
        buttons: Optional[list[list[ButtonSpec]]] = None,
    ) -> bool: ...

    async def pin(self, chat_id: str, message_id: str) -> bool: ...
    async def unpin(self, chat_id: str) -> bool: ...

    # --- входящие / служебное ---
    def normalize_update(self, raw: dict) -> Optional[NormalizedUpdate]: ...

    async def register_webhook(self, url: str, secret: str) -> bool: ...
    async def delete_webhook(self) -> bool: ...
    async def get_me(self) -> tuple[str, str]: ...   # (id, username)

    def profile_link(self, username: str) -> str: ...
