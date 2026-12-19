"""Telegram-адаптер поверх aiogram 3 (SPEC §4).

Хендлеры этот файл не импортируют напрямую — только через MessengerAdapter.
aiogram и его типы живут ИСКЛЮЧИТЕЛЬНО здесь (проверка слоя).

Особенности Telegram, зашитые здесь:
- callback_data ≤ 64 байт (проверяется ButtonSpec.callback_data);
- вебхук: секрет — заголовок X-Telegram-Bot-Api-Secret-Token (url остаётся чистым,
  проверка на входе — в api/webhooks);
- локальная разработка в РФ: TELEGRAM_PROXY=socks5://127.0.0.1:1080 (ТСПУ блокирует
  api.telegram.org); на Amvera переменная пустая;
- медиа: file_id привязан к боту, хранится в product_media.tg_file_id.
"""
from __future__ import annotations

import json
import logging
from io import BytesIO
from typing import Optional

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    LinkPreviewOptions,
    WebAppInfo,
)

from shop.config import TELEGRAM_PROXY
from shop.tenant_runtime import (
    telegram_bot_token,
    telegram_owner_id,
    webhook_url as active_webhook_url,
)

logger = logging.getLogger("shop.tg")

# Telegram: в альбоме (sendMediaGroup) максимум 10 элементов.
TG_MEDIA_GROUP_LIMIT = 10
from shop.messengers.base import (
    ButtonSpec,
    MediaRef,
    MessengerAdapter,
    NormalizedUpdate,
    validate_rows,
)


def _markup(rows: list[list[ButtonSpec]], webhook_url: Optional[str] = None) -> InlineKeyboardMarkup:
    validate_rows(rows)
    base = (webhook_url or active_webhook_url()).rstrip("/")
    kb_rows: list[list[InlineKeyboardButton]] = []
    for row in rows:
        line: list[InlineKeyboardButton] = []
        for b in row:
            if b.kind == "callback":
                line.append(InlineKeyboardButton(text=b.text, callback_data=b.callback_data()))
            elif b.kind == "link":
                line.append(InlineKeyboardButton(text=b.text, url=b.url))
            elif b.kind == "web_app":
                url = b.url or f"{base}/app/{b.app_path.lstrip('/')}"
                line.append(InlineKeyboardButton(text=b.text, web_app=WebAppInfo(url=url)))
            elif b.kind == "request_contact":
                line.append(InlineKeyboardButton(text=b.text, request_contact=True))
            elif b.kind == "clipboard":
                # Кнопка «скопировать текст» придумана для MAX (вход с компьютера
                # нужен людям без Telegram). В Telegram её не используем: молча
                # пропускаем, чтобы не отправить клавиатуру с пустым рядом.
                continue
        kb_rows.append(line)
    return InlineKeyboardMarkup(inline_keyboard=kb_rows)


