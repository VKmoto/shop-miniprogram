"""Загрузка медиа товара (Этап 3): байты → адаптер → MediaRef → строка ProductMedia.

Медиа НЕ хранится у нас: байты уходят в мессенджер (Telegram send_photo/send_video
или MAX POST /uploads), а в БД остаётся только идентификатор (tg_file_id /
max_token). Поэтому путь один:

    validate_* (лимиты)  →  adapter.upload_media(...)  →  MediaRef  →  add_media

Инъектируемость для тестов: `adapter` — параметр. Если он None, создаём реальный
TelegramAdapter/MaxAdapter по platform (и закрываем его после, потому что у
каждого своя aiohttp-сессия). В тестах передаём фейковый адаптер — сети нет.

`database.session()` сам коммитит на выходе (см. db/session.py), поэтому здесь
только add/flush через media_repo и чтение через catalog_repo.
"""
from __future__ import annotations

import asyncio
import logging

from typing import Any, Callable, Optional, Sequence

from shop.db import catalog_repo, media_repo
from shop.media.limits import validate_photo, validate_video
from shop.tenant_runtime import (
    max_bot_token,
    max_owner_id,
    telegram_bot_token,
    telegram_owner_id,
)

logger = logging.getLogger("shop.media.upload")


class MediaUploadError(ValueError):
    """Понятная ошибка загрузки медиа (невалидный файл/нет идентификатора)."""


async def save_max_direct(
    database: Any,
    *,
    product_id: int,
    token: str,
    kind: str,
    filename: str,
    variant_id: Optional[int] = None,
) -> dict:
    """Сохранить медиа, которое браузер загрузил в MAX напрямую.

    Файл уже лежит в MAX (браузер отправил его по выданной ссылке), у нас —
    только токен. Для показа нужен либо `GET /videos/{token}` (видео), либо
    сообщение-носитель (фото): заводим его в диалоге владелицы и запоминаем mid.
    """
    from shop.bot.notify import owner_chat_id
    from shop.messengers.max import MaxAdapter, extract_attachment_token, extract_message_id

    adapter = MaxAdapter()
    mid: Optional[str] = None
    video_token: Optional[str] = None
    try:
        client = adapter.client
        chat_id = owner_chat_id("max")
        uid = adapter._as_int(chat_id[2:]) if chat_id.startswith("u:") else adapter._as_int(chat_id)
        # Сообщение-носитель нужно всегда: видео «закрепляется» за чатом (иначе
        # MAX со временем удаляет загрузку и ссылка пропадает), а для фото без
        # mid прокси не достанет картинку.
        if uid and kind == "video":
            resp = await client.send_video_message(uid, filename, token)
            mid = extract_message_id(resp) or None
            video_token = extract_attachment_token(resp) or None
        elif uid:
            resp = await client.send_photo_message(uid, filename, token)
            mid = extract_message_id(resp) or None
        if kind == "video":
            # Проверяем, что плееру есть что играть: /videos должен вернуть urls.
            player_token = video_token or token
            url = await client.get_video_url(player_token)
            for delay in ((0,) if url else (2.0, 4.0, 6.0)):
                if delay:
                    await asyncio.sleep(delay)
                    url = await client.get_video_url(player_token)
                if url:
                    break
            if not url:
                raise MediaUploadError(
                    "MAX не отдал ссылку на видео для плеера. "
                    "Попробуйте загрузить ролик ещё раз (MP4, до 50 МБ)."
                )
    finally:
        await adapter.close()

    async with database.session() as session:
        product = await catalog_repo.get_product(session, product_id)
        if product is None:
            raise LookupError(f"товар {product_id} не найден")
        # Порядок как при загрузке: новое медиа идёт в конец, а не на обложку.
        position = await media_repo.next_sort_order(session, product_id)
        media = await media_repo.add_media(
            session, product_id, kind,
            max_token=video_token or token, messenger_mid=mid,
            variant_id=variant_id, sort_order=position,
        )
        new_id = int(media.id)
    return {"id": new_id, "product_id": product_id, "kind": kind,
            "max_token": video_token or token, "messenger_mid": mid}


