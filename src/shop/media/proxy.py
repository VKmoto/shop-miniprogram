"""Прокси GET /media/{id} (Этап 3): свежие байты/ссылка по хранимому идентификатору.

Проблема, которую решает слой: медиа физически в мессенджерах. Мини-апп просит
`/media/{id}` (см. api/serialize.media_ref → thumbnail_url), а у нас в БД только
tg_file_id / max_token. Значит на каждый запрос нужно:

    ProductMedia из БД  →  plan_source (чистая функция)  →  выгрузка:
        TG  — get_file → скачать file_path с сервера Telegram (байты);
        MAX — ссылки протухают (expires), поэтому отдаём 302 на свежий URL.

Разделение для тестов:
- `plan_source` — ЧИСТАЯ: mode tg_file / max_token / missing, без сети;
- `fetch_tg_bytes` / `fetch_max_url` — тонкие сетевые helpers: принимают объект
  (bot / client) и вызываются через зависимости, поэтому в тестах подменяются
  фейковыми колбэками — реальная сеть в unit-тестах не дёргается вообще;
- `fetch_media_bytes` — оркестратор: своя сессия БД + план + helper + кэш.

Хенддер aiohttp — ОДНА тонкая функция поверх fetch_media_bytes (пример сигнатуры
в финальном отчёте; в handlers.py его вставляет владелец).
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence, Union

from aiohttp.web import AppKey

from shop.db import catalog_repo
from shop.media.limits import detect_content_type
from shop.tenant_runtime import tenant_cache_key

logger = logging.getLogger("shop.media.proxy")

# Ключ приложения для MediaDeps. Живёт здесь (а не в main/handlers), чтобы
# handlers.py и main.py использовали ОДИН и тот же объект ключа: AppKey
# сравнивается по идентичности, два разных AppKey("media_deps") — разные ключи.
MEDIA_DEPS_KEY = AppKey("media_deps")


def _media_key(media_id: int) -> str:
    return tenant_cache_key(f"media:{media_id}")


def _url_key(media_id: int, platform: str, kind: str) -> str:
    return tenant_cache_key(f"url:{media_id}:{platform}:{kind}")


def _chat_key(message_id: int) -> str:
    return tenant_cache_key(f"chat:{message_id}")

# Кэш скачанных TG-байт: media_id -> (истёк_в, data, content_type).
# TTL короткий: файл по file_id неизменен, но держать 10 МБ × N в памяти
# подолгу не стоит; 5 минут сглаживают «карusel» одного товара.
_TG_CACHE_TTL_S = 300.0
_TG_CACHE_MAX = 64
_tg_cache: dict[str, tuple[float, bytes, str]] = {}

# Строки, для которых уже пытались создать сообщение-носитель (не чаще раза
# за процесс: иначе каждый показ фото спамил бы чат владелицы).
_heal_attempted: set[str] = set()

# mid, которые мы восстановили в этом процессе. Даже если запись в БД не дойдёт,
# следующий показ того же видео в этом контейнере найдёт сообщение-носитель.
_mid_cache: dict[str, str] = {}
# Видео-токены, найденные в сообщениях (они отличаются от токена /uploads).
_video_token_cache: dict[str, str] = {}
# Ссылки MAX, полученные за последние ~1.5 минуты: каждое обращение к API стоит
# около секунды, а у товара бывает 5-10 фото — без кэша карточка открывалась
# секундами. Ссылки короткоживущие, поэтому TTL небольшой.
_URL_CACHE_TTL_S = 90.0
_url_cache: dict[str, tuple[float, str]] = {}

# Глобальные ограничители параллельности (на процесс):
#  - видеопотоки: каждый занимает полосу и задачу, 3 — компромисс для 4-5 человек;
#  - прогрев ссылок: не душим MAX API и канал фоновыми запросами;
#  - вызовы MAX API ограничиваем в самом клиенте (max_client.MaxAPI).
MAX_WARM_PARALLEL = 4

# Аварийный потолок одновременных видеопотоков на процесс. Это НЕ лимит «на
# пользователя» (медиа-эндпоинт без авторизации и не знает, чей это поток), а
# защита от перегрузки: при превышении отвечаем быстрым 503, а не очередью.
MAX_CONCURRENT_STREAMS = 8
# Если клиент столько секунд не читает поток, считаем, что он ушёл (пауза,
# свайп, свёрнутое приложение), и обрываем — иначе поток висит минутами.
STREAM_IDLE_TIMEOUT_S = 8.0
# Потолок скорости одного видеопотока. Без него мы отдаём 7-8 МБ/с: сервер
# считает поток завершённым за пару секунд (байты приняты буфером ядра), а
# телефон ещё десятки секунд разгружает очередь — и любой новый запрос ждёт.
# 3 МБ/с с запасом хватает для 720p и держит канал отзывчивым.
STREAM_MAX_BYTES_PER_SEC = 3 * 1024 * 1024

_active_streams = 0
_stream_bytes_total = 0
_stream_metrics_logged_at = 0.0


def try_acquire_stream() -> bool:
    """Занять слот видеопотока. False — уже максимум, отвечаем 503."""
    global _active_streams
    if _active_streams >= MAX_CONCURRENT_STREAMS:
        return False
    _active_streams += 1
    return True


def release_stream(bytes_sent: int = 0) -> None:
    """Освободить слот и раз в минуту записать метрику в лог."""
    global _active_streams, _stream_bytes_total, _stream_metrics_logged_at
    _active_streams = max(0, _active_streams - 1)
    _stream_bytes_total += max(0, bytes_sent)
    current = time.monotonic()
    if current - _stream_metrics_logged_at >= 60.0:
        _stream_metrics_logged_at = current
        logger.info(
            "видео: активно потоков %s, отдано всего %.1f МБ",
            _active_streams, _stream_bytes_total / 1024 / 1024,
        )


def reset_stream_slots() -> None:
    """Только для тестов: вернуть счётчики в исходное состояние."""
    global _active_streams, _stream_bytes_total, _stream_metrics_logged_at
    _active_streams = 0
    _stream_bytes_total = 0
    _stream_metrics_logged_at = 0.0

_warm_lock: Any = None


def _warm_semaphore() -> Any:
    import asyncio

    global _warm_lock
    if _warm_lock is None:
        _warm_lock = asyncio.Semaphore(MAX_WARM_PARALLEL)
    return _warm_lock


def _cache_url(media_id: int, platform: str, kind: str, url: str) -> None:
    """Запомнить ссылку MAX на ~1.5 минуты (у неё есть свой срок жизни)."""
    if len(_url_cache) > 512:
        _url_cache.clear()
    _url_cache[_url_key(media_id, platform, kind)] = (time.monotonic() + _URL_CACHE_TTL_S, url)


def clear_cache() -> None:
    """Полностью очистить кэш TG-байт (для тестов и админ-перезагрузки)."""
    _tg_cache.clear()


@dataclass(frozen=True)
class RedirectInfo:
    """Для MAX: редирект на свежую (короткоживущую) ссылку мессенджера."""
    url: str
    content_type: str = ""


@dataclass(frozen=True)
class StreamInfo:
    """Видео MAX: отдаём потоком, не дожидаясь полной загрузки.

    Раньше сервер сначала скачивал весь ролик (2–3 с), потом отдавал первый
    байт — плеер стартовал медленно. Теперь байты идут по мере поступления.
    """
    url: str


async def stream_remote(request: Any, url: str, media_id: int | None = None) -> Any:
    """Проксировать видео потоком, поддерживая Range от клиента.

    Возвращает готовый StreamResponse aiohttp. Сессия живёт до конца генератора
    (закрывается в finally), поэтому память не растёт на размер файла.

    Одновременные видеопотоки не ограничиваем: мобильный браузер держит
    соединение открытым даже на паузе, и семафор превращал такие «зомби» в
    очередь, из-за которой следующее видео не стартовало. Вместо лимита —
    таймаут записи: если клиент перестал читать, поток обрывается.
    """
    import aiohttp
    import time
    from aiohttp import web

    from shop.kit.tls import cached_ssl_context

    headers = {}
    range_header = request.headers.get("Range")
    if range_header:
        headers["Range"] = range_header
    timeout = aiohttp.ClientTimeout(total=None, connect=20, sock_read=120)
    started = time.monotonic()
    sent = 0
    if not try_acquire_stream():
        return web.Response(
            status=503,
            headers={"Retry-After": "2"},
            text="Видео сейчас перегружено, попробуйте ещё раз через пару секунд",
        )
    try:
        session = aiohttp.ClientSession(
            timeout=timeout, connector=aiohttp.TCPConnector(ssl=cached_ssl_context()),
        )
        try:
            upstream = await session.get(url, headers=headers)
        except Exception:
            await session.close()
            raise
        if upstream.status >= 400:
            upstream.release()
            await session.close()
            return web.Response(status=404, text="Видео недоступно")

        response = web.StreamResponse(
            status=upstream.status,
            headers={
                "Content-Type": upstream.headers.get("Content-Type", "video/mp4"),
                "Accept-Ranges": "bytes",
                "Cache-Control": "public, max-age=86400, immutable",
            },
        )
        for name in ("Content-Length", "Content-Range"):
            value = upstream.headers.get(name)
            if value:
                response.headers[name] = value
        try:
            await response.prepare(request)
        except (ConnectionResetError, RuntimeError):
            # Плеер/браузер закрыл соединение ещё до отправки заголовков
            # (быстрый свайп, уход с экрана). Это норма, а не ошибка сервера:
            # закрываем апстрим и выходим без стектрейса в логе.
            upstream.release()
            await session.close()
            logger.debug("видео %s: клиент ушёл до начала отдачи", media_id)
            return web.Response(status=204)
        except Exception:
            upstream.release()
            await session.close()
            raise
        try:
            pace_started = time.monotonic()
            async for chunk in upstream.content.iter_chunked(64 * 1024):
                # Клиент перестал читать (пауза/свайп/уход) — запись встаёт в
                # TCP-очередь и может висеть минутами. Ждём ограниченно.
                await asyncio.wait_for(response.write(chunk), timeout=STREAM_IDLE_TIMEOUT_S)
                sent += len(chunk)
                # Держим заданную скорость: спим, если убежали вперёд графика.
                elapsed = time.monotonic() - pace_started
                due = sent / STREAM_MAX_BYTES_PER_SEC
                if due > elapsed:
                    await asyncio.sleep(min(due - elapsed, 0.25))
        except asyncio.TimeoutError:
            logger.info(
                "видео %s: клиент не читает, поток оборван после %.1f МБ",
                media_id, sent / 1024 / 1024,
            )
        except (ConnectionResetError, RuntimeError):
            # Плеер закрыл соединение — это норма: просто прекращаем качать.
            logger.debug("видео %s: клиент закрыл поток после %s байт", media_id, sent)
        finally:
            upstream.release()
            await session.close()
        elapsed = time.monotonic() - started
        if sent and (elapsed > 2.0 or sent > 2 * 1024 * 1024):
            speed = (sent / 1024 / 1024) / max(elapsed, 0.001)
            logger.info(
                "видео %s: %.1f МБ за %.1f с (%.2f МБ/с)",
                media_id if media_id is not None else "?",
                sent / 1024 / 1024, elapsed, speed,
            )
        return response
    finally:
        release_stream(sent)


async def fetch_remote_bytes(url: str) -> Optional[bytes]:
    """Запасной путь: скачать файл по прямой ссылке (не используется для видео).

    Видео MAX отдаём 302 прямо на CDN, чтобы трафик шёл мимо нашего сервера.
    Функция оставлена для случаев, когда редирект невозможен.
    """
    import aiohttp

    from shop.kit.tls import cached_ssl_context

    try:
        timeout = aiohttp.ClientTimeout(total=180)
        connector = aiohttp.TCPConnector(ssl=cached_ssl_context())
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
            async with session.get(url) as resp:
                if resp.status >= 400:
                    logger.warning("видео: CDN ответил %s на %s", resp.status, url[:80])
                    return None
                return await resp.read()
    except Exception as exc:  # noqa: BLE001 — сеть/CDN может подвести
        logger.warning("видео: не удалось скачать ролик (%s)", exc)
        return None


# ------------------------------------------------------------------ план (чистая)
def plan_source(media: Any, platform: str) -> dict:
    """Куда идти за байтами для этой строки медиа. ЧИСТАЯ функция, без сети.

    media — ORM-объект ProductMedia ИЛИ dict с ключами tg_file_id/max_token/
    is_broken (прокси иногда получает уже «распарсенное»).
    platform — платформа смотрящего ("telegram" | "max").

    Возвращает:
        {"mode": "tg_file",   "file_id": "..."}   — качаем с Telegram;
        {"mode": "max_token", "token": "..."}     — редирект на свежий URL MAX;
        {"mode": "missing"}                        — бито/нечего показывать.
    Приоритет: родной источник платформы, затем любой доступный (например,
    товар загружен только в TG — покупателю в MAX тоже покажем TG-байты).
    """
    def _get(key: str) -> Any:
        if isinstance(media, dict):
            return media.get(key)
        return getattr(media, key, None)

    if _get("is_broken"):
        return {"mode": "missing"}

    tg_file_id = _get("tg_file_id")
    max_token = _get("max_token")
    mid = _get("messenger_mid")

    if platform == "max":
        if max_token:
            return {"mode": "max_token", "token": str(max_token)}
        # Бывает, что токена нет, а сообщение-носитель есть (так вышло у видео,
        # загруженного прямой загрузкой): ссылку всё равно достанем по mid.
        if mid and not tg_file_id:
            return {"mode": "max_token", "token": ""}
        if tg_file_id:
            return {"mode": "tg_file", "file_id": str(tg_file_id)}
    else:  # telegram и всё остальное — считаем TG-родным
        if tg_file_id:
            return {"mode": "tg_file", "file_id": str(tg_file_id)}
        if max_token:
            return {"mode": "max_token", "token": str(max_token)}
        if mid:
            return {"mode": "max_token", "token": ""}

    return {"mode": "missing"}


# ------------------------------------------------------------------ TG: байты
async def fetch_tg_bytes(bot: Any, file_id: str) -> bytes:
    """Скачать файл Telegram по file_id через aiogram Bot.

    Путь aiogram 3: Bot.get_file(file_id) → File.file_path, затем
    Bot.download_file(file_path) → BinaryIO (BytesIO). URL собирается сам
    сессией бота (api.file_url(token, file_path)) — руками его не склеиваем.

    bot — ЛЮБОЙ объект с методами get_file/download_file: в тестах подаём
    фейк, сеть не дёргается.
    """
    tg_file = await bot.get_file(file_id)
    file_path = getattr(tg_file, "file_path", None)
    if not file_path:
        raise RuntimeError("Telegram не вернул file_path для file_id")
    stream = await bot.download_file(file_path)
    if stream is None:
        raise RuntimeError("download_file вернул пустой поток")
    if hasattr(stream, "getvalue"):        # io.BytesIO — обычный путь
        return stream.getvalue()
    data = stream.read()                    # запасной: любой BinaryIO
    if isinstance(data, str):
        data = data.encode()
    return data


# ------------------------------------------------------------------ MAX: ссылка
def _pick_video_url(resp: Any) -> Optional[str]:
    """URL из ответа GET /videos/{token}.

    MAX отдаёт ссылки во вложенном объекте `urls`:
        {"token": "…", "urls": {"mp4_1080": "…", "mp4_720": "…", "hls": "…"}}
    Раньше здесь искали плоское `url`, поэтому видео не находилось никогда.
    """
    if not isinstance(resp, dict):
        return None
    data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
    urls = data.get("urls")
    if isinstance(urls, dict):
        for key in ("mp4_720", "mp4_1080", "mp4_480", "mp4_360", "mp4_240", "mp4_144", "hls"):
            value = urls.get(key)
            if isinstance(value, str) and value.startswith("http"):
                return value
    for key in ("url", "videoUrl", "video_url"):
        v = data.get(key)
        if isinstance(v, str) and v.startswith("http"):
            return v
    return None


def _pick_attachment_url(
    messages: list[dict], token: str, kind: str = "photo"
) -> Optional[str]:
    """Из массива сообщений GET /messages взять ссылку на вложение.

    Формат (docs-api GET /messages / объект Update):
        {"type":"image"|"video","payload":{"token":…,"url":…,"expires":…}}
    Для видео `url` появляется в payload уже после отправки сообщения —
    это штатный способ получить ссылку (и он же дублируется в GET /videos).

    Токен в payload сообщения НЕ обязан совпадать с токеном из POST /uploads:
    MAX хранит вложения под своим идентификатором (проверено на проде). Поэтому
    сначала ищем точное совпадение, затем — вложение НУЖНОГО ТИПА с url
    (для видео раньше смотрели только image и ролик «терялся»).
    """
    wanted = {"video"} if kind == "video" else {"image", "photo"}
    exact: Optional[str] = None
    same_kind: Optional[str] = None
    any_url: Optional[str] = None
    shapes: list[str] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        body = msg.get("body") if isinstance(msg.get("body"), dict) else msg
        for att in body.get("attachments") or []:
            if not isinstance(att, dict):
                continue
            payload = att.get("payload")
            if not isinstance(payload, dict):
                continue
            shapes.append(f"{att.get('type')}:{sorted(payload.keys())[:6]}")
            url = payload.get("url") or payload.get("downloadUrl")
            usable = isinstance(url, str) and url.startswith("http")
            if not usable:
                continue
            if payload.get("token") == token and exact is None:
                exact = url
            if str(att.get("type") or "") in wanted and same_kind is None:
                same_kind = url
            if any_url is None:
                any_url = url
    if exact:
        return exact
    if same_kind:
        logger.info("MAX: ссылка на %s взята из сообщения без совпадения токена", kind)
        return same_kind
    if any_url:
        logger.info("MAX: ссылка на %s взята из вложения другого типа", kind)
        return any_url
    if shapes:
        logger.warning("MAX: в сообщении нет url, вложения: %s", shapes[:4])
    return None


async def fetch_max_url(
    client: Any,
    token: str,
    *,
    message_ids: Optional[list[str]] = None,
    kind: str = "photo",
) -> Optional[str]:
    """Свежая ссылка MAX по токену вложения. None — если получить не удалось.

    Источники (по документации dev.max.ru):
    1) GET /messages по message_ids — вложение с payload.url (и для фото, и для
       видео). Плюс GET /messages/{id} — одиночное сообщение: иногда только оно
       отдаёт url видео.
    2) GET /videos/{token} — прямая ссылка, только для ВИДЕО.
    client — ЛЮБОЙ объект с get_messages/_request: в тестах подаём фейк.
    """
    getter = getattr(client, "get_messages", None)
    if callable(getter) and message_ids:
        try:
            messages = await getter(message_ids)
        except Exception:
            messages = []
        url = _pick_attachment_url(messages or [], token, kind)
        if url:
            return url

        # запасной путь: одиночное сообщение (по докам отдаёт url вложения)
        request = getattr(client, "_request", None)
        if callable(request) and messages:
            for mid in list(message_ids)[:2]:
                try:
                    resp = await request("GET", f"/messages/{mid}")
                except Exception:
                    continue
                single = resp.get("message") if isinstance(resp, dict) else None
                if isinstance(single, dict):
                    url = _pick_attachment_url([single], token, kind)
                    if url:
                        logger.info("MAX: ссылка на %s найдена в одиночном сообщении", kind)
                        return url
        if messages:
            logger.warning(
                "MAX: сообщение %s найдено, но ссылки нет (вложения: %s)",
                list(message_ids)[:2], _attachment_shape(messages),
            )

    if kind != "video" or not token:
        return None

    request = getattr(client, "_request", None)
    if callable(request):
        try:
            resp = await request("GET", f"/videos/{token}")
        except Exception:
            resp = None
        url = _pick_video_url(resp)
        if url:
            return url
    return None


def _attachment_shape(messages: list[dict]) -> str:
    """Короткое описание вложений для лога: типы, ключи payload, состояние url.

    Нужно, чтобы отличать «MAX не отдал url боту» от «искали не там»:
    печатаем только структуру и факт наличия ссылки, без самих токенов.
    """
    parts: list[str] = []
    for msg in messages[:3]:
        body = msg.get("body") if isinstance(msg, dict) else None
        atts = (body or {}).get("attachments") if isinstance(body, dict) else None
        if not atts:
            parts.append("нет вложений")
            continue
        for att in atts[:3]:
            if not isinstance(att, dict):
                continue
            payload = att.get("payload")
            keys = sorted(payload.keys()) if isinstance(payload, dict) else []
            url = payload.get("url") if isinstance(payload, dict) else None
            state = (
                f"url={len(url)} симв." if isinstance(url, str) and url
                else "url пуст" if isinstance(url, str)
                else "url нет"
            )
            parts.append(f"{att.get('type')}:{keys}:{state}")
    return "; ".join(parts) or "пусто"


# ------------------------------------------------------------------ оркестратор
@dataclass
class MediaDeps:
    """Зависимости прокси. Поля-колбэки подменяются фейками в тестах."""
    database: Any
    tg_bot: Any = None                  # aiogram Bot (или фейк с get_file/download_file)
    max_client: Any = None              # MaxAPI (или фейк с get_messages/_request)
    fetch_tg: Callable[..., Any] = fetch_tg_bytes
    fetch_max: Callable[..., Any] = fetch_max_url
    fetch_url: Callable[..., Any] = fetch_remote_bytes
    use_cache: bool = True


def _deps_from_app(app_or_deps: Any) -> MediaDeps:
    """Принять и MediaDeps, и aiohttp-приложение.

    В приложении MediaDeps ищется по любому значению нужного типа: app хранит
    его под AppKey, а AppKey — это объект, а не строка, поэтому простой
    app.get("media_deps") не сработает.
    """
    if isinstance(app_or_deps, MediaDeps):
        return app_or_deps
    get = getattr(app_or_deps, "get", None)
    if callable(get):
        try:
            router = get("media_deps_router", None)
        except TypeError:
            router = None
        current = getattr(router, "current", None)
        if callable(current):
            return current()
        try:
            deps = get("media_deps", None)
        except TypeError:   # aiohttp ругается на строковый ключ рядом с AppKey
            deps = None
        if isinstance(deps, MediaDeps):
            return deps
    # обход значений: aiohttp Application — dict-подобный, ключи могут быть AppKey
    try:
        for value in app_or_deps.values():
            if isinstance(value, MediaDeps):
                return value
    except AttributeError:
        pass
    raise TypeError("нужен MediaDeps или приложение с MediaDeps в app")


async def _heal_max_mid(deps: "MediaDeps", media_id: int, token: str) -> Optional[str]:
    """Self-heal: создать сообщение-носитель для фото, загруженного раньше.

    MAX разрешает переиспользовать токен вложения в новом сообщении («Используйте
    token, если вы пытаетесь повторно использовать одно и то же вложение»).
    Поэтому достаточно опубликовать фото в диалог владелицы и запомнить mid —
    фото начнёт показываться без повторной загрузки файла.

    Пробуем один раз на строку за процесс: если MAX не дал mid, второй заход
    только засорит чат владелицы.
    """
    heal_key = _media_key(media_id)
    if heal_key in _heal_attempted:
        return None
    _heal_attempted.add(heal_key)
    sender = getattr(deps.max_client, "send_photo_message", None)
    if not callable(sender):
        return None
    try:
        from shop.bot.notify import owner_chat_id
        from shop.messengers.max import extract_message_id

        uid = str(owner_chat_id("max")).removeprefix("u:")
        if not uid.isdigit():
            return None
        resp = await sender(int(uid), "фото товара", token)
        mid = extract_message_id(resp) or ""
        if not mid:
            return None
        from shop.db import media_repo

        async with deps.database.session() as session:
            await media_repo.set_ids_for(session, media_id, messenger_mid=mid)
        logger.info("медиа %s: создано сообщение-носитель (mid=%s) — фото восстановлено",
                    media_id, mid)
        return mid
    except Exception:  # noqa: BLE001 — восстановление не должно ломать показ
        logger.exception("медиа %s: не удалось восстановить сообщение-носитель", media_id)
        return None


async def _heal_max_video_mid(
    deps: "MediaDeps", media_id: int, token: str
) -> Optional[str]:
    """Self-heal для ВИДЕО: опубликовать ролик в диалог владелицы и запомнить mid.

    Нужно, если `GET /videos/{token}` ссылку не отдал (так бывает у видео,
    загруженных до появления этого пути): по mid прокси найдёт ссылку через
    GET /messages, как у фото. Одна попытка на строку за процесс.
    """
    heal_key = _media_key(media_id)
    if heal_key in _heal_attempted:
        return None
    _heal_attempted.add(heal_key)
    sender = getattr(deps.max_client, "send_video_message", None)
    if not callable(sender):
        return None
    try:
        from shop.bot.notify import owner_chat_id
        from shop.messengers.max import extract_attachment_token, extract_message_id

        uid = str(owner_chat_id("max")).removeprefix("u:")
        if not uid.isdigit():
            return None
        resp = await sender(int(uid), "видео товара", token)
        mid = extract_message_id(resp) or ""
        if not mid:
            return None
        # В ответе на отправку лежит видео-токен вложения — именно он подходит
        # для GET /videos. Сохраняем и его: без этого каждый показ заново
        # «лечился» и падал, если процесс перезапускался.
        video_token = extract_attachment_token(resp) or ""
        from shop.db import media_repo

        async with deps.database.session() as session:
            saved = await media_repo.set_ids_for(
                session, media_id,
                messenger_mid=mid,
                max_token=video_token or None,
            )
        _mid_cache[_media_key(media_id)] = mid
        if video_token:
            _video_token_cache[_media_key(media_id)] = video_token
        logger.info(
            "медиа %s: сообщение-носитель создано (mid=%s, видео-токен=%s, запись=%s)",
            media_id, mid, "да" if video_token else "нет", saved,
        )
        return mid
    except Exception:  # noqa: BLE001 — восстановление не должно ломать показ
        logger.exception("медиа %s: не удалось восстановить видео", media_id)
        return None


async def _video_token_from_message(deps: "MediaDeps", mid: str) -> Optional[str]:
    """Достать видео-токен из вложения сообщения-носителя.

    В сообщении payload.token — это токен видео-вложения (для GET /videos),
    а токен из POST /uploads туда может не подходить. Найдя его, сохраняем,
    чтобы следующие показы работали без «лечения».
    """
    getter = getattr(deps.max_client, "get_messages", None)
    if not callable(getter):
        return None
    try:
        messages = await getter([str(mid)])
    except Exception:
        return None
    for msg in messages or []:
        body = msg.get("body") if isinstance(msg, dict) else None
        for att in (body or {}).get("attachments") or []:
            if not isinstance(att, dict) or att.get("type") != "video":
                continue
            payload = att.get("payload")
            if isinstance(payload, dict):
                token = payload.get("token")
                if isinstance(token, str) and token:
                    return token
    return None


# Задачи прогрева ссылок: держим ссылки на них, иначе сборщик мусора может
# отменить задачу раньше времени.
_warm_tasks: set[Any] = set()


async def _warm_one(app_or_deps: Any, media_id: int, platform: str) -> None:
    """Прогреть ссылку только для MAX-медиа (фото).

    Для Telegram прогрев означал бы скачивание байтов в никуда — пропускаем.
    """
    try:
        deps = _deps_from_app(app_or_deps)
        async with deps.database.session() as session:
            media = await catalog_repo.get_media(session, media_id)
            if media is None or getattr(media, "kind", "") != "photo":
                return
            plan = plan_source(media, platform)
        if plan.get("mode") != "max_token":
            return
        await fetch_media_bytes(deps, media_id, platform=platform)
    except Exception:  # noqa: BLE001 — прогрев не должен ничего ломать
        logger.debug("прогрев ссылки медиа %s не удался", media_id, exc_info=True)


def warm_media_urls_async(
    app_or_deps: Any, media_ids: "list[int]", *, platform: str = "telegram", limit: int = 12,
) -> None:
    """Заранее получить ссылки MAX на фото, которые скоро понадобятся.

    Зачем: разрешение ссылки — это запрос к MAX API (~1 с). Пока покупатель
    смотрит каталог, мы в фоне прогреваем ссылки видимых товаров, и при открытии
    карточки фото уже отдаются мгновенным 302 (ссылка лежит в `_url_cache`).
    Ограничиваем число и параллельность, чтобы не забить канал.
    """
    import asyncio

    ids = [i for i in media_ids if i][:limit]
    if not ids:
        return

    async def run() -> None:
        async def one(media_id: int) -> None:
            async with _warm_semaphore():
                await _warm_one(app_or_deps, media_id, platform)

        await asyncio.gather(*(one(i) for i in ids), return_exceptions=True)

    task = asyncio.create_task(run())
    _warm_tasks.add(task)
    task.add_done_callback(_warm_tasks.discard)


async def fetch_media_bytes(
    app_or_deps: Any,
    media_id: int,
    *,
    platform: str = "telegram",
    message_ids: Optional[list[str]] = None,
) -> Union[tuple[bytes, str], RedirectInfo, None]:
    """Оркестратор GET /media/{id}.

    Возвращает:
        (bytes, content_type) — отдаём телом (путь Telegram);
        RedirectInfo          — 302 на свежую ссылку MAX;
        None                  — не найдено / is_broken / источник недоступен
                                (хенддер отдаст 404 или заглушку).

    Своя сессия БД (database.session()); сеть — только через deps.fetch_tg /
    deps.fetch_max, которые в тестах — фейки.
    """
    deps = _deps_from_app(app_or_deps)

    # 1) Строка медиа из БД.
    async with deps.database.session() as session:
        media = await catalog_repo.get_media(session, media_id)
    if media is None or getattr(media, "is_broken", False):
        return None

    plan = plan_source(media, platform)
    mode = plan.get("mode")

    # 2) Telegram: байты (с коротким кэшем) + MIME по сигнатуре.
    if mode == "tg_file":
        file_id = plan["file_id"]
        # Видео в кэш не кладём: 50 МБ × несколько роликов — это память,
        # которой на хостинге мало. Фото кэшируем как раньше.
        cacheable = deps.use_cache and getattr(media, "kind", "photo") != "video"
        cache_key = _media_key(media_id)
        if cacheable:
            hit = _tg_cache.get(cache_key)
            if hit and hit[0] > time.monotonic():
                return hit[1], hit[2]
        if deps.tg_bot is None:
            return None
        try:
            data = await deps.fetch_tg(deps.tg_bot, file_id)
        except Exception:
            # Файл мог протухнуть в Telegram — self-heal: гасим строку, чтобы
            # serialize скрыл её, и 404.
            try:
                from shop.media.upload import mark_broken
                await mark_broken(deps.database, media_id)
            except Exception:
                pass
            return None
        if not data:
            return None
        content_type = detect_content_type(data)
        if cacheable:
            if len(_tg_cache) >= _TG_CACHE_MAX:
                _tg_cache.clear()
            _tg_cache[cache_key] = (time.monotonic() + _TG_CACHE_TTL_S, data, content_type)
        return data, content_type

    # 3) MAX: только редирект на свежую ссылку (она протухает — кэш вреден).
    if mode == "max_token":
        kind_now = getattr(media, "kind", "photo")
        url_key = _url_key(media_id, platform, kind_now)
        cached_hit = _url_cache.get(url_key)
        if cached_hit and cached_hit[0] > time.monotonic():
            url_cached = cached_hit[1]
            if kind_now == "video":
                return StreamInfo(url=url_cached)
            return RedirectInfo(url=url_cached)
        token = _video_token_cache.get(_media_key(media_id)) or plan["token"]
        if deps.max_client is None:
            return None
        # Фото ищется через GET /messages по message_id сообщения-носителя
        # (messenger_mid из БД). Видео — через GET /videos/{token}. Порядок
        # внутри fetch_max_url: сначала messages, потом videos (на фото-токен
        # /videos отвечает 400 «Invalid video token»).
        mid = getattr(media, "messenger_mid", None) or _mid_cache.get(_media_key(media_id))
        kind = getattr(media, "kind", "photo")
        if not mid and kind == "photo":
            mid = await _heal_max_mid(deps, media_id, token)

        async def _try(ids_: list[str], tok: str = token) -> Optional[str]:
            try:
                return await deps.fetch_max(
                    deps.max_client, tok, message_ids=ids_, kind=kind,
                )
            except Exception:
                return None

        url = await _try([str(mid)] if mid else (message_ids or []))

        if not url and kind == "video":
            # Видео: MAX отдаёт url вложения не сразу после отправки сообщения,
            # а токен из /uploads для GET /videos часто не подходит. Поэтому:
            # 1) пробуем /videos ещё раз (токен мог быть заменён на видео-токен),
            # 2) при необходимости создаём сообщение-носитель,
            # 3) вытаскиваем payload.token из сообщения — он точно видео-токен —
            #    сохраняем его и повторяем /videos.
            for delay in (1.0, 2.0, 3.0):
                await asyncio.sleep(delay)
                url = await _try([str(mid)] if mid else (message_ids or []))
                if url:
                    break
                if not mid:
                    mid = await _heal_max_video_mid(deps, media_id, token)
                    if not mid:
                        continue
                    url = await _try([str(mid)])
                    if url:
                        break
                video_token = await _video_token_from_message(deps, mid)
                if video_token and video_token != token:
                    token = video_token
                    url = await _try([], video_token)
                    if url:
                        break
        if not url:
            # Без mid ссылку не достать: медиа загружено до появления колонки или
            # сообщение-носитель не создалось. Пишем причину — иначе 404 в
            # мини-аппе ничем не объяснить (реальный инцидент с фото товара).
            logger.warning(
                "медиа %s: не удалось получить ссылку MAX (mid=%s, токен %s симв., %s) — "
                "нужно загрузить заново",
                media_id, mid or "нет", len(token), kind,
            )
            return None
        if kind == "video":
            # Видео отдаём потоком (Range пробрасываем): плеер стартует сразу,
            # а не после полной загрузки ролика на сервер.
            _cache_url(media_id, platform, "video", url)
            return StreamInfo(url=url)
        _cache_url(media_id, platform, "photo", url)
        return RedirectInfo(url=url)

    return None


# ------------------------------------------------------------------ прямые ссылки MAX
async def direct_max_photo_urls(
    app_or_deps: Any,
    media_ids: Sequence[int],
    *,
    timeout: float = 1.2,
) -> dict[int, str]:
    """Свежие прямые ссылки MAX для фото из списка id.

    Зачем: каталог раньше отдавал `/media/{id}`, и покупатель на каждое фото
    делал лишний запрос к нашему серверу (он отвечал 302 на CDN MAX). Теперь
    API отдаёт сам CDN-адрес, и браузер грузит фото напрямую с MAX.

    Правила:
    - только фото (kind="photo"), у которых есть MAX-копия (max_token + mid);
      tg_file_id может быть — тогда Telegram остаётся запасным путём в /media;
    - нужен messenger_mid: по нему GET /messages возвращает актуальный url;
    - один запрос GET /messages на все mid страницы (MAX умеет пачкой),
      общий таймаут — если MAX не успел, просто отдаём /media/{id} как раньше;
    - свежие ссылки кладём в тот же `_url_cache`, что и `/media/{id}`.
    """
    import asyncio
    import time

    deps = _deps_from_app(app_or_deps)
    ids: list[int] = []
    for value in media_ids or []:
        try:
            mid = int(value)
        except (TypeError, ValueError):
            continue
        if mid not in ids:
            ids.append(mid)
    if not ids:
        return {}
    now = time.monotonic()
    out: dict[int, str] = {}
    rows = []
    async with deps.database.session() as session:
        for mid in ids:
            hit = _url_cache.get(_url_key(mid, "telegram", "photo")) or _url_cache.get(
                _url_key(mid, "max", "photo")
            )
            if hit and hit[0] > now:
                out[mid] = hit[1]
                continue
            media = await catalog_repo.get_media(session, mid)
            if media is None or getattr(media, "is_broken", False):
                continue
            if getattr(media, "kind", "photo") != "photo":
                continue
            token = getattr(media, "max_token", None)
            # tg_file_id не мешает: у фото может быть и Telegram-копия, и
            # MAX-копия — покупателю отдаём более быструю MAX-ссылку.
            msg_mid = getattr(media, "messenger_mid", None)
            if not token or not msg_mid:
                continue
            rows.append((mid, str(token), str(msg_mid)))

    if not rows or deps.max_client is None:
        return out
    getter = getattr(deps.max_client, "get_messages", None)
    if not callable(getter):
        return out
    mids = list({msg_mid for _, _, msg_mid in rows})
    try:
        messages = await asyncio.wait_for(getter(mids), timeout=timeout)
    except Exception:  # noqa: BLE001 — не успели/ошибка: останется /media
        return out
    by_mid: dict[str, dict] = {}
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        body = msg.get("body") if isinstance(msg.get("body"), dict) else msg
        candidate = body.get("mid") or msg.get("mid") or body.get("message_id") or msg.get("id")
        if candidate is not None:
            by_mid[str(candidate)] = msg
    for media_id, token, msg_mid in rows:
        msg = by_mid.get(msg_mid)
        if msg is None:
            continue
        url = _pick_attachment_url([msg], token, "photo")
        if not url:
            continue
        _cache_url(media_id, "telegram", "photo", url)
        _cache_url(media_id, "max", "photo", url)
        out[media_id] = url
    return out


def _media_id_from_url(value: Any) -> int | None:
    if not isinstance(value, str) or not value.startswith("/media/"):
        return None
    tail = value.split("?", 1)[0][len("/media/"):]
    return int(tail) if tail.isdigit() else None


def _walk_media_dicts(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_media_dicts(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_media_dicts(item)


async def apply_direct_max_photos(
    app_or_deps: Any,
    payload: Any,
    *,
    timeout: float = 1.2,
) -> Any:
    """Заменить `/media/{id}` фото MAX на прямые CDN-ссылки прямо в ответе API.

    Видео не трогаем: CDN MAX режет браузерный User-Agent, ролик играет через
    наш поток. У видео заменяется только `poster_url` (это фото-строка).
    """
    ids: list[int] = []
    for d in _walk_media_dicts(payload):
        if d.get("kind") == "photo":
            mid = _media_id_from_url(d.get("url")) or _media_id_from_url(d.get("thumbnail_url"))
            if mid and mid not in ids:
                ids.append(mid)
        for key in ("poster_url", "thumbnail_url", "url"):
            mid = _media_id_from_url(d.get(key))
            if mid and mid not in ids:
                ids.append(mid)
    if not ids:
        return payload
    direct = await direct_max_photo_urls(app_or_deps, ids, timeout=timeout)
    if not direct:
        return payload
    for d in _walk_media_dicts(payload):
        if d.get("kind") == "photo":
            mid = _media_id_from_url(d.get("url")) or _media_id_from_url(d.get("thumbnail_url"))
            if mid in direct:
                d["url"] = direct[mid]
                d["thumbnail_url"] = direct[mid]
        for key in ("poster_url", "thumbnail_url", "url"):
            mid = _media_id_from_url(d.get(key))
            if mid in direct:
                d[key] = direct[mid]
    return payload

# ------------------------------------------------------------------ фото в чате
# Отдельный кэш: ключ — id сообщения чата, а не id строки ProductMedia (у фото
# чата нет своей таблицы, идентификатор лежит прямо в OrderMessage).
_chat_photo_cache: dict[str, tuple[float, bytes, str]] = {}


def clear_chat_photo_cache() -> None:
    _chat_photo_cache.clear()


async def fetch_chat_photo(
    app_or_deps: Any,
    message_id: int,
    media: Any,
    *,
    platform: str = "telegram",
) -> Union[tuple[bytes, str], RedirectInfo, None]:
    """Отдать фото из чата по его идентификаторам (tg_file_id / max_token).

    `media` — dict/объект с ключами tg_file_id/max_token (их читает хендлер из
    OrderMessage). Логика выгрузки та же, что у товарного /media (TG — байты,
    MAX — 302 на свежую ссылку), но источник — фото сообщения, а не ProductMedia.
    """
    deps = _deps_from_app(app_or_deps)
    plan = plan_source(media, platform)
    mode = plan.get("mode")

    if mode == "tg_file":
        file_id = plan["file_id"]
        chat_key = _chat_key(message_id)
        hit = _chat_photo_cache.get(chat_key)
        if hit and hit[0] > time.monotonic():
            return hit[1], hit[2]
        if deps.tg_bot is None:
            return None
        try:
            data = await deps.fetch_tg(deps.tg_bot, file_id)
        except Exception:
            return None
        if not data:
            return None
        content_type = detect_content_type(data)
        if len(_chat_photo_cache) >= _TG_CACHE_MAX:
            _chat_photo_cache.clear()
        _chat_photo_cache[chat_key] = (time.monotonic() + _TG_CACHE_TTL_S, data, content_type)
        return data, content_type

    if mode == "max_token":
        token = plan["token"]
        if deps.max_client is None:
            return None
        # mid сообщения-носителя (если сохранён) — единственный способ получить
        # ссылку: GET /videos принимает только видео-токены.
        mid = getattr(media, "messenger_mid", None) if not isinstance(media, dict) \
            else media.get("messenger_mid")
        try:
            url = await deps.fetch_max(
                deps.max_client, token,
                message_ids=[str(mid)] if mid else None, kind="photo",
            )
        except Exception:
            url = None
        if not url:
            logger.warning("фото чата %s: MAX не отдал ссылку (mid=%s)",
                           message_id, mid or "нет")
            return None
        return RedirectInfo(url=url)

    return None
