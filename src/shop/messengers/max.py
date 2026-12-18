"""MAX-адаптер поверх MaxAPI (SPEC §4).

Особенности MAX, зашитые здесь:
- message_id сообщения = `message.body.mid` (extract_message_id — паттерн референса);
- кнопки — inline_keyboard с типами callback/link/open_app/request_contact;
- медиа — по токену (не URL: ссылки MAX протухают, см. get_messages);
- вебхуки — только подписка POST /subscriptions + секретный заголовок.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from shop.tenant_runtime import max_bot_token, max_owner_id
from shop.messengers.base import (
    ButtonSpec,
    MediaRef,
    MessengerAdapter,
    NormalizedUpdate,
    validate_rows,
)
from shop.messengers.max_client import MaxAPI

logger = logging.getLogger("shop.max")

# MAX: разумный потолок вложений в одном сообщении (документация не ограничивает
# жёстко, но альбом из десятков фото не читается). Берём тот же 10, что у TG.
MAX_MEDIA_GROUP_LIMIT = 10


def extract_message_id(resp) -> Optional[str]:
    """mid из ответа API: {'message': {'body': {'mid': ...}}} и фолбэки (референс)."""
    if not isinstance(resp, dict):
        return None
    msg = resp.get("message")
    if isinstance(msg, dict):
        body = msg.get("body")
        if isinstance(body, dict) and body.get("mid"):
            return str(body["mid"])
        if msg.get("mid"):
            return str(msg["mid"])
        if msg.get("message_id"):
            return str(msg["message_id"])
    if resp.get("mid"):
        return str(resp["mid"])
    return None


def extract_attachment_token(resp) -> Optional[str]:
    """Токен вложения из ответа POST /messages (видео-токен для GET /videos)."""
    if not isinstance(resp, dict):
        return None
    msg = resp.get("message") if isinstance(resp.get("message"), dict) else resp
    body = msg.get("body") if isinstance(msg.get("body"), dict) else msg
    for att in (body.get("attachments") or []):
        if not isinstance(att, dict):
            continue
        payload = att.get("payload")
        if isinstance(payload, dict):
            token = payload.get("token")
            if isinstance(token, str) and token:
                return token
    return None


def _attachment_for(rows: list[list[ButtonSpec]]) -> dict:
    """ButtonSpec → inline_keyboard-вложение MAX."""
    buttons: list[list[dict]] = []
    for row in rows:
        line: list[dict] = []
        for b in row:
            if b.kind == "callback":
                line.append({"type": "callback", "text": b.text,
                             "payload": b.callback_payload_str()})
            elif b.kind == "link":
                if b.url:   # без ссылки кнопка невалидна — лучше её не слать
                    line.append({"type": "link", "text": b.text, "url": b.url})
            elif b.kind == "web_app":
                entry: dict = {"type": "open_app", "text": b.text}
                if b.url:
                    entry["link"] = b.url
                if b.payload.get("bot"):
                    entry["bot"] = b.payload["bot"]
                if b.payload.get("bot_id"):
                    entry["bot_id"] = b.payload["bot_id"]
                # MAX собирает open_app только когда известен БОТ (bot/bot_id):
                # одной ссылки мало — он отвечает 400 «Field 'webApp' cannot be
                # null» и НЕ отправляет сообщение (на этом не приходило
                # приветствие и падал пуш «ответили в чате»).
                if entry.get("bot") or entry.get("bot_id"):
                    line.append(entry)
                elif b.url and not b.payload.get("bot"):
                    # бот неизвестен — отдаём обычную ссылку, сообщение дойдёт
                    logger.warning(
                        "MAX: кнопка «%s» отправлена как ссылка (username бота неизвестен)",
                        b.text,
                    )
                    line.append({"type": "link", "text": b.text, "url": b.url})
                else:
                    logger.warning(
                        "MAX: кнопка «%s» пропущена — нет ни ссылки, ни username бота",
                        b.text,
                    )
            elif b.kind == "request_contact":
                line.append({"type": "request_contact", "text": b.text})
            elif b.kind == "clipboard":
                # MAX копирует payload в буфер по тапу (docs: тип clipboard)
                line.append({
                    "type": "clipboard", "text": b.text,
                    "payload": b.copy_text or b.payload.get("text", ""),
                })
        buttons.append(line)
    return {"type": "inline_keyboard", "payload": {"buttons": buttons}}


def _route(chat_id: str) -> dict:
    """Чат или личный диалог в params: вызывающий код передаёт 'u:<id>' для DM."""
    if chat_id.startswith("u:"):
        return {"user_id": chat_id[2:]}
    return {"chat_id": chat_id}


def normalize_max_update(raw: dict) -> Optional[NormalizedUpdate]:
    """Событие MAX → NormalizedUpdate. Чистая функция (вызывается до создания воркеров).

    Формат вебхука MAX (docs-api/objects/Update): поле события — `update_type`.
    `event_type`/`event` принимаются на всякий случай (старые версии API/прокси),
    но по документации приходит именно `update_type`.
    """
    ev = raw.get("update_type") or raw.get("event_type") or raw.get("event") or ""
    if ev == "message_created":
        msg = raw.get("message", {}) or {}
        body = msg.get("body", {}) or {}
        sender = (msg.get("sender") or {})
        user_id = str(sender.get("user_id") or "")
        recipient = msg.get("recipient", {}) or {}
        chat_id = str(recipient.get("chat_id") or msg.get("chat_id") or "")
        # Личный диалог с ботом: в диалоге recipient.chat_id = id получателя (бота),
        # а писать надо пользователю — поэтому в диалоге (chat_type == "dialog")
        # целимся в sender.user_id. В чате/канале — в recipient.chat_id.
        chat_type = recipient.get("chat_type") or ""
        if chat_type == "dialog" and user_id:
            chat_ref = f"u:{user_id}"
        elif chat_id:
            chat_ref = chat_id
        elif user_id:
            chat_ref = f"u:{user_id}"
        else:
            chat_ref = ""
        text = str(body.get("text") or "")
        return NormalizedUpdate(
            kind="message", platform="max", chat_id=chat_ref, user_id=user_id,
            text=text, message_id=str(body.get("mid") or ""),
            is_owner=bool(user_id) and user_id == str(max_owner_id()),
        )
    if ev == "message_callback":
        cb = raw.get("callback", {}) or {}
        payload = cb.get("payload") or "{}"
        try:
            data = json.loads(payload) if isinstance(payload, str) else dict(payload)
        except ValueError:
            data = {"raw": payload}
        cb_user = cb.get("user", {}) or {}
        user_id = str(cb_user.get("user_id") or cb.get("user_id") or "")
        msg = raw.get("message", {}) or {}
        recipient = msg.get("recipient", {}) or {}
        # В диалоге recipient.chat_id — идентификатор диалога, а писать надо
        # пользователю (как и в message_created), иначе MAX отвечает ошибкой и
        # кнопка «выглядит нерабочей».
        if (recipient.get("chat_type") == "dialog") and user_id:
            chat_id = f"u:{user_id}"
        else:
            chat_id = str(recipient.get("chat_id") or "")
            if not chat_id and user_id:
                chat_id = f"u:{user_id}"
        return NormalizedUpdate(
            kind="callback", platform="max",
            chat_id=chat_id, user_id=user_id,
            data=data, callback_id=str(cb.get("callback_id") or ""),
            message_id=str(msg.get("body", {}).get("mid") or ""),
            is_owner=bool(user_id) and user_id == str(max_owner_id()),
        )
    if ev in ("bot_started", "bot_added"):
        # Формат из документации: {"update_type":"bot_started","timestamp":…,
        # "chat_id":…, "user":{user_id,…},"payload":…,"user_locale":…}
        # В личном диалоге chat_id — это id ПОЛЬЗОВАТЕЛЯ, поэтому для отправки
        # в диалог надёжнее user_id; chat_id оставляем как фолбэк для bot_added.
        user = raw.get("user", {}) or {}
        user_id = str(user.get("user_id") or raw.get("user_id") or "")
        chat_id = str(raw.get("chat_id") or user.get("chat_id") or "")
        if user_id:
            chat_ref = f"u:{user_id}"
        elif chat_id:
            chat_ref = chat_id
        else:
            chat_ref = ""
        return NormalizedUpdate(
            kind="started", platform="max",
            chat_id=chat_ref, user_id=user_id,
            is_owner=bool(user_id) and user_id == str(max_owner_id()),
        )
    return None


class MaxAdapter:
    platform = "max"

    @staticmethod
    def _as_int(value: str) -> int:
        """id из строки в int, 0 если это не число (пустой/битый chat_ref)."""
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return 0

    def __init__(self, token: Optional[str] = None) -> None:
        self.client = MaxAPI(token or max_bot_token())

    async def close(self) -> None:
        await self.client.close()

    # --- кнопки ---
    def _kb(self, buttons: Optional[list[list[ButtonSpec]]]) -> Optional[dict]:
        if not buttons:
            return None
        validate_rows(buttons)
        return _attachment_for(buttons)

    async def _send(self, chat_id: str, text: str,
                    attachments: Optional[list[dict]] = None) -> str:
        resp = await self.client.send_message(
            **_route(chat_id), text=text, attachments=attachments)
        if isinstance(resp, dict) and resp.get("error"):
            err = str(resp.get("error"))
            # MAX иногда не принимает КНОПКИ (например open_app без бота или
            # неизвестный тип) и тогда отклоняет всё сообщение целиком. Текст
            # важнее кнопок: повторяем отправку без вложений, чтобы человек
            # получил сообщение, а причину видно в логе.
            if attachments and ("webApp" in err or "button" in err.lower()
                                or "keyboard" in err.lower()):
                logger.warning("MAX: кнопки не приняты (%s) — отправляю без них", err)
                resp = await self.client.send_message(
                    **_route(chat_id), text=text, attachments=None)
            if isinstance(resp, dict) and resp.get("error"):
                logger.warning("MAX: сообщение в %s не отправлено: %s",
                               chat_id, resp.get("error"))
        return extract_message_id(resp) or ""

    # --- исходящие ---
    async def send_text(self, chat_id: str, text: str,
                        buttons: Optional[list[list[ButtonSpec]]] = None) -> str:
        kb = self._kb(buttons)
        return await self._send(chat_id, text, [kb] if kb else None)

    async def edit_text(self, chat_id: str, message_id: str, text: str,
                        buttons: Optional[list[list[ButtonSpec]]] = None) -> bool:
        kb = self._kb(buttons)
        return await self.client.update_message(
            message_id, text, attachments=[kb] if kb else None)

    async def send_media(self, chat_id: str, media: MediaRef, caption: str = "",
                         buttons: Optional[list[list[ButtonSpec]]] = None) -> str:
        attachments: list[dict] = []
        if media.max_token:
            att_type = "image" if media.kind == "photo" else "video"
            attachments.append({"type": att_type, "payload": {"token": media.max_token}})
        kb = self._kb(buttons)
        if kb:
            attachments.append(kb)
        return await self._send(chat_id, caption, attachments or None)

    async def send_media_group(self, chat_id: str, media: list[MediaRef],
                               caption: str = "") -> str:
        """Альбом: несколько медиа одним сообщением (массив attachments в POST /messages).

        Подпись идёт в text того же сообщения. Если MAX не примет несколько
        вложений, _send уже умеет откатиться на отправку без вложений; здесь при
        ошибке дублируем запасной путь — шлём первое медиа с подписью.
        """
        attachments: list[dict] = []
        for m in media[:MAX_MEDIA_GROUP_LIMIT]:
            if not m.max_token:
                continue
            att_type = "image" if m.kind == "photo" else "video"
            attachments.append({"type": att_type, "payload": {"token": m.max_token}})
        if not attachments:
            return ""
        mid = await self._send(chat_id, caption, attachments)
        if not mid and attachments:
            # Запасной путь: первое медиа отдельным сообщением (один альбом MAX
            # мог не принять — тогда лучше отправить хоть что-то).
            first = attachments[0]
            mid = await self._send(chat_id, caption, [first])
        return mid

    async def send_document(self, chat_id: str, filename: str, data: bytes,
                            caption: str = "") -> bool:
        """Отправить файл в диалог/чат MAX (выгрузка остатков и подобное).

        MAX принимает файл только через /uploads?type=file + multipart, затем
        сообщение с вложением `file` по токену — этим занимается клиент.
        """
        uid = self._as_int(chat_id[2:]) if chat_id.startswith("u:") else self._as_int(chat_id)
        if not uid:
            logger.warning("MAX: send_document без адресата (%r)", chat_id)
            return False
        try:
            return await self.client.send_file(uid, filename, data, caption=caption)
        except Exception as exc:  # noqa: BLE001 — не роняем эндпоинт из-за файла
            logger.warning("MAX: файл %s не отправлен: %s", filename, exc)
            return False

    async def upload_media(self, data: bytes, filename: str, kind: str,
                           owner_chat_id: str) -> MediaRef:
        """Загрузить фото товара в MAX.

        Раньше тут был только upload_image (токен без отправки сообщения) — фото
        не имело сообщения-носителя, и GET /messages не мог найти его ссылку для
        мини-аппа. Теперь грузим И отправляем сообщение в диалог владелицы: в
        ответе POST /messages приходит body.mid — его сохраняем как
        messenger_mid, по нему прокси позже найдёт свежий url фото.
        """
        if kind == "video":
            # Видео: загрузка → /uploads даёт токен, а ссылки для плеера отдаёт
            # GET /videos/{videoToken}. Видео-токен появляется в сообщении,
            # поэтому ВСЕГДА публикуем ролик в диалог владелицы и запоминаем
            # и mid, и токен из payload: тогда следующие показы — один запрос
            # /videos без «лечения» (иначе первый показ падал с 404).
            payload = await self.client.upload_video(filename, data)
            if not payload or not payload.get("token"):
                raise RuntimeError(
                    "MAX не принял видео: не вернул токен загрузки. "
                    "Проверьте формат (MP4/MOV/WEBM/MKV) и размер до 50 МБ."
                )
            token = str(payload["token"])
            mid = ""
            video_token = token
            # Проверено живыми запросами: /videos работает уже с токеном из
            # /uploads, а после отправки сообщения файл «закрепляется» за чатом
            # и не пропадает. Без сообщения MAX со временем удаляет загрузку —
            # именно поэтому ранее загруженное видео переставало находиться.
            url = await self.client.get_video_url(video_token)
            owner_chat = self._as_int(owner_chat_id[2:]) if owner_chat_id.startswith("u:") else self._as_int(owner_chat_id)
            if owner_chat:
                resp = await self.client.send_video_message(owner_chat, filename, token)
                mid = extract_message_id(resp) or ""
                video_token = extract_attachment_token(resp) or video_token
                if not url:
                    url = await self.client.get_video_url(video_token)
            if not url:
                # видео обрабатывается не мгновенно — подождём и спросим ещё раз
                for delay in (2.0, 4.0, 6.0):
                    await asyncio.sleep(delay)
                    url = await self.client.get_video_url(video_token)
                    if url:
                        break
            if not url:
                raise RuntimeError(
                    "MAX принял файл, но не отдал ссылку для плеера. "
                    "Попробуйте загрузить видео ещё раз (MP4, до 50 МБ)."
                )
            logger.info(
                "MAX: видео %s готово (mid=%r, токен %s симв.)",
                filename, mid, len(video_token),
            )
            return MediaRef(kind="video", max_token=video_token,
                            messenger_mid=mid or None)
        if kind != "photo":
            raise NotImplementedError(f"медиа {kind!r} в MAX не поддерживается")
        payload = await self.client.upload_image(filename, data)
        if not payload or not payload.get("token"):
            raise RuntimeError("MAX не вернул токен фото")
        # Отправляем фото сообщение-носитель в личный диалог владелицы: оно
        # нужно только для того, чтобы GET /messages нашёл по mid свежую ссылку.
        # Ошибку отправки НЕ считаем фатальной: токен уже есть, но пишем её в лог —
        # без mid фото потом не покажется, и это должно быть видно сразу.
        mid = ""
        resp: dict = {}
        uid = 0
        if owner_chat_id.startswith("u:"):
            uid = self._as_int(owner_chat_id[2:])
        else:
            uid = self._as_int(owner_chat_id)
        if uid:
            try:
                resp = await self.client.send_photo_message(uid, filename, payload["token"])
                mid = extract_message_id(resp) or ""
            except Exception as exc:  # noqa: BLE001 — диагностика не ломает загрузку
                logger.warning("фото %s: отправка сообщения-носителя упала: %s", filename, exc)
            if not mid:
                logger.warning(
                    "фото %s: MAX не вернул mid сообщения-носителя — в мини-аппе "
                    "фото не покажется до перезагрузки (ответ: %s)",
                    filename, resp.get("error") or resp or "пусто",
                )
        else:
            logger.warning(
                "фото %s: пустой owner_chat_id (%r) — сообщение-носитель не создано",
                filename, owner_chat_id,
            )
        return MediaRef(kind="photo", max_token=payload["token"], messenger_mid=mid or None)

    async def answer_callback(self, callback_id: str, text: Optional[str] = None,
                              notification: Optional[str] = None,
                              buttons: Optional[list[list[ButtonSpec]]] = None) -> bool:
        kb = self._kb(buttons)
        return await self.client.answer_callback(
            callback_id, text=text, keyboard=kb, notification=notification)

    async def pin(self, chat_id: str, message_id: str) -> bool:
        resp = await self.client.pin_message(int(chat_id), message_id)
        return not (isinstance(resp, dict) and resp.get("error"))

    async def unpin(self, chat_id: str) -> bool:
        resp = await self.client.unpin_message(int(chat_id))
        return not (isinstance(resp, dict) and resp.get("error"))

    # --- входящие ---
    def normalize_update(self, raw: dict) -> Optional[NormalizedUpdate]:
        return normalize_max_update(raw)

    # --- служебное ---
    async def register_webhook(self, url: str, secret: str) -> bool:
        return await self.client.set_webhook(url, secret)

    async def delete_webhook(self) -> bool:
        await self.client.delete_webhook()
        return True

    async def get_me(self) -> tuple[str, str]:
        me = await self.client.get_me() or {}
        data = me.get("data") if isinstance(me.get("data"), dict) else me
        return str(data.get("user_id") or ""), str(data.get("username") or "")

    def profile_link(self, username: str) -> str:
        return f"https://max.ru/{username.lstrip('@')}"


def _check_contract() -> None:
    # Линия защиты: MaxAdapter обязан реализовывать MessengerAdapter.
    if not isinstance(MaxAdapter.__new__(MaxAdapter), MessengerAdapter):
        raise TypeError("MaxAdapter не соответствует MessengerAdapter")


_check_contract()