def _validate(kind: str, data: bytes, filename: str) -> None:
    """Прогнать файл через нужный валидатор; при вердикте-ошибке — MediaUploadError."""
    if kind == "photo":
        err = validate_photo(data, filename)
    elif kind == "video":
        err = validate_video(data, filename)
    else:
        raise MediaUploadError(f"неизвестный тип медиа: {kind!r}")
    if err:
        raise MediaUploadError(err)


def detect_kind(data: bytes, filename: str) -> Optional[str]:
    """Тип медиа по содержимому: "photo" | "video" | None (не медиа).

    Нужен, когда браузер прислал файл без явного указания типа: смотрим
    сигнатуру, а не расширение — с телефона приходят mp4 с любым именем.
    """
    if validate_video(data, filename) is None:
        return "video"
    if validate_photo(data, filename) is None:
        return "photo"
    return None


def _make_adapter(platform: str) -> Any:
    """Создать адаптер по платформе (только когда он не пришёл параметром)."""
    if platform == "max":
        from shop.messengers.max import MaxAdapter
        return MaxAdapter()
    from shop.messengers.telegram import TelegramAdapter
    return TelegramAdapter()


async def _max_poster(
    adapter: Any, token: str, owner_chat_id: str, filename: str
) -> Optional[dict]:
    """Постер видео MAX: взять thumbnail из /videos и залить его как фото.

    Нужен «первый кадр» в списках: сам ролик в каталоге/плитках показывать
    нельзя (тяжёлый), а без кадра остаётся пустое место.
    """
    from shop.media.proxy import fetch_remote_bytes

    try:
        info = await adapter.client.get_video_info(token)
        thumb = (info or {}).get("thumbnail")
        url = (thumb or {}).get("url") if isinstance(thumb, dict) else None
        if not url:
            return None
        image = await fetch_remote_bytes(url)
        if not image:
            return None
        payload = await adapter.client.upload_image(f"{filename}.jpg", image)
        if not payload or not payload.get("token"):
            return None
        img_token = str(payload["token"])
        from shop.messengers.max import extract_message_id

        chat = adapter._as_int(owner_chat_id[2:]) if owner_chat_id.startswith("u:") else adapter._as_int(owner_chat_id)
        mid = None
        if chat:
            resp = await adapter.client.send_photo_message(chat, "постер видео", img_token)
            mid = extract_message_id(resp) or None
        return {"max_token": img_token, "messenger_mid": mid}
    except Exception:  # noqa: BLE001 — постер не критичен для загрузки видео
        logger.exception("не удалось сделать постер видео %s", filename)
        return None