class TelegramAdapter:
    platform = "telegram"

    def __init__(self, token: Optional[str] = None, webhook_url: Optional[str] = None) -> None:
        session = AiohttpSession(proxy=TELEGRAM_PROXY) if TELEGRAM_PROXY else None
        self._webhook_url = (webhook_url or active_webhook_url()).rstrip("/")
        self.bot = Bot(token=token or telegram_bot_token(), session=session)

    async def close(self) -> None:
        await self.bot.session.close()

    # --- исходящие ---
    async def send_text(self, chat_id: str, text: str,
                        buttons: Optional[list[list[ButtonSpec]]] = None) -> str:
        msg = await self.bot.send_message(
            chat_id=int(chat_id), text=text,
            reply_markup=_markup(buttons, self._webhook_url) if buttons else None,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        return str(msg.message_id)

    async def edit_text(self, chat_id: str, message_id: str, text: str,
                        buttons: Optional[list[list[ButtonSpec]]] = None) -> bool:
        try:
            await self.bot.edit_message_text(
                chat_id=int(chat_id), message_id=int(message_id), text=text,
                reply_markup=_markup(buttons, self._webhook_url) if buttons else None,
            )
            return True
        except TelegramAPIError as exc:
            # «message is not modified» — нормальный кейс повторной отрисовки
            if "not modified" in str(exc).lower():
                return True
            return False

    async def send_media(self, chat_id: str, media: MediaRef, caption: str = "",
                         buttons: Optional[list[list[ButtonSpec]]] = None) -> str:
        kb = _markup(buttons, self._webhook_url) if buttons else None
        if media.kind == "photo" and media.tg_file_id:
            msg = await self.bot.send_photo(int(chat_id), photo=media.tg_file_id,
                                            caption=caption or None, reply_markup=kb)
        elif media.kind == "video" and media.tg_file_id:
            msg = await self.bot.send_video(int(chat_id), video=media.tg_file_id,
                                            caption=caption or None, reply_markup=kb)
        else:
            return ""
        return str(msg.message_id)

    async def send_media_group(self, chat_id: str, media: list[MediaRef],
                               caption: str = "") -> str:
        """Альбом: до 10 медиа одним сообщением, подпись на первом элементе.

        Telegram ограничивает альбом 10 элементами (InputMediaPhoto/InputMediaVideo);
        лишние обрезает вызывающий. Возвращает message_id первого элемента (альбом
        — одно сообщение, все элементы имеют одинаковый message_id).
        """
        items = []
        for i, m in enumerate(media[:TG_MEDIA_GROUP_LIMIT]):
            # caption задаём В КОНСТРУКТОРЕ: у aiogram 3 InputMedia* frozen
            # (immutable), присваивание .caption после создания падает с
            # "Instance is frozen". Подпись — на первом элементе альбома.
            cap = caption if (caption and i == 0) else None
            if m.kind == "photo" and m.tg_file_id:
                items.append(InputMediaPhoto(media=m.tg_file_id, caption=cap))
            elif m.kind == "video" and m.tg_file_id:
                items.append(InputMediaVideo(media=m.tg_file_id, caption=cap))
        if not items:
            return ""
        msgs = await self.bot.send_media_group(int(chat_id), items)
        return str(msgs[0].message_id) if msgs else ""

    async def send_document(self, chat_id: str, filename: str, data: bytes,
                            caption: str = "") -> bool:
        """Отправить файл владельцу (выгрузка остатков и подобное)."""
        try:
            await self.bot.send_document(
                int(chat_id),
                document=BufferedInputFile(data, filename=filename),
                caption=caption or None,
            )
            return True
        except TelegramAPIError as exc:
            logger.warning("TG: файл %s не отправлен: %s", filename, exc)
            return False

    async def upload_media(self, data: bytes, filename: str, kind: str,
                           owner_chat_id: str) -> MediaRef:
        """Загрузка байтов через бота: Telegram вернёт file_id, его и храним."""
        file = BufferedInputFile(data, filename=filename)
        chat = int(owner_chat_id)
        if kind == "photo":
            msg = await self.bot.send_photo(chat, photo=file)
            photo = msg.photo[-1]
            return MediaRef(kind="photo", tg_file_id=photo.file_id)
        if kind == "video":
            msg = await self.bot.send_video(chat, video=file, supports_streaming=True)
            video = getattr(msg, "video", None)
            if video is None:
                # Telegram не перекодирует mov: такой файл он может вернуть
                # документом. Брать его как видео нельзя — плеер в мини-аппе
                # его не покажет. Говорим честно, что делать.
                raise ValueError(
                    "Telegram не принял это видео как ролик (MOV он не перекодирует). "
                    "Загрузите MP4 или загрузите MOV через MAX"
                )
            # Telegram сам делает первый кадр — сохраним его как постер видео.
            thumb = getattr(video, "thumbnail", None)
            poster = getattr(thumb, "file_id", None)
            return MediaRef(
                kind="video", tg_file_id=video.file_id,
                poster_tg_file_id=poster,
            )
        raise ValueError(f"неизвестный тип медиа: {kind}")

    async def answer_callback(self, callback_id: str, text: Optional[str] = None,
                              notification: Optional[str] = None,
                              buttons: Optional[list[list[ButtonSpec]]] = None) -> bool:
        toast = notification or text
        if toast:
            # aiogram 3: метод Bot называется answer_callback_query (не answer_callback)
            await self.bot.answer_callback_query(callback_id, text=toast[:200])
        else:
            await self.bot.answer_callback_query(callback_id)
        return True

    async def pin(self, chat_id: str, message_id: str) -> bool:
        try:
            await self.bot.pin_chat_message(int(chat_id), int(message_id),
                                            disable_notification=True)
            return True
        except TelegramAPIError:
            return False

    async def unpin(self, chat_id: str) -> bool:
        try:
            await self.bot.unpin_chat_message(int(chat_id))
            return True
        except TelegramAPIError:
            return False

    # --- входящие ---
    def normalize_update(self, raw: dict) -> Optional[NormalizedUpdate]:
        return normalize_telegram_update(raw)

    # --- служебное ---
    async def register_webhook(self, url: str, secret: str) -> bool:
        await self.bot.set_webhook(url=url, secret_token=secret,
                                   allowed_updates=["message", "callback_query",
                                                    "my_chat_member"])
        return True

    async def delete_webhook(self) -> bool:
        await self.bot.delete_webhook(drop_pending_updates=False)
        return True

    async def get_me(self) -> tuple[str, str]:
        me = await self.bot.get_me()
        return str(me.id), me.username or ""

    def profile_link(self, username: str) -> str:
        return f"https://t.me/{username.lstrip('@')}"


def normalize_telegram_update(raw: dict) -> Optional[NormalizedUpdate]:
    """Update Telegram → NormalizedUpdate. Чистая функция (без сети и self)."""
    owner = str(telegram_owner_id())
    if "message" in raw and raw["message"]:
        m = raw["message"]
        user = m.get("from") or {}
        user_id = str(user.get("id") or "")
        return NormalizedUpdate(
            kind="message", platform="telegram",
            chat_id=str(m.get("chat", {}).get("id") or ""),
            user_id=user_id, text=m.get("text", "") or "",
            message_id=str(m.get("message_id") or ""),
            is_owner=bool(user_id) and user_id == owner,
        )
    if "callback_query" in raw and raw["callback_query"]:
        cq = raw["callback_query"]
        user = cq.get("from") or {}
        user_id = str(user.get("id") or "")
        data_str = cq.get("data") or "{}"
        try:
            data = json.loads(data_str)
        except ValueError:
            data = {"raw": data_str}
        msg = cq.get("message") or {}
        return NormalizedUpdate(
            kind="callback", platform="telegram",
            chat_id=str((msg.get("chat") or {}).get("id") or ""),
            user_id=user_id, data=data,
            callback_id=str(cq.get("id") or ""),
            message_id=str(msg.get("message_id") or ""),
            is_owner=bool(user_id) and user_id == owner,
        )
    if "my_chat_member" in raw:
        upd = raw["my_chat_member"]
        user = (upd.get("new_chat_member") or {}).get("user") or {}
        user_id = str(user.get("id") or "")
        return NormalizedUpdate(
            kind="started", platform="telegram",
            chat_id=str((upd.get("chat") or {}).get("id") or ""),
            user_id=user_id,
            is_owner=bool(user_id) and user_id == owner,
        )
    return None


def _check_contract() -> None:
    if not isinstance(TelegramAdapter.__new__(TelegramAdapter), MessengerAdapter):
        raise TypeError("TelegramAdapter не соответствует MessengerAdapter")


_check_contract()
