"""Сервис промо-сообщений (SPEC §6.6) — чистые builders + оркестраторы отправки.

Структура (важно для тестов, повторяет паттерн bot/notify.py):
- `build_promo_text` — синхронный builder текста.
- `build_promo_link` — ссылка на бота платформы с `startapp=<код>` для атрибуции;
  для MAX нужен username бота из get_me() (лениво кэшируется, как в buyer_handlers).
  Сети и БД здесь нет.
- `send_promo_to_owner` / `publish_to_max_targets` — оркестраторы: грузят промо из
  БД в СВОЕЙ сессии, а сетевую отправку делегируют `dispatcher.submit_notify`
  (безопасный путь отправить из HTTP-лупа — fn(api) исполнится в loop воркера).
- `resolve_promo_source` — чистый парсер start_param → источник атрибуции;
  `resolve_promo_source_from_db` — та же проверка + что код активного промо есть в БД.

Кнопка «Открыть магазин» больше не используется: в тексте сообщения появляется
обычная ссылка на бота (она переживает пересылку и работает в каналах). Ссылка
строится ВНУТРИ fn(api), потому что username бота берётся из get_me().
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from shop.bot.notify import owner_chat_id
from shop.db import catalog_repo, promo_repo
from shop.kit.i18n import t
from shop.messengers.base import MediaRef
from shop.tenant_runtime import (
    max_bot_token,
    max_owner_id,
    telegram_bot_token,
    telegram_owner_id,
    tenant_cache_key,
)

# Ленивый кэш (id, username) по платформе — get_me() не дёргаем на каждую сборку
# (тот же приём, что в buyer_handlers._ME_CACHE).
_ME_CACHE: dict[str, tuple[str, str]] = {}

logger = logging.getLogger("shop.promo")

PROMO_SOURCE_PREFIX = "promo_"

# Формат кода атрибуции после префикса promo_: буквы/цифры/подчёркивание/дефис,
# 1..32 символа (колонка String(32)). Совместим и с generate_code() (promo_<hex8>),
# и с кастомным кодом, который может ввести владелица.
_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

# Кнопка «Открыть магазин» — крупная, одна (SPEC §6.6). Текст — в i18n-словаре.

# Дефолтный текст, если владелица оставила поле пустым, — в i18n (promo.default_text).


# ------------------------------------------------------------------ нормализация кода
def normalize_promo_code(code: Optional[str]) -> str:
    """Привести код атрибуции к канону `promo_<код>`.

    - пусто/нет кода → сгенерировать (promo_<uuid8>);
    - уже с префиксом promo_ → оставить как есть;
    - без префикса → добавить promo_ (SPEC требует, чтобы start_param/Order.source
      содержал префикс promo_ — по нему статистика отличает рассылки от мини-аппа).
    Валидность «хвоста» по символу проверяем здесь же: мусор → генерируем новый.
    """
    raw = (code or "").strip()
    if raw:
        candidate = raw if raw.startswith(PROMO_SOURCE_PREFIX) else PROMO_SOURCE_PREFIX + raw
        tail = candidate[len(PROMO_SOURCE_PREFIX):]
        if _CODE_RE.match(candidate) and tail:
            return candidate
    return promo_repo.generate_code()


def is_promo_code(start_param: Optional[str]) -> bool:
    """Похож ли start_param на промо-код (формат, без обращения к БД)."""
    if not start_param:
        return False
    sp = start_param.strip()
    if not sp.startswith(PROMO_SOURCE_PREFIX):
        return False
    tail = sp[len(PROMO_SOURCE_PREFIX):]
    return bool(tail) and bool(_CODE_RE.match(sp))


def resolve_promo_source(start_param: Optional[str]) -> Optional[str]:
    """Чистый парсер: start_param из initData → значение Order.source или None.

    Возвращает `promo_<код>` (то же, что и start_param) если это валидный ПРОМО-код
    (префикс promo_ + допустимые символы). Иначе None — значит пришли не из рассылки
    (обычный /start, deep-link «shop» и т.п.), и Order.source оставляем дефолтным.

    Проверка «код существует и активен» — в resolve_promo_source_from_db (нужна БД);
    здесь — только формат, поэтому функция синхронная и тестируется без сети/БД.
    """
    if not is_promo_code(start_param):
        return None
    return start_param.strip()


async def resolve_promo_source_from_db(
    session, start_param: Optional[str]
) -> Optional[str]:
    """То же, что resolve_promo_source, но с проверкой активности промо в БД.

    Возвращает `promo_<код>` только если строка PromoMessage с таким code есть и
    is_active=True. Иначе None. Используется при create-order, чтобы атрибутировать
    заказ реальной (ещё активной) рассылкой, а не «мёртвым» кодом из кэша клиента.
    """
    source = resolve_promo_source(start_param)
    if source is None:
        return None
    promo = await promo_repo.get_by_code(session, source)
    if promo is None or not promo.is_active:
        return None
    return source


# ------------------------------------------------------------------ текст (чистый)
def build_promo_text(text: str) -> str:
    """Русский текст промо-сообщения. Пустой/пробельный text → дефолтный.

    Эмодзи допустимы: это текст бота (не i18n-ключи). Лишние пробелы режем, но
    внутренние переносы строк владелицы сохраняем — она сама верстает абзацы.
    """
    body = (text or "").strip()
    return body if body else t("promo.default_text")


# ------------------------------------------------------------------ ссылка (нужен get_me)
async def _get_me_cached(api) -> tuple[str, str]:
    platform = getattr(api, "platform", "") or ""
    cache_key = tenant_cache_key(platform)
    cached = _ME_CACHE.get(cache_key)
    if cached is not None:
        return cached
    me = await api.get_me()
    pair = (str(me[0]), str(me[1]))
    _ME_CACHE[cache_key] = pair
    return pair


async def build_promo_link(api, code: str) -> str:
    """Ссылка на бота платформы с deep-link `startapp=<код>`.

    - Telegram: `https://t.me/<bot_username>?startapp=<код>` — открывает Main Mini App
      бота и передаёт start_param (официальный deep-link Telegram);
    - MAX: `https://max.ru/<bot_username>?startapp=<код>`.
    Имя бота берём из get_me() (кэшируется), поэтому ссылка всегда актуальная.
    Если username неизвестен — возвращаем пустую строку (ссылка не добавляется).
    """
    platform = getattr(api, "platform", "") or ""
    _id, username = await _get_me_cached(api)
    uname = (username or "").strip().lstrip("@")
    if not uname:
        return ""
    sp = (code or "").strip()
    base = "https://max.ru" if platform == "max" else "https://t.me"
    return f"{base}/{uname}?startapp={sp}" if sp else f"{base}/{uname}"


def build_promo_message(text: str, link: str) -> str:
    """Текст промо + строка с рабочей ссылкой на бота (вместо кнопки)."""
    body = build_promo_text(text)
    if not link:
        return body
    return f"{body}\n\n{t('promo.link_line', link=link)}"


def build_promo_link_from_username(username: str, code: str, platform: str) -> str:
    """Ссылка на бота без get_me(): usernameKnown из токена/настроек (см. build_promo_link).

    Нужна сборкам, которые выполняются ВНЕ loop воркера (HTTP-луп), где адаптера нет.
    Пустой username → пустая строка (ссылка не добавляется), как в build_promo_link.
    """
    uname = (username or "").strip().lstrip("@")
    if not uname:
        return ""
    sp = (code or "").strip()
    base = "https://max.ru" if platform == "max" else "https://t.me"
    return f"{base}/{uname}?startapp={sp}" if sp else f"{base}/{uname}"

# ------------------------------------------------------------------ товарное промо: блоки
# Блоки сообщения (всё включено по умолчанию). Владелец может отключить любой:
# media — фото/видео товара, description — описание, phone — телефон из настроек,
# link — подпись со ссылкой на магазин.
PROMO_SECTIONS = ("media", "description", "phone", "link")

# Лимит медиа в одном сообщении: Telegram sendMediaGroup ≤ 10 элементов.
TG_MEDIA_GROUP_LIMIT = 10


def normalize_sections(raw: Any) -> list[str]:
    """Список включённых блоков → канон: только известные, без дублей, в фикс. порядке."""
    if not isinstance(raw, list):
        return list(PROMO_SECTIONS)
    wanted = {str(x).strip().lower() for x in raw}
    out = [s for s in PROMO_SECTIONS if s in wanted]
    return out or list(PROMO_SECTIONS)


def _product_gallery(product) -> list:
    """Галерея товара для промо: фото/видео самого товара (без постеров и фасовок)."""
    return [
        m for m in getattr(product, "media", [])
        if not getattr(m, "is_broken", False)
        and getattr(m, "variant_id", None) is None
        and not getattr(m, "is_poster", False)
    ]


def promo_description(promo, product) -> str:
    """Описание для товарного промо: правка владелицы или описание товара."""
    override = str(getattr(promo, "description_override", "") or "").strip()
    if override:
        return override
    return str(getattr(product, "description", "") or "").strip()


async def _load_product(session, product_id: Optional[int]):
    """Товар с галереей (или None)."""
    if product_id is None:
        return None
    from shop.db.models import Product
    stmt = (
        select(Product)
        .where(Product.id == int(product_id))
        .options(selectinload(Product.media))
    )
    return (await session.scalars(stmt)).first()


async def _contact_phone(session) -> str:
    """Телефон для связи из настроек магазина (пусто, если не задан)."""
    from shop.db.models import Setting
    s = await session.get(Setting, "settings")
    val = (s.value if s else {}) or {}
    return str(val.get("contact_phone") or "").strip()


async def build_product_promo_parts(session, promo, *, code: str, link: str) -> dict:
    """Собрать части товарного промо: медиа-список, описание, телефон, подпись.

    Возвращает {"media": [MediaRef...], "text": str} — всё, что нужно оркестратору
    для отправки. Пустые блоки автоматически пропускаются: нет медиа — не шлём,
    нет телефона в настройках — строки телефона нет, описание пустое — нет блока.
    """
    product = await _load_product(session, getattr(promo, "product_id", None))
    if product is None:
        return {"media": [], "text": build_promo_message(promo.text, link)}

    sections = set(normalize_sections(getattr(promo, "sections", None)))
    excluded = {int(i) for i in (getattr(promo, "excluded_media_ids", None) or [])}

    media: list[MediaRef] = []
    if "media" in sections:
        for m in _product_gallery(product):
            if int(m.id) in excluded:
                continue
            media.append(MediaRef(
                kind=getattr(m, "kind", "photo") or "photo",
                tg_file_id=getattr(m, "tg_file_id", None),
                max_token=getattr(m, "max_token", None),
                messenger_mid=getattr(m, "messenger_mid", None),
            ))

    lines: list[str] = []
    if "description" in sections:
        desc = promo_description(promo, product)
        if desc:
            lines.append(f"{product.title}\n{desc}")
    if "phone" in sections:
        phone = await _contact_phone(session)
        if phone:
            lines.append(t("promo.phone_line", phone=phone))
    if "link" in sections and link:
        lines.append(t("promo.shop_link_line", link=link))
    text = "\n\n".join(lines) if lines else build_promo_text("")
    return {"media": media, "text": text}


async def promo_has_media(session, promo) -> bool:
    """Есть ли у промо хотя бы одно медиа (для проверки перед созданием/отправкой).

    Правило: промо-сообщения без медиа неэффективны и НЕ отправляются.
    - товарное промо (product_id задан): в галерее товара есть unintegrated
      медиа (с учётом sections и excluded_media_ids);
    - классическое промо: задан cover_media_id и обложка не битая.
    Возвращает True, если медиа есть.
    """
    product_id = getattr(promo, "product_id", None)
    if product_id is not None:
        product = await _load_product(session, product_id)
        if product is None:
            return False
        sections = set(normalize_sections(getattr(promo, "sections", None)))
        excluded = {int(i) for i in (getattr(promo, "excluded_media_ids", None) or [])}
        if "media" not in sections:
            return False
        return any(
            int(m.id) not in excluded
            for m in _product_gallery(product)
        )
    cover_id = getattr(promo, "cover_media_id", None)
    if cover_id is None:
        return False
    cover = await catalog_repo.get_media(session, cover_id)
    if cover is None or getattr(cover, "is_broken", False):
        return False
    return True


# ------------------------------------------------------------------ медиа-обложка → MediaRef
async def _load_cover_ref(session, cover_media_id: Optional[int]) -> Optional[MediaRef]:
    """По cover_media_id собрать MediaRef для отправки (или None, если обложки нет).

    MediaRef — frozen-датакласс (простые данные), его безопасно передать в loop
    воркера. Если у строки медиа нет идентификатора нужной платформы, оркестратор
    откатится на send_text (кнопка важнее обложки — SPEC §6.6).
    """
    if cover_media_id is None:
        return None
    media = await catalog_repo.get_media(session, cover_media_id)
    if media is None or getattr(media, "is_broken", False):
        return None
    return MediaRef(
        kind=getattr(media, "kind", "photo") or "photo",
        tg_file_id=getattr(media, "tg_file_id", None),
        max_token=getattr(media, "max_token", None),
    )


def _platform_media(ref: Optional[MediaRef], platform: str) -> Optional[MediaRef]:
    """Оставить MediaRef, только если у него есть идентификатор этой платформы."""
    if ref is None:
        return None
    if platform == "max":
        return ref if ref.max_token else None
    return ref if ref.tg_file_id else None


def _platform_filter(refs: list[MediaRef], platform: str) -> list[MediaRef]:
    """Отфильтровать список медиа под платформу (для send_media_group)."""
    out = []
    for r in refs:
        if platform == "max":
            if r.max_token:
                out.append(r)
        else:
            if r.tg_file_id:
                out.append(r)
    return out


# ------------------------------------------------------------------ досбор медиа для платформы
async def _ensure_platform_media(
    media: list[MediaRef], platform: str
) -> list[MediaRef]:
    """Гарантировать, что у каждого медиа есть идентификатор платформы.

    Для «чужих» медиа (например у Telegram-отправки есть только max_token, а
    tg_file_id пуст — файл загружен только в MAX) скачиваем байты из одного
    мессенджера и заливаем в другой через сервер. Telegram НЕ принимает MAX-
    токены как медиа — без этого шага промо в Telegram теряло фото целиком.
    Иммутабельные MediaRef не меняем: возвращаем НОВЫЙ список с дополненными
    полями. Ошибку скачивания/загрузки гасим: медиа остаётся без идентификатора
    платформы и будет пропущено фильтром (никогда не шлём текст вместо фото).
    """
    from shop.media.upload import _fetch_media_bytes, _mirror_to_max, _mirror_to_tg

    out: list[MediaRef] = []
    for r in media:
        if platform == "telegram" and not r.tg_file_id and r.max_token:
            try:
                data = await _fetch_media_bytes(r, None, kind=r.kind)
                if data:
                    mirrored = await _mirror_to_tg(data, f"promo{r.max_token[:12]}", r.kind)
                    if mirrored and mirrored.get("tg_file_id"):
                        out.append(MediaRef(
                            kind=r.kind, tg_file_id=mirrored["tg_file_id"],
                            max_token=r.max_token, messenger_mid=r.messenger_mid,
                        ))
                        continue
            except Exception:  # noqa: BLE001 — досбор не критичен, медиа просто пропустим
                logger.warning("promo: не удалось доснять TG-копию медиа (max_token)",
                               exc_info=True)
        elif platform == "max" and not r.max_token and r.tg_file_id:
            try:
                from shop.media.proxy import fetch_tg_bytes
                from shop.messengers.telegram import TelegramAdapter

                adapter = TelegramAdapter()
                try:
                    data = await fetch_tg_bytes(adapter.bot, r.tg_file_id)
                finally:
                    await adapter.close()
                if data:
                    mirrored = await _mirror_to_max(data, f"promo{r.tg_file_id[:12]}")
                    if mirrored and mirrored.get("max_token"):
                        out.append(MediaRef(
                            kind=r.kind, tg_file_id=r.tg_file_id,
                            max_token=mirrored["max_token"],
                            messenger_mid=mirrored.get("messenger_mid"),
                        ))
                        continue
            except Exception:  # noqa: BLE001
                logger.warning("promo: не удалось доснять MAX-копию медиа (tg_file_id)",
                               exc_info=True)
        out.append(r)
    return out


# ------------------------------------------------------------------ оркестратор: отправить мне
def _platform_enabled(platform: str) -> bool:
    """Включена ли платформа: есть токен и owner-id (иначе некому слать)."""
    if platform == "max":
        return bool(max_bot_token() and max_owner_id())
    return bool(telegram_bot_token() and telegram_owner_id())


async def send_promo_to_owner(dispatcher, database, *, promo_id: int) -> bool:
    """Отправить промо-сообщение владелице на обе включённые платформы (SPEC §6.6 «Отправить мне»).

    Владелица получит готовое сообщение и перешлёт/закрепит его где нужно.
    Возвращает True, если удалось поставить задачу хотя бы на одну включённую платформу.

    Два вида промо:
    - товарное (product_id задан): блоки собираются в build_product_promo_parts
      (медиа товара, описание, телефон, подпись со ссылкой) и уходят в loop воркера;
    - классическое: текст + опциональная обложка (прежнее поведение).

    Отправка — ТОЛЬКО через dispatcher.submit_notify (не слать прямо из HTTP-лупа):
    fn(api) исполнится в loop воркера, где живёт адаптер.
    """
    async with database.session() as session:
        promo = await promo_repo.get(session, promo_id)
        if promo is None:
            logger.warning("promo send-me: промо id=%s НЕ найдено в БД", promo_id)
            return False
        code = promo.code
        if getattr(promo, "product_id", None) is not None:
            # Товарное промо: link строим из get_me() внутри fn (там есть адаптер),
            # поэтому части собираются лениво — в fn(api).
            product_parts = True
            text = None
            cover_ref = None
        else:
            product_parts = False
            text = build_promo_text(promo.text)
            cover_ref = await _load_cover_ref(session, promo.cover_media_id)

    delivered_any = False
    for platform in ("telegram", "max"):
        if not _platform_enabled(platform):
            logger.info("promo send-me: платформа=%s отключена (нет токена/owner-id)", platform)
            continue
        chat_id = owner_chat_id(platform)

        if product_parts:
            def _make_fn(chat_id_=chat_id, code_=code, platform_=platform):
                async def _fn(api):
                    # Каждый шаг — под своим except: одна упавшая часть (ссылка,
                    # БД, альбом медиа) НЕ должна убивать всю отправку на платформу.
                    # Прод-баг: «отправить мне» до Max доходит, в Telegram — нет,
                    # причём без единой записи в логе (ошибка гасилась воркером).
                    try:
                        link = await build_promo_link(api, code_)
                    except Exception:  # noqa: BLE001
                        logger.exception("promo: build_promo_link упал (%s) — без ссылки", platform_)
                        link = ""
                    try:
                        # Сборка требует БД (товар, настройки) — открываем сессию здесь.
                        async with database.session() as session:
                            promo = await promo_repo.get(session, promo_id)
                            if promo is None:
                                return ""
                            parts = await build_product_promo_parts(
                                session, promo, code=code_, link=link,
                            )
                    except Exception:  # noqa: BLE001
                        # Сборка частей упала: НЕ шлём текст вместо фото — это
                        # было бы промо без медиа. Логируем сбой.
                        logger.exception(
                            "promo: сборка частей упала (%s) — сообщение НЕ отправлено",
                            platform_,
                        )
                        return ""
                    # Доснять копии медиа, которых нет на этой платформе (MAX↔TG
                    # через сервер), прежде чем фильтровать под платформу.
                    parts["media"] = await _ensure_platform_media(
                        parts["media"], platform_
                    )
                    refs = _platform_filter(parts["media"], platform_)[:TG_MEDIA_GROUP_LIMIT]
                    if not refs:
                        # Медиа на этой платформе нет: НЕ шлём текст вместо фото.
                        # (Проверка «есть ли медиа» выполнена при создании промо;
                        # если до сюда дошло — это авария, сообщаем о ней.)
                        logger.error(
                            "promo: для %s не прикрепилось ни одного медиа — "
                            "сообщение НЕ отправлено (промо без медиа неэффективно)",
                            platform_,
                        )
                        return ""
                    try:
                        mid = await api.send_media_group(chat_id_, refs, caption=parts["text"])
                        if not mid:
                            # Адаптер молча не отправил альбом — это НЕ успех:
                            # поднимаем ошибку, чтобы воркер записал сбой.
                            raise RuntimeError("send_media_group не отправил альбом")
                        return mid
                    except Exception:  # noqa: BLE001 — альбом не ушёл
                        # Альбом не ушёл: НЕ подменяем текстом. Логируем сбой.
                        logger.exception(
                            "promo: send_media_group упал для %s — сообщение НЕ отправлено",
                            platform_,
                        )
                        return ""
                return _fn
        else:
            media = _platform_media(cover_ref, platform)

            def _make_fn(chat_id_=chat_id, text_=text, code_=code, media_=media, platform_=platform):
                async def _fn(api):
                    try:
                        link = await build_promo_link(api, code_)
                    except Exception:  # noqa: BLE001
                        logger.exception("promo: build_promo_link упал (%s) — без ссылки", platform_)
                        link = ""
                    body = build_promo_message(text_, link)
                    # Классическое промо: обложка обязательна (проверка при
                    # создании). Если обложки нет или она не ушла — НЕ шлём текст,
                    # логируем сбой.
                    if media_ is None:
                        logger.error(
                            "promo: для %s нет обложки — сообщение НЕ отправлено "
                            "(промо без медиа неэффективно)",
                            platform_,
                        )
                        return ""
                    try:
                        mid = await api.send_media(chat_id_, media_, caption=body)
                        if mid:
                            return mid
                    except Exception:  # noqa: BLE001 — обложка не ушла
                        logger.exception(
                            "promo: send_media упал для %s — сообщение НЕ отправлено",
                            platform_,
                        )
                    return ""
                return _fn

        submit = getattr(dispatcher, "submit_notify", None)
        if not callable(submit):
            logger.warning("promo send-me: у диспетчера нет submit_notify (%s)", platform)
            continue
        ok = bool(submit(platform, _make_fn()))
        logger.info("promo send-me: платформа=%s submitted=%s", platform, ok)
        if ok:
            delivered_any = True

    return delivered_any


# ------------------------------------------------------------------ оркестратор: MAX-публикация
async def publish_to_max_targets(dispatcher, database, *, promo_id: int) -> dict:
    """Запостить и закрепить промо в каждый MAX-чат из явного списка (SPEC §6.6).

    Для каждого target с platform=="max": submit_notify → в loop воркера send_text (или
    send_media, если у обложки есть max_token) в chat_id, затем pin на полученный mid.
    Массовой рассылки НЕТ — только целевые чаты, которых владелица добавила руками
    (бот должен быть админом там).

    Возвращает сводку {"sent": int, "pinned": int, "errors": [str, ...]}:
      sent   — сколько заявок на публикацию успешно поставлено в очередь воркера;
      pinned — сколько из них заявлено с закреплением;
      errors — причины, по которым заявка НЕ ушла (нет воркера/очередь переполнена/
               пустой chat_id). Сетевые ошибки самой отправки логируются в воркере.

    Реальные mid/пост-факт закрепления сохраняет в target сам воркер (см. _fn, он
    вызывает promo_repo.update_target в loop воркера через свою сессию БД — но чтобы
    не тянуть БД-зависимость в воркер из чистого сервиса, пишем сводку по заявкам).
    """
    async with database.session() as session:
        promo = await promo_repo.get(session, promo_id)
        if promo is None:
            return {"sent": 0, "pinned": 0, "errors": ["промо не найдено"]}
        text = build_promo_text(promo.text)
        code = promo.code
        cover_ref = await _load_cover_ref(session, promo.cover_media_id)
        targets = [dict(t) for t in (promo.targets or []) if isinstance(t, dict)]

    max_targets = [t for t in targets if t.get("platform") == "max"]
    sent = 0
    pinned = 0
    errors: list[str] = []

    submit = getattr(dispatcher, "submit_notify", None)
    if not callable(submit):
        return {"sent": 0, "pinned": 0, "errors": ["диспетчер недоступен"]}

    for t in max_targets:
        chat_id = str(t.get("chat_id") or "").strip()
        if not chat_id:
            errors.append("у MAX-чата пустой chat_id")
            continue
        want_pin = bool(t.get("pinned", True))
        media = _platform_media(cover_ref, "max")

        def _make_fn(chat_id_=chat_id, text_=text, code_=code, media_=media, want_pin_=want_pin):
            async def _fn(api):
                link = await build_promo_link(api, code_)
                body = build_promo_message(text_, link)
                if media_ is not None:
                    mid = await api.send_media(chat_id_, media_, caption=body)
                else:
                    mid = await api.send_text(chat_id_, body)
                if want_pin_ and mid:
                    await api.pin(chat_id_, str(mid))
                return mid or ""
            return _fn

        if bool(submit("max", _make_fn())):
            sent += 1
            if want_pin:
                pinned += 1
        else:
            errors.append(f"не удалось поставить в очередь чат {chat_id}")

    return {"sent": sent, "pinned": pinned, "errors": errors}