async def backfill_posters(database: Any, limit: int = 20) -> int:
    """Досоздать постеры видео, загруженным до появления этой функции.

    Зачем: без постера в списках видно чёрный прямоугольник и мелькает панель
    плеера. Для видео MAX кадр берём из /videos и заливаем как фото. У видео
    Telegram превью не сохранилось — их перезаливать владелице.
    Возвращает число созданных постеров.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from shop.bot.notify import owner_chat_id
    from shop.db.models import ProductMedia
    from shop.messengers.max import MaxAdapter

    poster = aliased(ProductMedia)
    async with database.session() as session:
        rows = (await session.scalars(
            select(ProductMedia)
            .where(
                ProductMedia.kind == "video",
                ProductMedia.is_broken.is_(False),
                ProductMedia.is_poster.is_(False),
                ProductMedia.max_token.is_not(None),
                ~select(poster.id)
                .where(poster.poster_for_id == ProductMedia.id)
                .exists(),
            )
            .limit(limit)
        )).all()
        targets = [
            (int(m.id), str(m.max_token), int(m.product_id) if m.product_id else None,
             m.variant_id, int(m.sort_order or 0))
            for m in rows
        ]

    made = 0
    chat = owner_chat_id("max")
    for video_id, token, product_id, variant_id, sort_order in targets:
        if product_id is None:
            continue
        adapter = MaxAdapter()
        try:
            poster = await _max_poster(adapter, token, chat, f"video{video_id}")
        finally:
            await adapter.close()
        if not poster:
            continue
        async with database.session() as session:
            row = await media_repo.add_media(
                session, product_id, "photo",
                tg_file_id=poster.get("tg_file_id"),
                max_token=poster.get("max_token"),
                messenger_mid=poster.get("messenger_mid"),
                sort_order=sort_order, variant_id=variant_id,
            )
            row.is_poster = True
            row.poster_for_id = video_id
            await session.flush()
        made += 1
    if made:
        logger.info("постеры видео: досоздано %s", made)
    return made



# ------------------------------------------------------------------ MAX-копия фото
_MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
}


def _max_owner_chat_int() -> int:
    """Числовой id личного диалога владелицы в MAX (0 — не настроен)."""
    from shop.bot.notify import owner_chat_id

    value = str(owner_chat_id("max") or "").removeprefix("u:")
    return int(value) if value.isdigit() else 0


async def _mirror_to_max(data: bytes, filename: str) -> Optional[dict]:
    """Дублировать фото/видео в MAX (если он включён): {"max_token","messenger_mid"}.

    Ошибка зеркалирования не ломает основную загрузку — возвращаем None.
    """
    from shop.messengers.max import MaxAdapter

    if not max_bot_token() or not max_owner_id():
        return None
    adapter = MaxAdapter()
    try:
        from shop.bot.notify import owner_chat_id

        ref = await adapter.upload_media(data, filename, "photo", owner_chat_id("max"))
    except Exception:  # noqa: BLE001 — зеркалирование не критично
        logger.warning("MAX-копия %s не создалась", filename, exc_info=True)
        return None
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001
            pass
    token = getattr(ref, "max_token", None)
    if not token:
        return None
    return {"max_token": token, "messenger_mid": getattr(ref, "messenger_mid", None)}


async def _mirror_to_tg(data: bytes, filename: str, kind: str = "photo") -> Optional[dict]:
    """Дублировать медиа в Telegram (если он включён): {"tg_file_id"}.

    Нужно для медиа, загруженного только в MAX: без TG-копии «Отправить мне» в
    Telegram не пройдёт (Telegram не принимает MAX-токены как медиа).
    Ошибка зеркалирования не ломает основную загрузку — возвращаем None.
    """
    if not telegram_bot_token() or not telegram_owner_id():
        return None
    from shop.bot.notify import owner_chat_id
    from shop.messengers.telegram import TelegramAdapter

    adapter = TelegramAdapter()
    try:
        ref = await adapter.upload_media(data, filename, kind, owner_chat_id("telegram"))
    except Exception:  # noqa: BLE001 — зеркалирование не критично
        logger.warning("TG-копия %s не создалась", filename, exc_info=True)
        return None
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001
            pass
    file_id = getattr(ref, "tg_file_id", None)
    if not file_id:
        return None
    return {"tg_file_id": file_id}


async def _fetch_media_bytes(
    ref: Any, client: Any = None, *, kind: str = "photo"
) -> Optional[bytes]:
    """Скачать байты медиа из MAX: фото — по messenger_mid, видео — по токену.

    Нужен, чтобы доснять копию в Telegram (или в обратную сторону) по строке,
    у которой есть только идентификатор MAX. client=None → создаём MaxAPI сами.
    """
    from shop.media.proxy import fetch_max_url, fetch_remote_bytes

    owns_client = client is None
    if client is None:
        if not max_bot_token():
            return None
        from shop.messengers.max_client import MaxAPI

        client = MaxAPI(max_bot_token())
    try:
        mid = getattr(ref, "messenger_mid", None)
        if kind == "photo":
            if not mid:
                return None
            url = await fetch_max_url(client, getattr(ref, "max_token", None) or "",
                                      message_ids=[str(mid)], kind="photo")
        else:
            token = getattr(ref, "max_token", None)
            if not token:
                return None
            url = await fetch_max_url(client, token, message_ids=([str(mid)] if mid else None),
                                      kind="video")
        if not url:
            return None
        return await fetch_remote_bytes(url)
    finally:
        if owns_client:
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    pass


async def mirror_photo_to_max(
    data: bytes, filename: str, *, client: Any = None
) -> Optional[dict]:
    """Залить фото в MAX и получить сообщение-носитель (max_token + mid).

    Нужно, чтобы фото, загруженные из Telegram, тоже могли отдаваться покупателю
    прямой ссылкой MAX CDN (быстрее, чем через наш сервер). Ошибка зеркалирования
    не должна ломать основную загрузку — возвращаем None.
    """
    from shop.messengers.max import extract_message_id

    owns_adapter = False
    adapter = None
    try:
        if client is None:
            if not max_bot_token():
                return None
            from shop.messengers.max import MaxAdapter

            adapter = MaxAdapter()
            client = adapter.client
            owns_adapter = True
        from shop.media.limits import detect_content_type

        ext = _MIME_TO_EXT.get(detect_content_type(data), "jpg")
        name = f"photo_{len(data)}.{ext}"
        payload = await client.upload_image(name, data)
        token = str((payload or {}).get("token") or "")
        if not token:
            return None
        chat = _max_owner_chat_int()
        mid: Optional[str] = None
        if chat:
            resp = await client.send_photo_message(chat, filename or "фото товара", token)
            mid = extract_message_id(resp) or None
        return {"max_token": token, "messenger_mid": mid}
    except Exception:  # noqa: BLE001 — зеркалирование не критично
        logger.warning("MAX-копия фото не создалась (%s)", filename, exc_info=True)
        return None
    finally:
        if owns_adapter and adapter is not None:
            try:
                await adapter.close()
            except Exception:  # noqa: BLE001
                pass


async def backfill_max_photos(deps: Any, limit: int = 10) -> int:
    """Перенести старые фото из Telegram в MAX (по одной строке за раз).

    После переноса в строке остаются и tg_file_id (запасной путь), и
    max_token + messenger_mid — каталог начинает отдавать прямую ссылку MAX.
    Идемпотентно: выбираются только строки без max_token. Возвращает число
    перенесённых за один вызов.
    """
    import asyncio

    from sqlalchemy import select

    from shop.db.models import ProductMedia
    from shop.media.proxy import fetch_tg_bytes

    client = getattr(deps, "max_client", None)
    tg_bot = getattr(deps, "tg_bot", None)
    if client is None or tg_bot is None or not _max_owner_chat_int():
        return 0

    async with deps.database.session() as session:
        rows = (await session.scalars(
            select(ProductMedia)
            .where(
                ProductMedia.kind == "photo",
                ProductMedia.is_broken.is_(False),
                ProductMedia.is_poster.is_(False),
                ProductMedia.tg_file_id.is_not(None),
                ProductMedia.max_token.is_(None),
            )
            .order_by(ProductMedia.id)
            .limit(limit)
        )).all()
        targets = [(int(m.id), str(m.tg_file_id)) for m in rows]

    made = 0
    for media_id, file_id in targets:
        try:
            data = await fetch_tg_bytes(tg_bot, file_id)
        except Exception:  # noqa: BLE001 — файл мог протухнуть в Telegram
            logger.warning("перенос в MAX: не скачалось фото %s из Telegram", media_id)
            continue
        if not data:
            continue
        photo_err = validate_photo(data, "photo.jpg")
        if photo_err:
            logger.warning("перенос в MAX: фото %s не подходит: %s", media_id, photo_err)
            continue
        uploaded = await mirror_photo_to_max(data, f"photo{media_id}", client=client)
        if not uploaded or not uploaded.get("messenger_mid"):
            logger.warning("перенос в MAX: фото %s не получило сообщение-носитель", media_id)
            continue
        async with deps.database.session() as session:
            row = await session.get(ProductMedia, media_id)
            if row is not None:
                row.max_token = uploaded["max_token"]
                row.messenger_mid = uploaded["messenger_mid"]
        made += 1
        await asyncio.sleep(0.7)
    if made:
        logger.info("фото: перенесено в MAX %s из %s (порция)", made, len(targets))
    return made


async def backfill_tg_copies(deps: Any, limit: int = 10) -> int:
    """Досоздать Telegram-копии медиа, загруженных только в MAX (по одной строке).

    Зачем: Telegram не принимает MAX-токены как медиа — без tg_file_id промо и
    другие отправки в Telegram теряют медиа целиком. Скачиваем байты из MAX
    (фото — по messenger_mid через GET /messages, видео — по токену через
    GET /videos/{token}) и заливаем в Telegram через upload_media. Идемпотентно:
    выбираются только строки без tg_file_id. Возвращает число скопий за вызов.
    """
    import asyncio

    from sqlalchemy import select

    from shop.db.models import ProductMedia

    client = getattr(deps, "max_client", None)
    if client is None:
        return 0

    async with deps.database.session() as session:
        rows = (await session.scalars(
            select(ProductMedia)
            .where(
                ProductMedia.is_broken.is_(False),
                ProductMedia.tg_file_id.is_(None),
                ProductMedia.max_token.is_not(None),
            )
            .order_by(ProductMedia.id)
            .limit(limit)
        )).all()
        targets = [
            (int(m.id), str(m.kind), m.messenger_mid and str(m.messenger_mid),
             str(m.max_token))
            for m in rows
        ]

    made = 0
    for media_id, kind, mid, token in targets:
        from types import SimpleNamespace

        ref = SimpleNamespace(kind=kind, messenger_mid=mid, max_token=token)
        try:
            data = await _fetch_media_bytes(ref, client, kind=kind)
        except Exception:  # noqa: BLE001 — файл мог протухнуть в MAX
            logger.warning("бэкфилл TG: не скачалось медиа %s из MAX", media_id)
            continue
        if not data:
            logger.warning("бэкфилл TG: MAX не отдал байты медиа %s", media_id)
            continue
        try:
            mirrored = await _mirror_to_tg(data, f"media{media_id}.{kind}", kind)
        except Exception:  # noqa: BLE001
            logger.warning("бэкфилл TG: не залилось в Telegram медиа %s", media_id)
            continue
        file_id = (mirrored or {}).get("tg_file_id")
        if not file_id:
            continue
        async with deps.database.session() as session:
            row = await session.get(ProductMedia, media_id)
            if row is not None:
                row.tg_file_id = file_id
        made += 1
        await asyncio.sleep(0.7)
    if made:
        logger.info("TG-копии: создано %s из %s (порция)", made, len(targets))
    return made


async def save_product_media(
    database: Any,
    *,
    product_id: int,
    data: bytes,
    filename: str,
    kind: str,
    platform: str,
    owner_chat_id: Optional[str] = None,
    adapter: Any = None,
    sort_order: Optional[int] = None,
    variant_id: Optional[int] = None,
) -> dict:
    """Загрузить медиа в мессенджер и записать строку ProductMedia.

    variant_id — фото конкретной фасовки (иначе фото товара в целом).
    Возвращает простой dict {"id", "product_id", "kind", "sort_order",
    "tg_file_id", "max_token"} — годится прямо в json_response.
    Бросает MediaUploadError (файл/тип) или LookupError (товар не найден).
    """
    if kind not in ("photo", "video"):
        raise MediaUploadError(f"неизвестный тип медиа: {kind!r}")
    _validate(kind, data, filename)

    if owner_chat_id is None:
        from shop.bot.notify import owner_chat_id as _owner_chat_id
        owner_chat_id = _owner_chat_id(platform)

    owns_adapter = adapter is None
    if adapter is None:
        adapter = _make_adapter(platform)

    poster_id: Optional[int] = None
    try:
        # 1) Загрузка в мессенджер (сеть — только здесь, закрываемся в finally).
        try:
            ref = await adapter.upload_media(data, filename, kind, owner_chat_id)
        except NotImplementedError as exc:
            raise MediaUploadError(f"эта платформа пока не умеет такой формат: {exc}") from exc
        except MediaUploadError:
            raise
        except Exception as exc:  # адаптер/сеть: приводим к понятному русскому
            raise MediaUploadError(f"не удалось загрузить медиа в {platform}: {exc}") from exc

        tg_file_id = getattr(ref, "tg_file_id", None)
        max_token = getattr(ref, "max_token", None)
        messenger_mid = getattr(ref, "messenger_mid", None)
        poster_tg = getattr(ref, "poster_tg_file_id", None)
        if not tg_file_id and not max_token:
            raise MediaUploadError("мессенджер не вернул идентификатор файла")
        # Дублируем байты во ВСЕ включённые платформы (фото и видео): у каждой
        # платформы должен быть свой файл, иначе при отправке в «другую» платформу
        # медиа молча пропадает (Telegram не принимает MAX-токены как медиа).
        # Ошибка зеркалирования не ломает основную загрузку.
        if not max_token:
            mirrored = await _mirror_to_max(data, filename)
            if mirrored:
                max_token = mirrored.get("max_token")
                messenger_mid = mirrored.get("messenger_mid")
        if not tg_file_id:
            mirrored = await _mirror_to_tg(data, filename, kind)
            if mirrored:
                tg_file_id = mirrored.get("tg_file_id")

        # Постер видео: отдельная строка-фото с первым кадром.
        poster: Optional[dict] = None
        if kind == "video":
            if platform == "max" and max_token:
                poster = await _max_poster(adapter, max_token, owner_chat_id, filename)
            elif poster_tg:
                poster = {"tg_file_id": poster_tg}

        # 2) Проверка товара + запись строки в своей сессии (commit на выходе).
        async with database.session() as session:
            product = await catalog_repo.get_product(session, product_id)
            if product is None:
                raise LookupError(f"товар {product_id} не найден")
            if sort_order is None:
                sort_order = await media_repo.next_sort_order(session, product_id)
            media = await media_repo.add_media(
                session,
                product_id,
                kind,
                tg_file_id=tg_file_id,
                max_token=max_token,
                messenger_mid=messenger_mid,
                sort_order=sort_order,
                variant_id=variant_id,
            )
            new_id = int(media.id)
            used_kind = media.kind
            used_sort = int(media.sort_order)
            poster_id = None
            if poster:
                row = await media_repo.add_media(
                    session, product_id, "photo",
                    tg_file_id=poster.get("tg_file_id"),
                    max_token=poster.get("max_token"),
                    messenger_mid=poster.get("messenger_mid"),
                    sort_order=used_sort,
                    variant_id=variant_id,
                )
                row.is_poster = True
                row.poster_for_id = new_id
                await session.flush()
                poster_id = int(row.id)
    finally:
        # Закрываем ТОЛЬКО созданный нами адаптер (чужой принадлежит владельцу).
        if owns_adapter:
            close = getattr(adapter, "close", None)
            if callable(close):
                await close()

    return {
        "id": new_id,
        "product_id": int(product_id),
        "kind": used_kind,
        "sort_order": used_sort,
        "tg_file_id": tg_file_id,
        "max_token": max_token,
        "messenger_mid": messenger_mid,
        "poster_id": poster_id,
    }


async def replace_media(
    database: Any,
    *,
    media_id: int,
    data: bytes,
    filename: str,
    kind: Optional[str] = None,
    platform: str = "telegram",
    owner_chat_id: Optional[str] = None,
    adapter: Any = None,
) -> dict:
    """Заменить байты существующей строки медиа (новый идентификатор поверх id).

    Полезно, когда фото «протухло» в MAX: грузим заново и подменяем max_token,
    id строки (и ссылки /media/{id}) не меняем.
    """
    # 1) Прочитать текущую строку, понять kind/платформу.
    async with database.session() as session:
        existing = await catalog_repo.get_media(session, media_id)
        if existing is None:
            raise LookupError(f"медиа {media_id} не найдено")
        eff_kind = kind or existing.kind
        eff_product_id = int(existing.product_id)
        eff_sort = int(existing.sort_order or 0)

    if owner_chat_id is None:
        from shop.bot.notify import owner_chat_id as _owner_chat_id
        owner_chat_id = _owner_chat_id(platform)

    _validate(eff_kind, data, filename)

    owns_adapter = adapter is None
    if adapter is None:
        adapter = _make_adapter(platform)
    try:
        try:
            ref = await adapter.upload_media(data, filename, eff_kind, owner_chat_id)
        except NotImplementedError as exc:
            raise MediaUploadError(f"эта платформа пока не умеет такой формат: {exc}") from exc
        except Exception as exc:
            raise MediaUploadError(f"не удалось загрузить медиа в {platform}: {exc}") from exc

        tg_file_id = getattr(ref, "tg_file_id", None)
        max_token = getattr(ref, "max_token", None)
        messenger_mid = getattr(ref, "messenger_mid", None)
        if not tg_file_id and not max_token:
            raise MediaUploadError("мессенджер не вернул идентификатор файла")

        async with database.session() as session:
            ok = await media_repo.set_ids_for(
                session, media_id,
                tg_file_id=tg_file_id, max_token=max_token,
                messenger_mid=messenger_mid, is_broken=False,
            )
            if not ok:
                raise LookupError(f"медиа {media_id} не найдено")
    finally:
        if owns_adapter:
            close = getattr(adapter, "close", None)
            if callable(close):
                await close()

    return {
        "id": int(media_id),
        "product_id": eff_product_id,
        "kind": eff_kind,
        "sort_order": eff_sort,
        "tg_file_id": tg_file_id,
        "max_token": max_token,
        "messenger_mid": messenger_mid,
    }


async def delete_media(
    database: Any,
    *,
    media_id: int,
) -> bool:
    """Удалить строку медиа из БД (сам файл в мессенджере не трогаем)."""
    async with database.session() as session:
        return await media_repo.delete_media(session, media_id)


async def mark_broken(
    database: Any,
    media_id: int,
    *,
    broken: bool = True,
) -> bool:
    """Self-heal: пометить медиа битым (is_broken), чтобы serialize его скрыл.

    Возвращает False, если строки нет.
    """
    async with database.session() as session:
        return await media_repo.set_broken(session, media_id, broken)


async def upload_chat_photo(
    *,
    data: bytes,
    filename: str,
    platform: str,
    owner_chat_id: Optional[str] = None,
    adapter: Any = None,
) -> dict:
    """Загрузить фото в чат: байты транзитом в мессенджер, возвращаем ТОЛЬКО id.

    Отличие от товарной загрузки: ничего не пишем в ProductMedia — идентификатор
    потом ложится в строку OrderMessage.photo_*. Байты у нас не хранятся (SPEC §2.5),
    поэтому этот путь — единственный для фото в чате. Бросает MediaUploadError при
    невалидном файле/сбое мессенджера.
    """
    _validate("photo", data, filename)

    if owner_chat_id is None:
        from shop.bot.notify import owner_chat_id as _owner_chat_id
        owner_chat_id = _owner_chat_id(platform)

    owns_adapter = adapter is None
    if adapter is None:
        adapter = _make_adapter(platform)
    try:
        try:
            ref = await adapter.upload_media(data, filename, "photo", owner_chat_id)
        except NotImplementedError as exc:
            raise MediaUploadError(f"эта платформа пока не умеет фото: {exc}") from exc
        except MediaUploadError:
            raise
        except Exception as exc:
            raise MediaUploadError(f"не удалось загрузить фото в {platform}: {exc}") from exc
    finally:
        if owns_adapter:
            close = getattr(adapter, "close", None)
            if callable(close):
                await close()

    tg_file_id = getattr(ref, "tg_file_id", None)
    max_token = getattr(ref, "max_token", None)
    messenger_mid = getattr(ref, "messenger_mid", None)
    if not tg_file_id and not max_token:
        raise MediaUploadError("мессенджер не вернул идентификатор файла")
    return {
        "kind": "photo", "tg_file_id": tg_file_id,
        "max_token": max_token, "messenger_mid": messenger_mid,
    }


# ------------------------------------------------------------------ обложка промо
# Платформы, в которые грузим обложку: TG (пересылка владелицей) и MAX (постинг в
# целевые чаты). Промо отправляется на обе включённые платформы, поэтому байты
# грузим в каждую, а строка ProductMedia одна с product_id=None (не привязана к
# товару — SPEC §6.6).


def _enabled_promo_platforms() -> list[str]:
    """Включённые платформы для обложки: telegram и/или max (есть токен + owner-id).

    Тот же критерий включённости, что в services.promo._platform_enabled.
    """
    out: list[str] = []
    if telegram_bot_token() and telegram_owner_id():
        out.append("telegram")
    if max_bot_token() and max_owner_id():
        out.append("max")
    return out


async def save_promo_cover(
    database: Any,
    *,
    data: bytes,
    filename: str,
    platforms: Optional[Sequence[str]] = None,
    owner_chat_ids: Optional[dict[str, str]] = None,
    adapter_factory: Optional[Callable[[str], Any]] = None,
) -> dict:
    """Загрузить обложку промо-сообщения и вернуть dict новой строки ProductMedia.

    Отличие от товарной загрузки: товар не требуется (product_id=None), байты грузим
    СРАЗУ во все включённые платформы, чтобы в строке были и tg_file_id (для TG), и
    max_token (для MAX) — иначе при отправке на «другую» платформу обложка молча
    пропала бы. Выключенная платформа (нет токена/owner-id) пропускается.

    Инъектируемость (без сети): `platforms` — какие платформы трогать (по умолчанию
    — включённые по конфигурации); `owner_chat_ids` — {platform: chat_id} (по умолчанию
    из notify.owner_chat_id); `adapter_factory(platform)` — фабрика адаптера (в тестах
    — фейк). При реальном вызове все три не передаются и берутся из конфигурации.

    Бросает MediaUploadError, если нет ни одной включённой платформы или ни одна не
    вернула идентификатор.
    """
    _validate("photo", data, filename)

    if platforms is None:
        chosen = _enabled_promo_platforms()
    else:
        chosen = [p for p in platforms if p in ("telegram", "max")]
    if not chosen:
        raise MediaUploadError("нет ни одной включённой платформы для обложки")

    if owner_chat_ids is None:
        from shop.bot.notify import owner_chat_id as _owner_chat_id
        owner_chat_ids = {p: _owner_chat_id(p) for p in chosen}

    tg_file_id: Optional[str] = None
    max_token: Optional[str] = None
    for platform in chosen:
        # Каждый итерационный адаптер создан именно здесь (фабрикой или по умолчанию) —
        # значит его жизненный цикл принадлежит этой функции, закрываем в finally всегда.
        adapter = adapter_factory(platform) if adapter_factory is not None else _make_adapter(platform)
        try:
            try:
                ref = await adapter.upload_media(data, filename, "photo", owner_chat_ids.get(platform, ""))
            except NotImplementedError:
                # Платформа не умеет фото — не фатально, если вторая дала id.
                continue
            except MediaUploadError:
                raise
            except Exception as exc:
                raise MediaUploadError(f"не удалось загрузить обложку в {platform}: {exc}") from exc
            if getattr(ref, "tg_file_id", None):
                tg_file_id = ref.tg_file_id
            if getattr(ref, "max_token", None):
                max_token = ref.max_token
        finally:
            close = getattr(adapter, "close", None)
            if callable(close):
                await close()

    if not tg_file_id and not max_token:
        raise MediaUploadError("мессенджеры не вернули идентификатор файла обложки")

    async with database.session() as session:
        media = await media_repo.add_media(
            session, None, "photo",
            tg_file_id=tg_file_id, max_token=max_token, sort_order=0,
        )
        new_id = int(media.id)

    return {
        "id": new_id,
        "product_id": None,
        "kind": "photo",
        "sort_order": 0,
        "tg_file_id": tg_file_id,
        "max_token": max_token,
    }
