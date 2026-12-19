"""HTTP-эндпоинты мини-аппа `/api/*` (aiohttp) поверх сервисов и репозиториев.

Разделение ответственности:
  обработчик = разбор тела/валидация входa -> сервис/репозиторий -> сериализатор.
Никакой бизнес-логики здесь нет — она в shop.services и shop.domain.

Авторизация: заголовок X-Init-Data валидируется HMAC-подписью (алгоритм одинаков
для TG и MAX — kit.miniapp.validate_init_data). Платформу определяем перебором по
токенам включённых мессенджеров. Роль — по owner-id платформы и/or Person.is_owner.
Ошибки отдаём в форме {error:{code,message}}, как ждёт фронт.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from decimal import Decimal
from typing import Optional

from aiohttp import web

from shop import config
from shop.bot import (
    buyer_chat_id,
    notify_chat_reply,
    notify_owner,
    owner_chat_id,
)
from shop.db import account_repo, cart_repo, catalog_repo, chat_repo, variant_repo
from shop.db.models import Category, PaymentDetail, Product
from shop.db.session import DBUnavailable
from shop.domain.cart import CartError, CartLine, cart_totals
from shop.domain.orders import IllegalTransition
from shop.kit.miniapp import MiniAppAuthError, validate_init_data
from shop.kit.web_auth import (
    COOKIE_NAME as WEB_COOKIE,
    SESSION_TTL_S as WEB_SESSION_TTL_S,
    WIDGET_MAX_AGE_S,
    read_session as read_web_session,
    sign_session as sign_web_session,
    verify_widget,
)
from shop.api import serialize as S
from shop.api.cache import catalog_cache, invalidate_all, orders_cache
from shop.api.dispatcher import DISPATCHER_KEY
from shop.services import chat as chat_svc
from shop.services import delivery as delivery_svc
from shop.services import orders as orders_svc
from shop.tenant_runtime import (
    max_bot_token,
    max_owner_id,
    telegram_bot_token,
    telegram_owner_id,
    tenant_cache_key,
    web_login_secret,
)

logger = logging.getLogger("shop.api")

DB_KEY = web.AppKey("db", object)  # shop.db.session.Database
HTTP_KEY = web.AppKey("http", object)  # aiohttp.ClientSession для внешних API

STATUS_KEYS = ["new", "approved", "assembling", "shipped", "completed", "cancelled"]
# Типы вариантов доставки (docs/DELIVERY.md): text — просто текст; pochta/cdek/
# fivepost — мини-апп показывает выбор ПВЗ кнопками (сервис shop.services.delivery).
DELIVERY_KINDS = {"", "text", "pickup", "pochta", "cdek", "fivepost"}
# Палитры магазина (docs/FEATURES_BACKLOG.md §2): владелец выбирает в настройках.
# Ключ — идентификатор палитры; значения из src/shop/web/miniapp/src/lib/palettes.ts.
VALID_PALETTES = {"warm", "lavender", "rose", "silver", "mint"}

# Варианты доставки ПО УМОЛЧАНИЮ. Нужны, пока владелица не правила список в
# настройках: иначе на оформлении был виден только системный «Другое», и
# покупатель не мог выбрать курьера или ПВЗ (реальный прод-баг). Названия и
# цены — из docs/DELIVERY.md (v1: приблизительная матрица, числа правит владелица).
DEFAULT_DELIVERY_OPTIONS = [
    # pickup — покупатель забирает сам: адрес ему не нужен, только комментарий
    {"id": "d-pickup", "label": "Самовывоз", "approx_price": "0.00",
     "note": "Заберёте лично — адрес и время согласуем в чате", "kind": "pickup"},
    {"id": "d-courier", "label": "Курьер по городу", "approx_price": "300.00",
     "note": "≈300 ₽, доставим в удобное время", "kind": "text"},
    {"id": "d-pochta", "label": "Почта России", "approx_price": "400.00",
     "note": "≈400 ₽, 3–7 дней; выберете отделение", "kind": "pochta"},
    {"id": "d-cdek", "label": "СДЭК", "approx_price": "300.00",
     "note": "≈250–450 ₽, 2–5 дней; выберете ПВЗ", "kind": "cdek"},
    {"id": "d-fivepost", "label": "5Post (Пятёрочка)", "approx_price": "250.00",
     "note": "≈250 ₽, ПВЗ рядом с домом", "kind": "fivepost"},
]


def delivery_options_or_default(raw) -> list[dict]:
    """Список вариантов доставки из настроек, а при пустом — значения по умолчанию.

    Пустой список в настройках — это не «доставки нет», а «ещё не настраивали»:
    показывать покупателю один «Другое» неправильно.
    """
    if isinstance(raw, list) and raw:
        rows = [o for o in raw if isinstance(o, dict) and o.get("id")]
        if rows:
            return rows
    return [dict(o) for o in DEFAULT_DELIVERY_OPTIONS]


def delivery_kind_of(option_id: str, raw_options) -> str:
    """Тип варианта доставки по его id ('' — если такого нет).

    Смотрим и настройки, и значения по умолчанию: пока владелица не правила
    список, в БД пусто, а покупателю показываются варианты по умолчанию — по их
    id и приходит option_id при выборе ПВЗ. Раньше поиск шёл только по
    настройкам, и выбор любой службы отвечал 400 «не выбирает ПВЗ».
    """
    for opt in delivery_options_or_default(raw_options):
        if isinstance(opt, dict) and opt.get("id") == option_id:
            return str(opt.get("kind") or "")
    return ""


# ------------------------------------------------------------------ auth
class Authed:
    __slots__ = ("account", "role", "platform", "user_id", "display_name", "start_param")

    def __init__(self, account, role, platform, user_id, display_name, start_param=""):
        self.account = account
        self.role = role
        self.platform = platform
        self.user_id = user_id
        self.display_name = display_name
        self.start_param = start_param or ""


def _verify_init_data(raw: Optional[str]) -> tuple[str, int, str, str, str]:
    """Возвращает (platform, user_id, owner_id, display_name, start_param). Бросает MiniAppAuthError."""
    if not raw:
        raise MiniAppAuthError("нет данных запуска")
    # алгоритм TG и MAX идентичен; пробуем по каждому включённому токену
    candidates = []
    if telegram_bot_token():
        candidates.append(("telegram", telegram_bot_token(), telegram_owner_id()))
    if max_bot_token():
        candidates.append(("max", max_bot_token(), max_owner_id()))
    last: Optional[MiniAppAuthError] = None
    for platform, token, owner_id in candidates:
        try:
            data = validate_init_data(raw, token)
        except MiniAppAuthError as exc:
            last = exc
            continue
        user_id = int(data["user_id"])
        disp = ""
        # start_param — глубокая ссылка запуска (promo-код рассылки) из подписанного
        # initData; атрибутируем заказ на сервере, фронт его не передаёт.
        start_param = data.get("start_param") or ""
        return platform, user_id, owner_id, disp, start_param
    # Одна короткая строка в лог: без неё 401 в мини-аппе выглядит немым.
    logger.warning("auth: данные запуска не прошли проверку (%s)", last)
    raise last or MiniAppAuthError("не удалось проверить подпись")


def _platform_owner_id(platform: str) -> int:
    return telegram_owner_id() if platform == "telegram" else max_owner_id()


async def _authenticate(request: web.Request) -> Authed:
    """Кто пришёл: мини-апп (X-Init-Data) или браузер (cookie после входа)."""
    raw = request.headers.get("X-Init-Data")
    if raw:
        platform, user_id, owner_id, disp, start_param = _verify_init_data(raw)
        database = request.app[DB_KEY]
        async with database.session() as session:
            account = await account_repo.upsert_account(
                session, platform=platform, external_id=str(user_id), display_name=disp or None
            )
            is_owner = (owner_id and user_id == owner_id) or await account_repo.is_owner_account(session, account)
        return Authed(
            account=account, role="owner" if is_owner else "buyer",
            platform=platform, user_id=user_id, display_name=account.display_name or "",
            start_param=start_param,
        )
    # Браузер: сеанс в cookie, выданный после входа через Telegram Login Widget.
    sess = read_web_session(_web_secret(), request.cookies.get(WEB_COOKIE, ""))
    if sess is None:
        raise MiniAppAuthError("нужно войти")
    account_id, platform = sess
    database = request.app[DB_KEY]
    async with database.session() as session:
        from shop.db.models import PlatformAccount

        account = await session.get(PlatformAccount, account_id)
        if account is None:
            raise MiniAppAuthError("аккаунт не найден")
        owner_id = _platform_owner_id(platform)
        is_owner = (
            bool(owner_id) and str(account.external_id) == str(owner_id)
        ) or await account_repo.is_owner_account(session, account)
    return Authed(
        account=account, role="owner" if is_owner else "buyer",
        platform=platform, user_id=str(account.external_id),
        display_name=account.display_name or "",
    )


# ------------------------------------------------------------------ вход из браузера
def _web_secret() -> str:
    """Секрет для подписи cookie-сеанса активного магазина (не пустой)."""
    return web_login_secret()


_bot_username_cache: dict[str, tuple[float, str]] = {}


async def _telegram_username(request: web.Request) -> str:
    """@username бота для виджета входа (кэш на час, getMe — сетевой вызов)."""
    token = telegram_bot_token()
    if not token:
        return ""
    cache_key = tenant_cache_key("tg")
    hit = _bot_username_cache.get(cache_key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    username = ""
    try:
        # Telegram API с российского VPS недоступен напрямую (ТСПУ): весь трафик
        # к api.telegram.org идёт через тоннель (TELEGRAM_PROXY, см. telegram.py).
        # Общая сессия _get_http_session прокси не имеет — зовём getMe через
        # адаптер бота: его сессия aiogram уже создана с socks5-коннектором.
        from shop.messengers.telegram import TelegramAdapter

        adapter = TelegramAdapter(token=token)
        try:
            _, username = await adapter.get_me()
        finally:
            try:
                await adapter.close()
            except Exception:  # noqa: BLE001 — закрытие не должно ломать ответ
                pass
    except Exception:  # noqa: BLE001 — вход не должен падать из-за сети
        logger.warning("веб-вход: не удалось получить username бота")
    _bot_username_cache[cache_key] = (time.time(), username)
    return username


async def web_config(request: web.Request) -> web.Response:
    """Публичные настройки веб-входа: какого бота показывать в виджете."""
    username = await _telegram_username(request)
    return web.json_response({
        "bot_username": username,
        # ready=False → виджет не показываем, объясняем причину на экране
        "ready": bool(username and telegram_bot_token()),
    })


def _is_https(request: web.Request) -> bool:
    """Идёт ли запрос по https (в проде TLS обычно снимает прокси Amvera)."""
    if request.secure:
        return True
    proto = (request.headers.get("X-Forwarded-Proto") or "").lower()
    return proto == "https"


def _web_login_response(request: web.Request, account, *, platform: str,
                        is_owner: bool) -> web.Response:
    """Выдать cookie-сеанс браузера (общий путь для виджета и кода из бота)."""
    token = sign_web_session(_web_secret(), int(account.id), platform)
    resp = web.json_response({"ok": True, "role": "owner" if is_owner else "buyer"})
    resp.set_cookie(
        WEB_COOKIE, token,
        max_age=WEB_SESSION_TTL_S, httponly=True, samesite="Lax",
        # Secure — только на https: на http (локальная проверка, тесты) браузер
        # такую cookie просто не сохранит, и вход «не сработает».
        secure=_is_https(request), path="/",
    )
    return resp


async def web_auth_code(request: web.Request) -> web.Response:
    """Вход по коду из бота: бот выдаёт 6 цифр, человек вводит их на /web.

    Нужен там, где telegram.org недоступен (РФ) — виджет просто не загрузится.
    """
    from shop.services import web_login as web_login_svc

    body = await _json_body(request)
    code = str(body.get("code") or "")
    database = request.app[DB_KEY]
    async with database.session() as session:
        account_id = await web_login_svc.consume_code(session, code)
        if account_id is None:
            return _err(401, "code_invalid",
                        "Код не подошёл или истёк. Получите новый в боте.")
        from shop.db.models import PlatformAccount

        account = await session.get(PlatformAccount, account_id)
        if account is None:
            return _err(401, "auth", "Аккаунт не найден")
        owner_id = _platform_owner_id(account.platform)
        is_owner = (
            bool(owner_id) and str(account.external_id) == str(owner_id)
        ) or await account_repo.is_owner_account(session, account)
        platform = account.platform
    logger.info("веб-вход по коду: аккаунт %s (%s)", account_id,
                "владелец" if is_owner else "покупатель")
    return _web_login_response(request, account, platform=platform, is_owner=is_owner)


async def web_auth(request: web.Request) -> web.Response:
    """Принять данные Telegram Login Widget, проверить подпись и выдать сеанс."""
    body = await _json_body(request)
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else body
    data = verify_widget(payload, telegram_bot_token(), max_age_s=WIDGET_MAX_AGE_S)
    if data is None:
        return _err(401, "web_auth_failed",
                    "Не удалось подтвердить вход через Telegram. Попробуйте ещё раз.")
    user_id = str(data["id"])
    disp = " ".join(
        x for x in (str(data.get("first_name") or ""), str(data.get("last_name") or "")) if x
    ).strip()
    database = request.app[DB_KEY]
    async with database.session() as session:
        account = await account_repo.upsert_account(
            session, platform="telegram", external_id=user_id, display_name=disp or None
        )
        tg_owner = telegram_owner_id()
        is_owner = (
            tg_owner and user_id == str(tg_owner)
        ) or await account_repo.is_owner_account(session, account)
        account_id = int(account.id)
    resp = _web_login_response(request, account, platform="telegram", is_owner=is_owner)
    logger.info("веб-вход: аккаунт %s (tg %s) вошёл как %s",
                account_id, user_id, "владелец" if is_owner else "покупатель")
    return resp


async def web_logout(request: web.Request) -> web.Response:
    resp = web.json_response({"ok": True})
    resp.del_cookie(WEB_COOKIE, path="/")
    return resp


# ------------------------------------------------------------------ helpers
def _err(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}}, status=status)


async def _json_body(request: web.Request) -> dict:
    try:
        raw = await request.text()
        if not raw:
            return {}
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        raise web.HTTPBadRequest(text="bad json")


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


async def _cart_view(session, account_id: int) -> dict:
    cart = await cart_repo.get_cart(session, account_id)
    lines: list[CartLine] = []
    items_out = []
    if cart:
        for item in cart.items:
            product = await catalog_repo.get_product(session, item.product_id)
            variant = None
            if item.variant_id:
                variant = await variant_repo.get_variant(session, item.variant_id)
            title = product.title if product else "(удалён)"
            if variant is not None:
                # цена и название — по фасовке; в заказ пойдёт «Товар · 100 г»
                price = Decimal(str(variant.price))
                label = variant.label
            else:
                price = Decimal(str(product.price)) if product else Decimal("0")
                label = ""
            lines.append(CartLine(
                product_id=item.product_id, title=title, price=price,
                qty=item.qty, variant_id=item.variant_id,
                variant_label=label,
            ))
            items_out.append({
                "product_id": str(item.product_id),
                "title": title,
                "price": S.money(price),
                "qty": int(item.qty),
                # фасовка: фронт показывает отдельную строку и меняет количество
                # именно этой позиции
                "variant_id": str(variant.id) if variant is not None else "",
                "variant_label": label,
            })
    totals = cart_totals(lines) if lines else None
    return {
        "items": items_out,
        "items_count": int(totals.items) if totals else 0,
        "total": S.money(totals.total) if totals else "0.00",
    }


# ------------------------------------------------------------------ buyer: identity & catalog
async def me(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    # Телефон из последнего заказа — подсказка для оформления (покупатель может
    # изменить его прямо в форме). Нужен для авто-заполнения адреса/телефона.
    last_phone = ""
    database = request.app[DB_KEY]
    async with database.session() as session:
        from sqlalchemy import select

        from shop.db.models import Order

        last_phone = (await session.scalar(
            select(Order.customer_phone)
            .where(Order.account_id == a.account.id, Order.customer_phone != "")
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(1)
        )) or ""
    return web.json_response({
        "role": a.role, "display_name": a.display_name,
        "contact_shared": bool(a.account.contact_shared),
        "last_phone": last_phone,
    })


async def _load_product_media(session, product) -> None:
    """Подтянуть фото товара и фото фасовок (в async нельзя лениво)."""
    await session.refresh(product, attribute_names=["media", "variants"])
    for variant in getattr(product, "variants", []) or []:
        await session.refresh(variant, attribute_names=["media"])


async def catalog(request: web.Request) -> web.Response:
    """GET /api/catalog?limit=24&offset=0&q=мёд&category_id=3

    Отдаём порциями: первый экран быстро, дальше — по прокрутке. Поиск и раздел
    фильтруются на сервере (иначе искали бы только среди загруженных карточек).
    """
    await _authenticate(request)
    database = request.app[DB_KEY]
    limit = min(max(_int(request.query.get("limit"), 24) or 24, 1), 60)
    offset = max(_int(request.query.get("offset"), 0) or 0, 0)
    query = (request.query.get("q") or "").strip() or None
    category_id = _int(request.query.get("category_id"))
    cache_key = tenant_cache_key(f"{limit}:{offset}:{query or ''}:{category_id or ''}")
    cached = catalog_cache.get(cache_key)
    if cached is not None:
        return web.json_response(cached)
    async with database.session() as session:
        # категории нужны только для первой страницы (чипы сверху)
        cats = [] if offset else await catalog_repo.list_categories(session, only_active=True)
        prods, total = await catalog_repo.list_products_page(
            session, limit=limit, offset=offset, query=query,
            category_id=category_id, only_active=True,
        )
        payload = {
            "categories": S.category_tree(cats) if cats else [],
            "products": [S.catalog_product(p) for p in prods],
            "total": total,
            "has_more": offset + len(prods) < total,
            "offset": offset,
            "limit": limit,
        }
    # Пока покупатель смотрит список, в фоне получаем ссылки MAX на фото этих
    # товаров: открытие карточки уже не будет ждать по секунде за каждое фото.
    from shop.media.proxy import apply_direct_max_photos, warm_media_urls_async

    # Максимально быстро: если MAX успел отдать ссылки, отдаём CDN-адреса прямо
    # в каталоге (браузер не ходит на наш /media); иначе останется /media/{id}.
    await apply_direct_max_photos(request.app, payload)
    catalog_cache.set(cache_key, payload)

    warm_media_urls_async(
        request.app,
        [int(m["id"]) for p in payload["products"] for m in p.get("media", [])
         if m.get("kind") == "photo"],
        limit=12,
    )
    return web.json_response(payload)


async def product(request: web.Request) -> web.Response:
    await _authenticate(request)
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        p = await catalog_repo.get_product(session, pid)
        if p is None or not p.is_active:
            return _err(404, "not_found", "Товар не найден")
        await _load_product_media(session, p)
        payload = S.product_full(p)
    # прогреваем ссылки на фото, пока экран рисуется
    from shop.media.proxy import apply_direct_max_photos, warm_media_urls_async

    # фото MAX отдаём прямыми CDN-ссылками (быстрее: без лишнего запроса к нам)
    await apply_direct_max_photos(request.app, payload)

    photo_ids: list[int] = [
        int(m["id"]) for m in payload.get("media", []) if m.get("kind") == "photo"
    ]
    for v in payload.get("variants", []) or []:
        photo_ids += [int(m["id"]) for m in (v.get("media") or []) if m.get("kind") == "photo"]
    warm_media_urls_async(request.app, photo_ids, limit=10)
    return web.json_response(payload)


# ------------------------------------------------------------------ buyer: cart
async def cart_get(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        return web.json_response(await _cart_view(session, a.account.id))


async def cart_add(request: web.Request) -> web.Response:
    """Добавить в корзину.

    Два формата:
      {"items": [{"product_id": 1, "variant_id": 5, "qty": 2}, …]}  — пачкой
         (так покупатель набирает несколько фасовок за один заход);
      {"product_id": 1, "variant_id": 5, "qty": 1}                 — одна позиция.
    """
    a = await _authenticate(request)
    body = await _json_body(request)
    rows = body.get("items")
    if not isinstance(rows, list) or not rows:
        rows = [{
            "product_id": body.get("product_id"),
            "variant_id": body.get("variant_id"),
            "qty": body.get("qty", 1),
        }]
    parsed: list[tuple[int, Optional[int], int]] = []
    for row in rows:
        if not isinstance(row, dict):
            return _err(400, "bad_request", "Некорректные параметры")
        pid = _int(row.get("product_id"))
        qty = _int(row.get("qty"), 1)
        variant_id = _int(row.get("variant_id"))
        if pid is None or qty is None or qty < 1:
            return _err(400, "bad_request", "Некорректные параметры")
        parsed.append((pid, variant_id, qty))
    database = request.app[DB_KEY]
    async with database.session() as session:
        for pid, variant_id, _qty in parsed:
            if await catalog_repo.get_product(session, pid) is None:
                return _err(404, "not_found", "Товар не найден")
            if variant_id is not None:
                variant = await variant_repo.get_variant(session, variant_id)
                if variant is None or variant.product_id != pid:
                    return _err(404, "not_found", "Фасовка не найдена")
        for pid, variant_id, qty in parsed:
            await cart_repo.add_item(
                session, a.account.id, pid, qty, variant_id=variant_id,
            )
        return web.json_response(await _cart_view(session, a.account.id))


async def cart_set(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    body = await _json_body(request)
    pid = _int(body.get("product_id"))
    qty = _int(body.get("qty"))
    variant_id = _int(body.get("variant_id"))
    if pid is None or qty is None:
        return _err(400, "bad_request", "Некорректные параметры")
    database = request.app[DB_KEY]
    async with database.session() as session:
        await cart_repo.set_item(
            session, a.account.id, pid, qty, variant_id=variant_id,
        )
        return web.json_response(await _cart_view(session, a.account.id))


async def cart_remove(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    body = await _json_body(request)
    pid = _int(body.get("product_id"))
    variant_id = _int(body.get("variant_id"))
    if pid is None:
        return _err(400, "bad_request", "Некорректные параметры")
    database = request.app[DB_KEY]
    async with database.session() as session:
        await cart_repo.remove_item(
            session, a.account.id, pid, variant_id=variant_id,
        )
        return web.json_response(await _cart_view(session, a.account.id))


# ------------------------------------------------------------------ buyer: orders
async def checkout(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    body = await _json_body(request)
    delivery = body.get("delivery") or {}
    consent = bool(body.get("consent_contact"))
    attempt_id = str(body.get("attempt_id") or uuid.uuid4().hex)
    database = request.app[DB_KEY]
    # Атрибуция источника: если мини-апп открыли по deep-link рассылки
    # (initData.start_param = promo_<код> и это АКТИВНОЕ промо), пишем его в
    # Order.source. Иначе — обычный «miniapp». Резолвим из подписанного initData
    # на сервере — фронт start_param не передаёт и подделать его нельзя.
    source = "miniapp"
    if a.start_param:
        from shop.services import promo as promo_svc
        async with database.session() as session:
            resolved = await promo_svc.resolve_promo_source_from_db(session, a.start_param)
        if resolved:
            source = resolved
    async with database.session() as session:
        try:
            order = await orders_svc.checkout(
                session, account=a.account, delivery=delivery,
                consent_contact=consent, attempt_id=attempt_id, platform=a.platform,
                source=source,
            )
        except CartError as exc:
            return _err(400, "empty_cart", str(exc))
        except orders_svc.OrderError as exc:
            return _err(400, "checkout_failed", str(exc))
        order_number = order.number
        payload = {
            "order_number": order.number, "total": S.money(order.total),
            "total_items": len(order.items),
        }

    # Заказ закоммичен (сессия закрыта) — уведомляем владелицу. Уведомление —
    # побочный эффект: его сбой НЕ должен ломать покупку, логируем и идём дальше.
    try:
        await notify_owner(
            request.app[DISPATCHER_KEY], database,
            platform=a.platform, order_number=order_number,
        )
    except Exception:
        logger.exception("не удалось уведомить владелицу о заказе %s", order_number)

    return web.json_response(payload)


async def my_orders(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        orders = await orders_svc.list_mine(session, a.account.id)
        return web.json_response({"orders": [S.order_summary(o) for o in orders]})


async def order_timeline(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    number = request.match_info["number"]
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        # покупатель видит только свой заказ
        if order is None or order.account_id != a.account.id:
            return _err(404, "not_found", "Заказ не найден")
        # контакт — сразу после одобрения; отдельного согласия покупателя не
        # требуется (решение владелицы, SPEC §6.4): покупатель сам ввёл телефон
        # в форме доставки, контакт продавца открываем ему по одобрении заказа.
        contact = None
        approved = order.approved_at is not None or order.status in ("assembling", "shipped", "completed")
        if approved:
            contact = {"seller_link": None, "seller_phone": None}
        return web.json_response(S.timeline(order, contact))


async def consent_contact(request: web.Request) -> web.Response:
    a = await _authenticate(request)
    body = await _json_body(request)
    if not str(body.get("attempt_id") or ""):
        return _err(400, "bad_request", "Нет attempt_id")
    from shop.db.models import PlatformAccount
    database = request.app[DB_KEY]
    async with database.session() as session:
        acc = await session.get(PlatformAccount, a.account.id)
        if acc is not None:
            acc.contact_shared = True
            await session.flush()
    return web.json_response({"ok": True})


# ------------------------------------------------------------------ buyer+owner: чат заказа
async def order_messages_get(request: web.Request) -> web.Response:
    """Список сообщений чата заказа (покупатель — свой, владелец — любой)."""
    a = await _authenticate(request)
    number = request.match_info["number"]
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None or (a.role != "owner" and order.account_id != a.account.id):
            return _err(404, "not_found", "Заказ не найден")
        msgs = await chat_repo.list_messages(session, order.id)
        return web.json_response({"messages": [chat_svc.message_view(m) for m in msgs]})


async def order_messages_post(request: web.Request) -> web.Response:
    """Добавить сообщение в чат. Автор = роль (buyer|owner); покупатель — только свой заказ."""
    a = await _authenticate(request)
    number = request.match_info["number"]
    body = await _json_body(request)
    text = str(body.get("text") or "")
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None or (a.role != "owner" and order.account_id != a.account.id):
            return _err(404, "not_found", "Заказ не найден")
        author = "owner" if a.role == "owner" else "buyer"
        try:
            m = await chat_svc.add_user_message(
                session, order, author=author, text=text, author_id=str(a.user_id),
            )
        except ValueError:
            return _err(400, "empty_message", "Пустое сообщение")
        await session.flush()
        # Для одностороннего пуша нужны платформа покупателя и его id в мессенджере.
        push = await _chat_push_targets(session, order, author=author)
        view = chat_svc.message_view(m)

    # Пуш второй стороне (кнопка «Открыть чат» ведёт в мини-апп). Побочный эффект:
    # сбой уведомлания не ломает отправку сообщения.
    if push is not None:
        platform, chat_id = push
        try:
            await notify_chat_reply(
                request.app[DISPATCHER_KEY], platform=platform, chat_id=chat_id,
                order_number=number, to_owner=(author != "owner"),
            )
        except Exception:
            logger.exception("не удалось отправить пуш по заказу %s", number)

    return web.json_response(view)


async def order_message_delete(request: web.Request) -> web.Response:
    """DELETE /api/orders/{number}/messages/{message_id} — удалить своё сообщение.

    Удалять можно только собственные неслужебные сообщения (владелица — свои,
    покупатель — свои в своём заказе). Служебные карточки/трек-номер не трогаем.
    """
    a = await _authenticate(request)
    number = request.match_info["number"]
    message_id = _int(request.match_info.get("message_id"))
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None or (a.role != "owner" and order.account_id != a.account.id):
            return _err(404, "not_found", "Заказ не найден")
        msg = await chat_repo.get_message(session, message_id) if message_id else None
        if msg is None or msg.order_id != order.id:
            return _err(404, "not_found", "Сообщение не найдено")
        if msg.is_system:
            return _err(400, "system_message", "Служебное сообщение удалить нельзя")
        author = "owner" if a.role == "owner" else "buyer"
        if msg.author != author:
            return _err(403, "forbidden", "Можно удалить только своё сообщение")
        await session.delete(msg)
        await session.flush()
    return web.json_response({"ok": True})


async def order_message_photo(request: web.Request) -> web.Response:
    """POST /api/orders/{number}/messages/photo (multipart: file) — фото в чат.

    Байты транзитом уходят в мессенджер, в строку сообщения ложится только
    идентификатор (фото физически у мессенджера, SPEC §2.5). Автор = роль.
    """
    from shop.media.upload import MediaUploadError, upload_chat_photo

    a = await _authenticate(request)
    number = request.match_info["number"]
    reader = await request.multipart()
    part = await reader.next()
    if part is None:
        return _err(400, "bad_request", "Ожидается multipart-файл")
    data = await part.read(decode=False)
    if not data:
        return _err(400, "empty_file", "Пустой файл")
    database = request.app[DB_KEY]
    try:
        ref = await upload_chat_photo(
            data=data, filename=part.filename or "photo", platform=a.platform,
        )
    except MediaUploadError as exc:
        return _err(400, "media", str(exc))

    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None or (a.role != "owner" and order.account_id != a.account.id):
            return _err(404, "not_found", "Заказ не найден")
        author = "owner" if a.role == "owner" else "buyer"
        m = await chat_svc.add_user_message(
            session, order, author=author, text="", author_id=str(a.user_id),
            photo_tg_file_id=ref["tg_file_id"], photo_max_token=ref["max_token"],
            photo_platform=a.platform, photo_mid=ref.get("messenger_mid"),
        )
        await session.flush()
        push = await _chat_push_targets(session, order, author=author)
        view = chat_svc.message_view(m)

    if push is not None:
        platform, chat_id = push
        try:
            await notify_chat_reply(
                request.app[DISPATCHER_KEY], platform=platform, chat_id=chat_id,
                order_number=number, to_owner=(author != "owner"),
            )
        except Exception:
            logger.exception("не удалось отправить пуш по заказу %s", number)
    return web.json_response(view)


async def chat_photo(request: web.Request) -> web.StreamResponse:
    """GET /api/chat/photo/{id}?p=..&t=.. — байты/302 фото из чата.

    <img src> не шлёт X-Init-Data, поэтому вместо initData — HMAC-подпись id+платформа
    (см. kit.signed_url): id сообщений последовательны, без подписи их нельзя перебрать.
    """
    from shop.kit.signed_url import verify_photo_token
    from shop.media.proxy import RedirectInfo, fetch_chat_photo

    try:
        message_id = int(request.match_info["id"])
    except ValueError:
        return web.Response(status=404, text="Фото недоступно")
    platform = request.query.get("p", "telegram")
    token = request.query.get("t", "")
    if not verify_photo_token(message_id, platform, token):
        return web.Response(status=403, text="Нет доступа к фото")

    database = request.app[DB_KEY]
    async with database.session() as session:
        m = await chat_repo.get_message(session, message_id)
    if m is None or not (m.photo_tg_file_id or m.photo_max_token):
        return web.Response(status=404, text="Фото недоступно")

    media = {
        "tg_file_id": m.photo_tg_file_id,
        "max_token": m.photo_max_token,
        # mid сообщения-носителя: по нему MAX отдаёт свежую ссылку на фото
        "messenger_mid": m.photo_mid,
    }
    result = await fetch_chat_photo(request.app, message_id, media, platform=platform)
    if result is None:
        return web.Response(status=404, text="Фото недоступно")
    if isinstance(result, RedirectInfo):
        return web.HTTPFound(result.url)
    data, content_type = result
    return web.Response(
        body=data, content_type=content_type,
        headers={"Cache-Control": "public, max-age=300"},
    )


async def _chat_push_targets(session, order, *, author: str) -> Optional[tuple[str, str]]:
    """Куда слать пуш о новом сообщении: (platform, chat_id) второй стороне.

    Покупателю — его чат в мессенджере (нужен external_id аккаунта); владелице —
    её личный диалог (owner_chat_id). Если данных нет (ручной заказ, нет аккаунта)
    — None: сообщение сохраняем, пуш просто не уходит.
    """
    from shop.db.models import PlatformAccount
    platform = order.platform if order.platform in ("telegram", "max") else "telegram"
    if author == "buyer":
        # Пишет покупатель → пуш владелице.
        return platform, owner_chat_id(platform)
    acc = await session.get(PlatformAccount, order.account_id) if order.account_id else None
    if acc is None:
        return None
    return acc.platform, buyer_chat_id(acc.platform, acc.external_id)


async def owner_send_payment_details(request: web.Request) -> web.Response:
    """Владелица отправляет покупателю актуальные реквизиты как сообщение чата."""
    await _require_owner(request)
    number = request.match_info["number"]
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        # «актуальный» реквизит = активный, первый по sort_order (выбор владелицы в настройках)
        from sqlalchemy import select as _select
        payment = (await session.scalars(
            _select(PaymentDetail).where(PaymentDetail.is_active.is_(True))
            .order_by(PaymentDetail.sort_order).limit(1)
        )).first()
        if payment is None:
            return _err(400, "no_payment_details", "Нет актуальных реквизитов — добавьте в настройках")
        m = await chat_svc.send_payment_details(session, order, payment, author_id="")
        await session.flush()
        push = await _chat_push_targets(session, order, author="owner")
        view = chat_svc.message_view(m)

    # Реквизиты — это сообщение владелицы покупателю: пуш «Продавец ответил».
    if push is not None:
        platform, chat_id = push
        try:
            await notify_chat_reply(
                request.app[DISPATCHER_KEY], platform=platform, chat_id=chat_id,
                order_number=number, to_owner=False,
            )
        except Exception:
            logger.exception("не удалось отправить пуш по заказу %s", number)

    return web.json_response(view)


# ------------------------------------------------------------------ buyer: settings / delivery
async def _get_http_session(request: web.Request):
    """Общая исходящая сессия для внешних API доставки. Ленивая: создаётся в
    первом запросе (в правильном event loop — и на проде, и у TestClient) и
    переиспользуется; закрывается в on_shutdown (main.py)."""
    import aiohttp
    session = request.app.get(HTTP_KEY)
    if session is None or session.closed:
        session = aiohttp.ClientSession()
        request.app[HTTP_KEY] = session
    return session


async def owner_stock(request: web.Request) -> web.Response:
    """GET /api/owner/stock — все остатки одним списком + готовый CSV.

    Владелица просила окно «все остатки» с возможностью забрать файл: отдаём и
    строки (для таблицы на экране), и тот же CSV, который потом уйдёт в бота —
    файл и экран всегда совпадают.
    """
    from shop.services import stock_export

    await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        prods = await catalog_repo.list_products(session, only_active=False)
        for p in prods:
            await _load_product_media(session, p)
        rows = stock_export.stock_rows(prods)
    return web.json_response({
        "rows": rows,
        "csv": stock_export.build_stock_csv(rows),
        "filename": stock_export.stock_filename(),
    })


async def owner_stock_send(request: web.Request) -> web.Response:
    """POST /api/owner/stock/send — отправить файл остатков в личку бота."""
    from shop.services import stock_export

    a = await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        prods = await catalog_repo.list_products(session, only_active=False)
        for p in prods:
            await _load_product_media(session, p)
        rows = stock_export.stock_rows(prods)
    csv_text = stock_export.build_stock_csv(rows)
    filename = stock_export.stock_filename()
    platform = a.platform if a.platform in ("telegram", "max") else "telegram"
    chat_id = owner_chat_id(platform)
    from datetime import datetime, timezone as dt_timezone

    caption = f"Остатки на {datetime.now(dt_timezone.utc).strftime('%d.%m.%Y')}"

    dispatcher = request.app[DISPATCHER_KEY]

    def _send(api):
        async def _run():
            ok = await api.send_document(
                chat_id, filename, csv_text.encode("utf-8"), caption,
            )
            if ok:
                logger.info("остатки: файл %s отправлен в %s", filename, chat_id)
            else:
                logger.warning("остатки: файл %s НЕ отправлен в %s", filename, chat_id)
            return ok
        return _run()

    sent = bool(dispatcher.submit_notify(platform, _send)) if dispatcher else False
    return web.json_response({"ok": sent, "filename": filename, "to": platform})


async def delivery_options(request: web.Request) -> web.Response:
    """Публичные варианты доставки для мини-аппа (раньше фронт звал этот адрес,
    но маршрута не было — выбор всегда молча скрывался). Без initData: варианты
    не секретны, они и на витрине показаны."""
    from shop.db.models import Setting
    database = request.app[DB_KEY]
    async with database.session() as session:
        s = await session.get(Setting, "settings")
        val = (s.value if s else {}) or {}
        opts = delivery_options_or_default(val.get("delivery_options"))
    # наружу — только публичные поля (вдруг админка когда-нить хранит служебное)
    out = [
        {k: o.get(k, "") for k in (
            "id", "label", "approx_price", "note", "kind",
            "address_label", "phone_label",
        )}
        for o in opts if isinstance(o, dict) and o.get("id")
    ]
    return web.json_response(out)


async def delivery_points(request: web.Request) -> web.Response:
    """Подбор пунктов выдачи службы по городу. kind берём из НАСТРОЙКИ варианта
    (а не от клиента) — сервер решает, к какому внешнему сервису идти."""
    await _authenticate(request)  # любой авторизованный (покупатель/владелец)
    body = await _json_body(request)
    city = str(body.get("city") or "").strip()
    option_id = str(body.get("option_id") or "").strip()
    if len(city) < 2:
        return _err(400, "bad_request", "Укажите город")
    database = request.app[DB_KEY]
    async with database.session() as session:
        from shop.db.models import Setting
        s = await session.get(Setting, "settings")
        val = (s.value if s else {}) or {}
        # Ищем вариант и в настройках, и в значениях по умолчанию: пока владелица
        # не правила список, в БД пусто, а покупателю показываются варианты по
        # умолчанию — по их id и приходит option_id.
        kind = delivery_kind_of(option_id, val.get("delivery_options"))
    if kind not in ("pochta", "cdek", "fivepost"):
        return _err(400, "bad_request", "Этот вариант доставки не выбирает ПВЗ")
    try:
        points = await delivery_svc.find_points(
            await _get_http_session(request), kind, city)
    except delivery_svc.DeliveryLookupError as exc:
        # В интерфейс — только короткая причина (например «сервис ответил 417»).
        # Тело ответа службы (HTML антибот-страницы) идёт в лог: в подписи под
        # полем оно ломало разметку экрана.
        reason = " ".join(str(exc).split())[:60]
        logger.warning("подбор ПВЗ (%s, %s): %s | %s", kind, city, reason,
                       getattr(exc, "detail", "")[:200])
        return _err(502, "delivery_unavailable",
                    f"Служба доставки не ответила ({reason}). Попробуйте позже или "
                    "укажите адрес текстом в комментарии.")
    return web.json_response({"points": points})


# ------------------------------------------------------------------ owner
async def _require_owner(request: web.Request) -> Authed:
    a = await _authenticate(request)
    if a.role != "owner":
        raise _Forbidden()
    return a


class _Forbidden(Exception):
    pass


def _source_key(source: Optional[str], platform: Optional[str]) -> str:
    """Ключ источника заказа для «Обзора».

    Мини-апп разделяем по платформе: «Мини-апп Telegram» / «Мини-апп MAX».
    Остальное — телефон и «другое» (в том числе заказы с промо-кодом: их
    источник — та же витрина).
    """
    src = (source or "").strip().lower()
    plat = (platform or "").strip().lower()
    if src in ("", "miniapp") or src.startswith("promo"):
        return "miniapp_max" if plat == "max" else "miniapp_telegram"
    if src == "phone":
        return "phone"
    if src in ("telegram", "max"):
        return f"miniapp_{src}"
    return "other"


async def owner_upload_ticket(request: web.Request) -> web.Response:
    """POST /api/owner/uploads/ticket — одноразовая ссылка на приёмник MAX.

    Файл по ней браузер отправит напрямую в MAX: Amvera не увидит сам ролик,
    лимит прокси в 10 МБ перестаёт мешать. Токен бота наружу не отдаём —
    только адрес приёмника и медиа-токен.
    """
    from shop.messengers.max import MaxAdapter

    a = await _require_owner(request)
    if a.platform != "max":
        return _err(400, "platform", "Прямая загрузка доступна только в MAX")
    body = await _json_body(request)
    kind = "video" if str(body.get("kind")) == "video" else "photo"
    adapter = MaxAdapter()
    try:
        ticket = await adapter.client.create_upload(kind)
    finally:
        await adapter.close()
    if not ticket:
        return _err(502, "upload", "MAX не выдал ссылку на загрузку — попробуйте ещё раз")
    return web.json_response({**ticket, "kind": kind})


async def owner_upload_direct(request: web.Request) -> web.Response:
    """POST /api/owner/uploads/direct — запомнить медиа, залитое браузером в MAX."""
    from shop.media.upload import MediaUploadError, save_max_direct

    a = await _require_owner(request)
    if a.platform != "max":
        return _err(400, "platform", "Прямая загрузка доступна только в MAX")
    body = await _json_body(request)
    pid = _int(body.get("product_id"))
    token = str(body.get("token") or "").strip()
    kind = "video" if str(body.get("kind")) == "video" else "photo"
    filename = str(body.get("filename") or ("video.mp4" if kind == "video" else "photo.jpg"))
    if pid is None or not token:
        return _err(400, "bad_request", "Нужны товар и токен загрузки")
    database = request.app[DB_KEY]
    try:
        info = await save_max_direct(
            database, product_id=pid, token=token, kind=kind, filename=filename,
            variant_id=_int(body.get("variant_id")),
        )
    except LookupError as exc:
        return _err(404, "not_found", str(exc))
    except MediaUploadError as exc:
        return _err(400, "media", str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("медиа: прямая загрузка %s не удалась", filename)
        return _err(400, "media", f"MAX не принял файл: {exc}")
    return web.json_response(info)


# ---- owner: загрузка больших файлов частями (лимит прокси ~10 МБ на запрос)
async def owner_upload_start(request: web.Request) -> web.Response:
    """POST /api/owner/uploads — начать загрузку, вернуть upload_id."""
    from shop.media import chunked

    await _require_owner(request)
    return web.json_response({
        "upload_id": chunked.start(), "chunk_bytes": chunked.CHUNK_BYTES,
    })


async def owner_upload_chunk(request: web.Request) -> web.Response:
    """PUT /api/owner/uploads/{id}?offset=N — тело запроса = кусок файла."""
    from shop.media import chunked

    await _require_owner(request)
    upload_id = request.match_info["id"]
    offset = _int(request.query.get("offset"))
    data = await request.read()
    if not data:
        return _err(400, "bad_request", "Пустой кусок")
    try:
        size = chunked.append(upload_id, data, offset=offset)
    except chunked.UploadError as exc:
        return _err(400, "upload", str(exc))
    return web.json_response({"received": size})


async def owner_upload_finish(request: web.Request) -> web.Response:
    """POST /api/owner/uploads/{id}/finish — склеить и сохранить медиа товара."""
    from shop.media import chunked
    from shop.media.upload import MediaUploadError, detect_kind, save_product_media

    a = await _require_owner(request)
    upload_id = request.match_info["id"]
    body = await _json_body(request)
    pid = _int(body.get("product_id"))
    variant_id = _int(body.get("variant_id"))
    if pid is None:
        return _err(400, "bad_request", "Нужен товар")
    try:
        data = chunked.finish(upload_id)
    except chunked.UploadError as exc:
        return _err(400, "upload", str(exc))
    kind = detect_kind(data, str(body.get("filename") or "video.mp4"))
    if kind is None:
        return _err(400, "media", "Это не фото и не видео — выберите другой файл")
    database = request.app[DB_KEY]
    try:
        info = await save_product_media(
            database, product_id=pid, data=data,
            filename=str(body.get("filename") or "video.mp4"),
            kind=kind, platform=a.platform, variant_id=variant_id,
        )
    except MediaUploadError as exc:
        return _err(400, "media", str(exc))
    except LookupError as exc:
        return _err(404, "not_found", str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("медиа: сборка %s (%s) не удалась", body.get("filename"), kind)
        return _err(400, "media", f"Не удалось сохранить файл: {exc}")
    return web.json_response(info)


async def owner_upload_cancel(request: web.Request) -> web.Response:
    """DELETE /api/owner/uploads/{id} — бросить незаконченную загрузку."""
    from shop.media import chunked

    await _require_owner(request)
    chunked.discard(request.match_info["id"])
    return web.json_response({"ok": True})


# ---- шапка магазина: фото владелицы можно заменить из админки
async def _header_photo_url(session) -> Optional[str]:
    """Ссылка на загруженное фото шапки (None — шапка без фото)."""
    from shop.db.models import ProductMedia, Setting

    s = await session.get(Setting, "settings")
    val = (s.value if s else {}) or {}
    media_id = val.get("header_media_id")
    if not media_id:
        return None
    media = await session.get(ProductMedia, int(media_id))
    if media is None or media.is_broken:
        return None
    return f"/media/{media.id}"


async def header_photo(request: web.Request) -> web.Response:
    """GET /api/header-photo — какое фото показывать в шапке (для всех ролей)."""
    await _authenticate(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        return web.json_response({"url": await _header_photo_url(session)})


async def owner_header_photo_upload(request: web.Request) -> web.Response:
    """POST /api/owner/header-photo — заменить фото шапки (multipart)."""
    from shop.db.models import Setting
    from shop.media.upload import MediaUploadError, save_promo_cover

    a = await _require_owner(request)
    reader = await request.multipart()
    part = await reader.next()
    if part is None:
        return _err(400, "bad_request", "Ожидается файл фотографии")
    data = await part.read(decode=False)
    database = request.app[DB_KEY]
    try:
        # Товар не нужен: фото шапки — самостоятельная картинка (product_id=None)
        info = await save_promo_cover(
            database, data=data, filename=part.filename or "header.jpg",
            platforms=[a.platform] if a.platform in ("telegram", "max") else None,
        )
    except MediaUploadError as exc:
        return _err(400, "media", str(exc))
    async with database.session() as session:
        s = await session.get(Setting, "settings")
        val = dict((s.value if s else {}) or {})
        old_id = val.get("header_media_id")
        val["header_media_id"] = int(info["id"])
        if s is None:
            session.add(Setting(key="settings", value=val))
        else:
            s.value = val
        if old_id:
            from shop.media.upload import delete_media

            try:
                await delete_media(database, media_id=int(old_id))
            except Exception:  # noqa: BLE001 — старое фото могло уже уехать
                pass
        await session.flush()
    return web.json_response({"url": f"/media/{info['id']}"})


async def owner_header_photo_reset(request: web.Request) -> web.Response:
    """DELETE /api/owner/header-photo — убрать фото шапки (шапка без фото)."""
    from shop.db.models import Setting

    await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        s = await session.get(Setting, "settings")
        if s is not None:
            val = dict((s.value if s else {}) or {})
            val.pop("header_media_id", None)
            s.value = val
            await session.flush()
    return web.json_response({"url": None})


async def owner_stats(request: web.Request) -> web.Response:
    await _require_owner(request)
    database = request.app[DB_KEY]
    from sqlalchemy import func, select
    from shop.db.models import Order
    async with database.session() as session:
        rows = (await session.execute(
            select(Order.status, func.count(), func.coalesce(func.sum(Order.total), 0))
            .where(Order.source != "agent_sandbox")
            .group_by(Order.status)
        )).all()
        by_status = {k: 0 for k in STATUS_KEYS}
        for status, cnt, total in rows:
            by_status[status] = int(cnt or 0)
        # топ товаров по позициям
        from shop.db.models import OrderItem
        top_rows = (await session.execute(
            select(OrderItem.title_snap, func.sum(OrderItem.qty))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.source != "agent_sandbox")
            .group_by(OrderItem.title_snap).order_by(func.sum(OrderItem.qty).desc()).limit(10)
        )).all()
        # Источники: разделяем мини-апп по платформе — владелице важно видеть,
        # откуда пришёл заказ (Telegram или MAX), а не «miniapp» общей кучей.
        by_source_l = {}
        src_rows = (await session.execute(
            select(Order.source, Order.platform, func.count())
            .where(Order.source != "agent_sandbox")
            .group_by(Order.source, Order.platform)
        )).all()
        for src, platform, cnt in src_rows:
            key = _source_key(src, platform)
            by_source_l[key] = by_source_l.get(key, 0) + int(cnt or 0)
        merged = {
            "miniapp_telegram": by_source_l.get("miniapp_telegram", 0),
            "miniapp_max": by_source_l.get("miniapp_max", 0),
            "phone": by_source_l.get("phone", 0),
            "other": by_source_l.get("other", 0),
        }
        # Выручка: отменённые заказы НЕ считаем (иначе сумма завышена), а периоды
        # считаем все сразу — свайп по карточке показывает готовые цифры.
        from shop.services import stats_periods

        rev_rows = (await session.execute(
            select(Order.created_at, Order.total).where(
                Order.status != "cancelled", Order.source != "agent_sandbox"
            )
        )).all()
        buckets = stats_periods.revenue_buckets(
            [(created, total) for created, total in rev_rows]
        )
        revenue_total = sum(buckets.values(), Decimal("0.00"))
        # «за всё время» — это не сумма периодов (год короче истории), поэтому
        # отдельно считаем полную сумму без отменённых
        revenue_total = sum(
            (Decimal(str(total or 0)) for _created, total in rev_rows),
            Decimal("0.00"),
        )
        period = stats_periods.normalize_period(request.query.get("period"))
        period_total = buckets[period]
        total_customers = (await session.execute(
            select(func.count(func.distinct(Order.account_id)))
            .where(Order.account_id.is_not(None), Order.source != "agent_sandbox")
        )).scalar()
        repeat_customers = (await session.execute(
            select(func.count()).select_from(
                select(Order.account_id)
                .where(Order.account_id.is_not(None), Order.source != "agent_sandbox")
                .group_by(Order.account_id)
                .having(func.count() > 1)
                .subquery()
            )
        )).scalar()
    return web.json_response({
        "orders_by_status": by_status,
        "revenue_total": S.money(revenue_total),
        "revenue_period": S.money(period_total),
        # все периоды сразу: свайп по карточке выручки не ждёт запроса
        "revenue_by_period": {
            key: S.money(value) for key, value in buckets.items()
        },
        "period": period,
        "period_days": stats_periods.PERIOD_DAYS[period],
        "top_products": [{"title": t, "qty": int(q or 0), "unit": "шт"} for t, q in top_rows],
        "repeat_customers": int(repeat_customers or 0),
        "total_customers": int(total_customers or 0),
        "by_source": merged,
    })


async def owner_orders(request: web.Request) -> web.Response:
    await _require_owner(request)
    status = request.query.get("status")
    q = request.query.get("q")
    limit = min(max(_int(request.query.get("limit"), 50) or 50, 1), 100)
    offset = max(_int(request.query.get("offset"), 0) or 0, 0)
    cache_key = tenant_cache_key(f"{status or ''}:{q or ''}:{limit}:{offset}")
    cached = orders_cache.get(cache_key)
    if cached is not None:
        return web.json_response(cached)
    database = request.app[DB_KEY]
    async with database.session() as session:
        orders, total = await orders_svc.list_owner(
            session, status=status, q=q, limit=limit, offset=offset,
        )
        payload = {
            "orders": [S.owner_order_summary(o) for o in orders],
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(orders) < total,
        }
    orders_cache.set(cache_key, payload)
    return web.json_response(payload)


async def owner_order_detail(request: web.Request) -> web.Response:
    await _require_owner(request)
    number = request.match_info["number"]
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        return web.json_response(S.owner_order_full(order))


async def owner_order_paid(request: web.Request) -> web.Response:
    """PATCH /api/owner/orders/{number}/paid — отметка «Оплачено» (только владелица)."""
    await _require_owner(request)
    number = request.match_info["number"]
    body = await _json_body(request)
    paid = bool(body.get("paid"))
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        order.paid = paid
        await session.flush()
    invalidate_all()
    return web.json_response({"ok": True, "paid": paid})


async def owner_order_delete(request: web.Request) -> web.Response:
    """DELETE /api/owner/orders/{number} — удалить заказ полностью (любой статус)."""
    await _require_owner(request)
    number = request.match_info["number"]
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        await orders_svc.delete_order(session, order)
        return web.json_response({"ok": True, "number": number})


async def owner_order_status(request: web.Request) -> web.Response:
    await _require_owner(request)
    number = request.match_info["number"]
    body = await _json_body(request)
    to_status = str(body.get("to_status") or "")
    note = str(body.get("note") or "")
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        try:
            await orders_svc.change_status(session, order, to_status, actor="owner", note=note)
        except IllegalTransition as exc:
            return _err(409, "illegal_transition", str(exc))
        except orders_svc.OrderError as exc:
            return _err(400, "bad_status", str(exc))
        return web.json_response({"ok": True})


async def owner_order_tracking(request: web.Request) -> web.Response:
    await _require_owner(request)
    number = request.match_info["number"]
    body = await _json_body(request)
    new_tracking = str(body.get("tracking") or "").strip()
    database = request.app[DB_KEY]
    push = None
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        old_tracking = str((order.delivery or {}).get("tracking") or "").strip()
        await orders_svc.set_tracking(session, order, new_tracking)
        # Покупателю в чат — служебное сообщение с трек-номером (только когда
        # номер действительно появился/изменился, чтобы не дублировать).
        if new_tracking and new_tracking != old_tracking:
            await chat_svc.add_tracking_message(session, order, tracking=new_tracking)
            push = await _chat_push_targets(session, order, author="owner")
    if push is not None:
        platform, chat_id = push
        try:
            await notify_chat_reply(
                request.app[DISPATCHER_KEY], platform=platform, chat_id=chat_id,
                order_number=number, to_owner=False,
            )
        except Exception:
            logger.exception("не удалось отправить пуш о трек-номере %s", number)
    return web.json_response({"ok": True})


async def owner_checklist(request: web.Request) -> web.Response:
    await _require_owner(request)
    number = request.match_info["number"]
    item_id = _int(request.match_info["item_id"])
    body = await _json_body(request)
    done = bool(body.get("done"))
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        try:
            await orders_svc.toggle_checklist(session, order, item_id, done)
        except orders_svc.OrderError as exc:
            return _err(404, "not_found", str(exc))
        return web.json_response({"ok": True})


# ---- owner: правка состава существующего заказа
async def _owner_order_view(session, order) -> dict:
    """Свежая карточка заказа для ответа после правки."""
    await session.refresh(order, attribute_names=["items", "history"])
    for item in order.items:
        await session.refresh(item, attribute_names=["checklist"])
    return S.owner_order_full(order)


async def owner_order_add_item(request: web.Request) -> web.Response:
    """POST /api/owner/orders/{number}/items — добавить позицию в заказ."""
    await _require_owner(request)
    number = request.match_info["number"]
    body = await _json_body(request)
    pid = _int(body.get("product_id"))
    variant_id = _int(body.get("variant_id"))
    qty = _int(body.get("qty"), 1)
    if pid is None or qty is None or qty < 1:
        return _err(400, "bad_request", "Некорректные параметры")
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        try:
            await orders_svc.add_order_item(
                session, order, product_id=pid, variant_id=variant_id, qty=qty,
            )
        except orders_svc.OrderError as exc:
            return _err(400, "order_edit", str(exc))
        return web.json_response(await _owner_order_view(session, order))


async def owner_order_set_item(request: web.Request) -> web.Response:
    """PATCH /api/owner/orders/{number}/items/{item_id} {qty} — количество строки."""
    await _require_owner(request)
    number = request.match_info["number"]
    item_id = _int(request.match_info["item_id"])
    body = await _json_body(request)
    qty = _int(body.get("qty"))
    if item_id is None or qty is None:
        return _err(400, "bad_request", "Некорректные параметры")
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        try:
            await orders_svc.set_order_item_qty(session, order, item_id, qty)
        except orders_svc.OrderError as exc:
            return _err(400, "order_edit", str(exc))
        return web.json_response(await _owner_order_view(session, order))


async def owner_order_remove_item(request: web.Request) -> web.Response:
    """DELETE /api/owner/orders/{number}/items/{item_id} — убрать позицию."""
    await _require_owner(request)
    number = request.match_info["number"]
    item_id = _int(request.match_info["item_id"])
    if item_id is None:
        return _err(400, "bad_request", "Некорректные параметры")
    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        try:
            await orders_svc.remove_order_item(session, order, item_id)
        except orders_svc.OrderError as exc:
            return _err(400, "order_edit", str(exc))
        return web.json_response(await _owner_order_view(session, order))


async def owner_manual_order(request: web.Request) -> web.Response:
    await _require_owner(request)
    body = await _json_body(request)
    database = request.app[DB_KEY]
    # id товаров/фасовок фронт присылает строками (так они приходят из JSON
    # каталога); в БД это числа — иначе asyncpg падает на типе параметра.
    items: list[dict] = []
    for row in body.get("items") or []:
        pid = _int(row.get("product_id"))
        qty = _int(row.get("qty"), 1)
        if pid is None or qty is None or qty < 1:
            return _err(400, "bad_order", "Некорректная позиция заказа")
        items.append({
            "product_id": pid,
            "variant_id": _int(row.get("variant_id")),
            "qty": qty,
        })
    async with database.session() as session:
        try:
            order = await orders_svc.create_manual_order(
                session,
                customer_name=str(body.get("customer_name") or ""),
                customer_phone=str(body.get("customer_phone") or ""),
                platform=str(body.get("platform") or "other"),
                source=str(body.get("source") or "phone"),
                items=items,
                delivery=body.get("delivery") or {},
            )
        except (CartError, orders_svc.OrderError) as exc:
            return _err(400, "bad_order", str(exc))
        return web.json_response({"order_number": order.number})


# ---- owner: products
async def owner_reorder_products(request: web.Request) -> web.Response:
    """POST /api/owner/products/reorder — новый порядок товаров (drag-and-drop)."""
    await _require_owner(request)
    body = await _json_body(request)
    raw = body.get("ids")
    if not isinstance(raw, list) or not raw:
        return _err(400, "bad_request", "Нужен список id товаров")
    ids: list[int] = []
    for value in raw:
        pid = _int(value)
        if pid is not None:
            ids.append(pid)
    if not ids:
        return _err(400, "bad_request", "Нужен список id товаров")
    database = request.app[DB_KEY]
    async with database.session() as session:
        await catalog_repo.reorder_products(session, ids)
    return web.json_response({"ok": True, "count": len(ids)})


async def owner_products(request: web.Request) -> web.Response:
    await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        prods = await catalog_repo.list_products(
            session, only_active=False, with_relations=True,
        )
        return web.json_response([S.owner_product(p) for p in prods])


async def owner_product_get(request: web.Request) -> web.Response:
    """Один товар с фасовками и их фото (карточка редактирования)."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        p = await session.get(Product, pid)
        if p is None:
            return _err(404, "not_found", "Товар не найден")
        await _load_product_media(session, p)
        return web.json_response(S.owner_product(p))


async def owner_create_product(request: web.Request) -> web.Response:
    await _require_owner(request)
    body = await _json_body(request)
    title = str(body.get("title") or "").strip()
    if not title:
        return _err(400, "bad_request", "Нужно название")
    try:
        price = Decimal(str(body.get("price")))
    except Exception:
        return _err(400, "bad_request", "Некорректная цена")
    category_id = _int(body.get("category_id"))
    if category_id is None:
        return _err(400, "category_required", "Выберите раздел")
    database = request.app[DB_KEY]
    async with database.session() as session:
        from sqlalchemy import func as sa_func, select as sa_select

        from shop.db.models import Category
        from shop.db.models import Product as ProductModel

        if await session.get(Category, category_id) is None:
            return _err(400, "bad_category", "Раздел не найден")
        next_pos = int((await session.scalar(
            sa_select(sa_func.coalesce(sa_func.max(ProductModel.position), -1))
        )) or -1) + 1
        p = Product(
            title=title, description=str(body.get("description") or ""),
            price=price, stock=_int(body.get("stock")),
            category_id=category_id, is_active=True,
            position=next_pos,
        )
        session.add(p)
        await session.flush()
        return web.json_response({"id": str(p.id)})


async def owner_patch_product(request: web.Request) -> web.Response:
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    body = await _json_body(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        p = await session.get(Product, pid)
        if p is None:
            return _err(404, "not_found", "Товар не найден")
        if "title" in body: p.title = str(body["title"])
        if "description" in body: p.description = str(body["description"])
        if "price" in body:
            try: p.price = Decimal(str(body["price"]))
            except Exception: return _err(400, "bad_request", "Некорректная цена")
        if "stock" in body: p.stock = _int(body["stock"])
        if "category_id" in body:
            category_id = _int(body["category_id"])
            if category_id is None:
                return _err(400, "category_required", "Выберите раздел")
            from shop.db.models import Category

            if await session.get(Category, category_id) is None:
                return _err(400, "bad_category", "Раздел не найден")
            p.category_id = category_id
        if "is_active" in body: p.is_active = bool(body["is_active"])
        if "position" in body: p.position = _int(body["position"], 0)
        await session.flush()
        return web.json_response({"ok": True})


async def owner_hide_product(request: web.Request) -> web.Response:
    await _require_owner(request)
    return await _set_active(request, False)


async def owner_show_product(request: web.Request) -> web.Response:
    await _require_owner(request)
    return await _set_active(request, True)


async def _set_active(request: web.Request, active: bool) -> web.Response:
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        p = await session.get(Product, pid)
        if p is None:
            return _err(404, "not_found", "Товар не найден")
        p.is_active = active
        await session.flush()
        return web.json_response({"ok": True})


async def owner_delete_product(request: web.Request) -> web.Response:
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        p = await session.get(Product, pid)
        if p is None:
            return _err(404, "not_found", "Товар не найден")
        # не session.delete: товар может лежать в чьей-то корзине (cart_items
        # без ondelete) или быть обложкой промо — репозиторий чистит ссылки сам
        await catalog_repo.delete_products(session, [pid])
        await session.flush()
        return web.json_response({"ok": True})


# ---- media: прокси витрины и загрузка владельцем (Этап 3)

# ------------------------------------------------------------------ клиентские замеры
# Ограничение частоты: замеры нужны для диагностики, а не как канал трафика.
_perf_recent: dict[int, list[float]] = {}


async def perf_report(request: web.Request) -> web.Response:
    """POST /api/perf — клиент прислал, сколько шёл переход «тап → экран».

    Сервер только пишет в лог: по этим строкам видно, где именно теряется время
    (загрузка данных, отрисовка, декодирование видео), и не гадать по жалобам.
    """
    import time as _time

    a = await _authenticate(request)
    body = await _json_body(request)
    event = str(body.get("event") or "unknown")[:40]
    try:
        ms = int(body.get("ms") or 0)
    except (TypeError, ValueError):
        ms = 0
    ms = max(0, min(ms, 120_000))
    extra = {
        "videos": int(body.get("videos") or 0) if str(body.get("videos", "")).isdigit() else 0,
        "connection": str(body.get("connection") or "")[:20],
        "platform": a.platform,
    }

    now = _time.monotonic()
    perf_key = tenant_cache_key(str(a.account.id))
    hits = [t for t in _perf_recent.get(perf_key, []) if now - t < 60.0]
    if len(hits) >= 60:
        _perf_recent[perf_key] = hits
        return web.json_response({"ok": True})
    hits.append(now)
    _perf_recent[perf_key] = hits

    message = "perf: %s %s мс (видео: %s, сеть: %s, платформа: %s)"
    if ms >= 1500:
        logger.warning(message, event, ms, extra["videos"], extra["connection"], a.platform)
    else:
        logger.info(message, event, ms, extra["videos"], extra["connection"], a.platform)
    return web.json_response({"ok": True})


async def media(request: web.Request) -> web.StreamResponse:
    """GET /media/{id} — свежие байты (TG) или 302 на ссылку (MAX).

    Без авторизации: <img src> в мини-аппе заголовок X-Init-Data не шлёт, а
    сами идентификаторы не секретны (попасть в них можно только через каталог).
    """
    from shop.media.proxy import RedirectInfo, StreamInfo, fetch_media_bytes, stream_remote

    try:
        media_id = int(request.match_info["id"])
    except ValueError:
        return web.Response(status=404, text="Медиа недоступно")
    platform = request.query.get("platform", "telegram")
    message_ids = request.query.getall("mid", None)
    result = await fetch_media_bytes(
        request.app, media_id, platform=platform, message_ids=message_ids)
    if result is None:
        return web.Response(status=404, text="Медиа недоступно")
    if isinstance(result, StreamInfo):
        # видео идёт потоком: плеер начинает играть, не дожидаясь конца загрузки
        return await stream_remote(request, result.url, media_id=media_id)
    if isinstance(result, RedirectInfo):
        return web.HTTPFound(result.url)
    data, content_type = result
    # Range: без него <video> не может ни перемотать, ни показать первый кадр —
    # браузер считает, что файл «не поддерживает поиск», и плеер стоит пустым.
    headers = {
        "Cache-Control": "public, max-age=300",
        "Accept-Ranges": "bytes",
    }
    range_header = request.headers.get("Range", "")
    if data and range_header.startswith("bytes="):
        spec = range_header[len("bytes="):].split(",")[0].strip()
        start_raw, _, end_raw = spec.partition("-")
        try:
            if start_raw:
                start = int(start_raw)
                end = int(end_raw) if end_raw else len(data) - 1
            else:                        # «bytes=-500» — последние 500 байт
                length = int(end_raw)
                start = max(0, len(data) - length)
                end = len(data) - 1
        except ValueError:
            start, end = 0, len(data) - 1
        end = min(end, len(data) - 1)
        if start > end or start >= len(data):
            return web.Response(
                status=416, headers={"Content-Range": f"bytes */{len(data)}"},
            )
        chunk = data[start:end + 1]
        headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
        return web.Response(
            status=206, body=chunk, content_type=content_type, headers=headers,
        )
    return web.Response(body=data, content_type=content_type, headers=headers)


async def owner_upload_media(request: web.Request) -> web.Response:
    """POST /api/owner/products/{id}/media?kind=photo|video (multipart: file).

    Байты транзитом уходят в мессенджер, в БД — только идентификатор.
    Если kind не передан, тип определяем по содержимому файла.
    """
    from shop.media.upload import MediaUploadError, detect_kind, save_product_media

    a = await _require_owner(request)
    pid = _int(request.match_info["id"])
    kind = request.query.get("kind")
    if kind is not None and kind not in ("photo", "video"):
        return _err(400, "bad_request", "kind бывает photo или video")
    reader = await request.multipart()
    part = await reader.next()
    if part is None:
        return _err(400, "bad_request", "Ожидается multipart-файл")
    data = await part.read(decode=False)
    filename = part.filename or "file"
    if kind is None:
        kind = detect_kind(data, filename)
        if kind is None:
            return _err(400, "media", "Это не фото и не видео — выберите другой файл")
    database = request.app[DB_KEY]
    try:
        info = await save_product_media(
            database, product_id=pid, data=data,
            filename=filename, kind=kind, platform=a.platform,
        )
    except MediaUploadError as exc:
        return _err(400, "media", str(exc))
    except LookupError as exc:
        return _err(404, "not_found", str(exc))
    except NotImplementedError:
        return _err(
            400, "media",
            "Этот мессенджер не принимает такой тип файла. Попробуйте фото "
            "или пришлите файл другого формата.",
        )
    except Exception as exc:  # noqa: BLE001 — владелица должна видеть причину
        logger.exception("медиа: загрузка %s (%s) не удалась", filename, kind)
        return _err(
            400, "media",
            f"Не удалось загрузить {kind}: {exc}. Проверьте формат и размер файла.",
        )
    return web.json_response(info)


# ---- owner: фасовки (варианты) товара
def _variant_payload(body: dict) -> tuple[Optional[str], Optional[Decimal], Optional[int], bool]:
    """Разобрать тело запроса фасовки: (label, price, stock, stock_set)."""
    label = str(body.get("label") or "").strip() or None
    price = None
    if body.get("price") not in (None, ""):
        price = Decimal(str(body["price"]))
    stock_set = "stock" in body
    stock = _int(body["stock"]) if stock_set else None
    return label, price, stock, stock_set


async def owner_add_variant(request: web.Request) -> web.Response:
    """POST /api/owner/products/{id}/variants — добавить фасовку."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    body = await _json_body(request)
    try:
        label, price, stock, _ = _variant_payload(body)
    except Exception:
        return _err(400, "bad_request", "Некорректная цена")
    if not label or price is None or price < 0:
        return _err(400, "bad_request", "Нужны название и цена фасовки")
    database = request.app[DB_KEY]
    async with database.session() as session:
        if await session.get(Product, pid) is None:
            return _err(404, "not_found", "Товар не найден")
        variant = await variant_repo.add_variant(
            session, pid, label=label, price=price, stock=stock,
        )
        return web.json_response({"id": str(variant.id)})


async def owner_patch_variant(request: web.Request) -> web.Response:
    """PATCH /api/owner/variants/{id} — изменить название/цену/остаток."""
    await _require_owner(request)
    vid = _int(request.match_info["id"])
    body = await _json_body(request)
    try:
        label, price, stock, stock_set = _variant_payload(body)
    except Exception:
        return _err(400, "bad_request", "Некорректная цена")
    if label is not None and not label:
        return _err(400, "bad_request", "Пустое название фасовки")
    database = request.app[DB_KEY]
    async with database.session() as session:
        ok = await variant_repo.update_variant(
            session, vid, label=label, price=price,
            stock=stock, stock_set=stock_set,
        )
        if not ok:
            return _err(404, "not_found", "Фасовка не найдена")
        return web.json_response({"ok": True})


async def owner_delete_variant(request: web.Request) -> web.Response:
    """DELETE /api/owner/variants/{id} — убрать фасовку (фото уходят с ней)."""
    await _require_owner(request)
    vid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        ok = await variant_repo.delete_variant(session, vid)
        if not ok:
            return _err(404, "not_found", "Фасовка не найдена")
        return web.json_response({"ok": True})


async def owner_variant_media(request: web.Request) -> web.Response:
    """POST /api/owner/variants/{id}/media — фото конкретной фасовки.

    Необязательно: если у фасовки нет фото, витрина показывает фото товара.
    """
    from shop.media.upload import MediaUploadError, save_product_media

    a = await _require_owner(request)
    vid = _int(request.match_info["id"])
    reader = await request.multipart()
    part = await reader.next()
    if part is None:
        return _err(400, "bad_request", "Ожидается multipart-файл")
    data = await part.read(decode=False)
    database = request.app[DB_KEY]
    async with database.session() as session:
        variant = await variant_repo.get_variant(session, vid)
        if variant is None:
            return _err(404, "not_found", "Фасовка не найдена")
        product_id = int(variant.product_id)
    try:
        info = await save_product_media(
            database, product_id=product_id, data=data,
            filename=part.filename or "file", kind="photo", platform=a.platform,
            variant_id=vid,
        )
    except MediaUploadError as exc:
        return _err(400, "media", str(exc))
    except LookupError as exc:
        return _err(404, "not_found", str(exc))
    return web.json_response(info)


async def owner_reorder_media(request: web.Request) -> web.Response:
    """POST /api/owner/products/{id}/media/reorder — новый порядок медиа."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    body = await _json_body(request)
    raw = body.get("ids")
    if pid is None or not isinstance(raw, list):
        return _err(400, "bad_request", "Нужен список id медиа")
    ids = [mid for mid in (_int(v) for v in raw) if mid is not None]
    database = request.app[DB_KEY]
    async with database.session() as session:
        from sqlalchemy import select

        from shop.db import media_repo
        from shop.db.models import ProductMedia

        all_ids = [
            int(mid) for mid in (await session.scalars(
                select(ProductMedia.id)
                .where(ProductMedia.product_id == pid)
                .order_by(ProductMedia.sort_order, ProductMedia.id)
            )).all()
        ]
        if not all_ids:
            return _err(404, "not_found", "У товара нет медиа")
        # Сначала присланные (в их порядке), затем остальные — как были.
        ordered = [mid for mid in ids if mid in all_ids]
        ordered += [mid for mid in all_ids if mid not in ordered]
        await media_repo.reorder(session, pid, ordered)
    return web.json_response({"ok": True, "count": len(ordered)})


async def owner_delete_media(request: web.Request) -> web.Response:
    """DELETE /api/owner/media/{id} — убрать строку медиа из карточки."""
    from shop.media.upload import delete_media

    await _require_owner(request)
    media_id = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    ok = await delete_media(database, media_id=media_id)
    if not ok:
        return _err(404, "not_found", "Медиа не найдено")
    return web.json_response({"ok": True})


async def owner_backfill_tg_copies(request: web.Request) -> web.Response:
    """POST /api/owner/media/backfill-tg — досоздать Telegram-копии медиа из MAX.

    Нужен, чтобы медиа, загруженные только в MAX, получили tg_file_id: без него
    «Отправить мне» в Telegram теряет фото (Telegram не принимает MAX-токены).
    Работает порциями (по одной строке за раз), идемпотентно.
    """
    from shop.media.upload import backfill_tg_copies

    await _require_owner(request)
    from shop.media.proxy import MEDIA_DEPS_KEY

    deps = request.app[MEDIA_DEPS_KEY]
    try:
        made = await backfill_tg_copies(deps, limit=20)
    except Exception as exc:  # noqa: BLE001 — владелица должна видеть причину
        logger.exception("бэкфилл TG-копий не удался")
        return _err(500, "backfill", f"Не удалось досоздать TG-копии: {exc}")
    return web.json_response({"ok": True, "made": made})


# ---- owner: categories
async def owner_categories(request: web.Request) -> web.Response:
    await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        cats = await catalog_repo.list_categories(session, only_active=False)
        counts = await catalog_repo.product_counts_by_category(session)
        return web.json_response(S.category_tree(cats, counts))


async def owner_create_category(request: web.Request) -> web.Response:
    await _require_owner(request)
    body = await _json_body(request)
    name = str(body.get("name") or "").strip()
    if not name:
        return _err(400, "bad_request", "Нужно название")
    database = request.app[DB_KEY]
    async with database.session() as session:
        parent_id = _int(body.get("parent_id"))
        # родителем может быть только существующий раздел — иначе покупательское
        # дерево потеряет ветку (category_tree считает сирот корнями)
        if parent_id is not None and await catalog_repo.get_category(session, parent_id) is None:
            return _err(400, "bad_request", "Родительский раздел не найден")
        # эмодзи режем по VARCHAR(8): длинный составной эмодзи не должен ронять БД
        c = Category(name=name, parent_id=parent_id,
                     emoji=str(body.get("emoji") or "")[:8])
        session.add(c)
        await session.flush()
        return web.json_response({"id": str(c.id)})


async def owner_update_category(request: web.Request) -> web.Response:
    """Переименовать раздел / сменить эмодзи. Родителя не трогаем (перенос не делаем)."""
    await _require_owner(request)
    cid = _int(request.match_info["id"])
    body = await _json_body(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        c = await session.get(Category, cid)
        if c is None:
            return _err(404, "not_found", "Раздел не найден")
        if "name" in body:
            name = str(body["name"] or "").strip()
            if not name:
                return _err(400, "bad_request", "Нужно название")
            c.name = name
        if "emoji" in body:
            c.emoji = str(body["emoji"] or "")[:8]  # VARCHAR(8) — см. owner_create_category
        await session.flush()
        return web.json_response({"ok": True})


async def owner_delete_category(request: web.Request) -> web.Response:
    """Удалить раздел вместе с подразделами и их товарами (решение владелицы).

    Фронт сначала спрашивает подтверждение («там ещё остались товары») — счётчик
    берётся из product_count в списке. Ссылки (корзины, промо-обложки) чистит
    репозиторий; история заказов не страдает (позиции — снапшоты).
    """
    await _require_owner(request)
    cid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        c = await session.get(Category, cid)
        if c is None:
            return _err(404, "not_found", "Раздел не найден")
        subtree = await catalog_repo.collect_subtree_ids(session, cid)
        removed = await catalog_repo.delete_category_subtree(session, subtree)
        await session.flush()
        return web.json_response({"ok": True, "deleted_products": removed})


# ---- owner: payment details
async def owner_payment_list(request: web.Request) -> web.Response:
    await _require_owner(request)
    from sqlalchemy import select
    database = request.app[DB_KEY]
    async with database.session() as session:
        # Справочник владелицы: показываем ВСЕ реквизиты, а не только актуальный.
        rows = (await session.scalars(
            select(PaymentDetail).order_by(PaymentDetail.sort_order, PaymentDetail.id)
        )).all()
        return web.json_response([
            {"id": str(r.id), "label": r.label, "value": r.value, "is_active": bool(r.is_active)}
            for r in rows
        ])


async def owner_payment_create(request: web.Request) -> web.Response:
    await _require_owner(request)
    body = await _json_body(request)
    database = request.app[DB_KEY]
    from sqlalchemy import func as _func, select as _select
    async with database.session() as session:
        # Актуальный ровно один: первый добавленный реквизит становится актуальным,
        # остальные — нет (переключает владелица radio-кнопкой).
        has_active = (await session.scalar(
            _select(_func.count()).select_from(PaymentDetail).where(PaymentDetail.is_active.is_(True))
        )) or 0
        r = PaymentDetail(
            label=str(body.get("label") or ""),
            value=str(body.get("value") or ""),
            is_active=(has_active == 0),
        )
        session.add(r)
        await session.flush()
        return web.json_response({"id": str(r.id)})


async def owner_payment_patch(request: web.Request) -> web.Response:
    await _require_owner(request)
    rid = _int(request.match_info["id"])
    body = await _json_body(request)
    database = request.app[DB_KEY]
    from sqlalchemy import select as _select, update as _update
    async with database.session() as session:
        r = await session.get(PaymentDetail, rid)
        if r is None:
            return _err(404, "not_found", "Реквизит не найден")
        if "label" in body: r.label = str(body["label"])
        if "value" in body: r.value = str(body["value"])
        if "is_active" in body:
            want = bool(body["is_active"])
            if want:
                # radio-семантика: актуальный ровно один — снимаем флаг с остальных.
                await session.execute(
                    _update(PaymentDetail)
                    .where(PaymentDetail.id != rid)
                    .values(is_active=False)
                )
            r.is_active = want
        await session.flush()
        return web.json_response({"ok": True})


async def owner_payment_delete(request: web.Request) -> web.Response:
    await _require_owner(request)
    rid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        r = await session.get(PaymentDetail, rid)
        if r is None:
            return _err(404, "not_found", "Реквизит не найден")
        await session.delete(r)
        await session.flush()
        return web.json_response({"ok": True})


# ---- owner: settings
async def owner_get_settings(request: web.Request) -> web.Response:
    await _require_owner(request)
    from shop.db.models import Setting
    database = request.app[DB_KEY]
    async with database.session() as session:
        s = await session.get(Setting, "settings")
        val = (s.value if s else {}) or {}
        return web.json_response({
            "n_days_reminder": val.get("n_days_reminder", config.N_DAYS_REMINDER),
            "reminder_value": val.get("reminder_value", config.REMINDER_HOURS),
            "reminder_unit": val.get("reminder_unit", "hours"),
            "retention_days": val.get("retention_days", config.RETENTION_DAYS),
            "delivery_options": delivery_options_or_default(val.get("delivery_options")),
            "palette": val.get("palette", "warm"),
            "greeting_text": val.get("greeting_text", ""),
            "contact_phone": val.get("contact_phone", ""),
        })


async def owner_patch_settings(request: web.Request) -> web.Response:
    await _require_owner(request)
    from shop.db.models import Setting
    body = await _json_body(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        s = await session.get(Setting, "settings")
        val = dict((s.value if s else {}) or {})
        if "reminder_unit" in body:
            unit = str(body["reminder_unit"] or "").strip().lower()
            if unit not in ("hours", "days"):
                return _err(400, "bad_request", "reminder_unit должен быть hours или days")
            val["reminder_unit"] = unit
        if "reminder_value" in body:
            try:
                rv = int(body["reminder_value"])
            except (TypeError, ValueError):
                return _err(400, "bad_request", "reminder_value должен быть целым числом")
            if rv < 1:
                return _err(400, "bad_request", "reminder_value должен быть 1 или больше")
            val["reminder_value"] = rv
        if "palette" in body:
            pal = str(body["palette"] or "").strip().lower()
            if pal not in VALID_PALETTES:
                return _err(400, "bad_request", f"неизвестная палитра «{pal}»")
            val["palette"] = pal
        if "greeting_text" in body:
            gt = str(body["greeting_text"] or "")
            if len(gt) > 2000:
                return _err(400, "bad_request", "Текст приветствия слишком длинный (макс. 2000)")
            val["greeting_text"] = gt
        if "contact_phone" in body:
            ph = str(body["contact_phone"] or "").strip()
            if len(ph) > 64:
                return _err(400, "bad_request", "Телефон слишком длинный (макс. 64 символа)")
            val["contact_phone"] = ph
        for k in ("n_days_reminder", "retention_days", "delivery_options"):
            if k in body:
                if k == "delivery_options":
                    # вариант = {id,label,approx_price,note,kind}; kind — из белого
                    # списка, иначе опечатка в админке сломала бы оформление.
                    opts = body[k]
                    if not isinstance(opts, list):
                        return _err(400, "bad_request", "delivery_options — список")
                    for o in opts:
                        if not isinstance(o, dict) or not str(o.get("id") or "").strip():
                            return _err(400, "bad_request", "у варианта должен быть id")
                        if str(o.get("kind") or "") not in DELIVERY_KINDS:
                            return _err(400, "bad_request",
                                        f"неизвестный тип доставки «{o.get('kind')}»")
                val[k] = body[k]
        if s is None:
            session.add(Setting(key="settings", value=val))
        else:
            s.value = val
        await session.flush()
        # Кэш палитры в static_app — иначе index.html до 30 с отдавался бы
        # со старой палитрой («выбор держится до перезапуска»).
        from shop.api.static_app import invalidate_palette_cache

        invalidate_palette_cache()
        return web.json_response({"ok": True})


# ------------------------------------------------------------------ routing
def setup_api_routes(app: web.Application) -> None:
    r = app.router
    add = r.add_route
    # buyer
    add("GET", "/api/me", me)
    add("POST", "/api/perf", perf_report)
    add("GET", "/api/header-photo", header_photo)
    # вход из обычного браузера (Telegram Login Widget → cookie-сеанс)
    add("GET", "/api/web/config", web_config)
    add("POST", "/api/web/auth", web_auth)
    add("POST", "/api/web/auth/code", web_auth_code)
    add("POST", "/api/web/logout", web_logout)
    add("GET", "/api/catalog", catalog)
    add("GET", "/api/product/{id}", product)
    add("GET", "/api/cart", cart_get)
    add("POST", "/api/cart/add", cart_add)
    add("POST", "/api/cart/set", cart_set)
    add("POST", "/api/cart/remove", cart_remove)
    add("POST", "/api/orders/checkout", checkout)
    add("GET", "/api/orders/mine", my_orders)
    add("GET", "/api/orders/{number}/timeline", order_timeline)
    add("POST", "/api/orders/{number}/consent-contact", consent_contact)
    # чат заказа (покупатель видит свой, владелец — любой): GET список + POST сообщение
    add("GET", "/api/orders/{number}/messages", order_messages_get)
    add("POST", "/api/orders/{number}/messages", order_messages_post)
    add("DELETE", "/api/orders/{number}/messages/{message_id}", order_message_delete)
    # фото в чат: загрузка (initData) и отдача байтов (подписанный токен, <img>)
    add("POST", "/api/orders/{number}/messages/photo", order_message_photo)
    add("GET", "/api/chat/photo/{id}", chat_photo)
    # публичные варианты доставки + подбор ПВЗ выбранной службы по городу
    add("GET", "/api/delivery-options", delivery_options)
    add("POST", "/api/delivery/points", delivery_points)
    # owner
    add("GET", "/api/owner/stats", owner_stats)
    add("GET", "/api/owner/orders", owner_orders)
    add("GET", "/api/owner/orders/{number}", owner_order_detail)
    add("POST", "/api/owner/orders/manual", owner_manual_order)
    add("POST", "/api/owner/orders/{number}/status", owner_order_status)
    add("POST", "/api/owner/orders/{number}/tracking", owner_order_tracking)
    add("PATCH", "/api/owner/orders/{number}/paid", owner_order_paid)
    add("POST", "/api/owner/orders/{number}/payment-details", owner_send_payment_details)
    add("POST", "/api/owner/orders/{number}/checklist/{item_id}", owner_checklist)
    # правка состава заказа (добавить/убрать/изменить количество)
    add("POST", "/api/owner/orders/{number}/items", owner_order_add_item)
    add("PATCH", "/api/owner/orders/{number}/items/{item_id}", owner_order_set_item)
    add("DELETE", "/api/owner/orders/{number}/items/{item_id}", owner_order_remove_item)
    add("DELETE", "/api/owner/orders/{number}", owner_order_delete)
    add("GET", "/api/owner/products", owner_products)
    add("POST", "/api/owner/products/reorder", owner_reorder_products)
    add("GET", "/api/owner/stock", owner_stock)
    add("POST", "/api/owner/stock/send", owner_stock_send)
    add("POST", "/api/owner/products", owner_create_product)
    add("GET", "/api/owner/products/{id}", owner_product_get)
    add("PATCH", "/api/owner/products/{id}", owner_patch_product)
    add("POST", "/api/owner/products/{id}/hide", owner_hide_product)
    add("POST", "/api/owner/products/{id}/show", owner_show_product)
    add("DELETE", "/api/owner/products/{id}", owner_delete_product)
    # фасовки товара (варианты цены/объёма)
    add("POST", "/api/owner/products/{id}/variants", owner_add_variant)
    add("PATCH", "/api/owner/variants/{id}", owner_patch_variant)
    add("DELETE", "/api/owner/variants/{id}", owner_delete_variant)
    add("POST", "/api/owner/variants/{id}/media", owner_variant_media)
    add("GET", "/api/owner/categories", owner_categories)
    add("POST", "/api/owner/categories", owner_create_category)
    add("PATCH", "/api/owner/categories/{id}", owner_update_category)
    add("DELETE", "/api/owner/categories/{id}", owner_delete_category)
    add("GET", "/api/owner/payment-details", owner_payment_list)
    add("POST", "/api/owner/payment-details", owner_payment_create)
    add("PATCH", "/api/owner/payment-details/{id}", owner_payment_patch)
    add("DELETE", "/api/owner/payment-details/{id}", owner_payment_delete)
    add("GET", "/api/owner/settings", owner_get_settings)
    add("PATCH", "/api/owner/settings", owner_patch_settings)
    # фото шапки магазина (можно заменить из админки)
    add("POST", "/api/owner/header-photo", owner_header_photo_upload)
    add("DELETE", "/api/owner/header-photo", owner_header_photo_reset)
    # media
    add("POST", "/api/owner/products/{id}/media", owner_upload_media)
    # крупные файлы частями (входной прокси режет тело >10 МБ)
    add("POST", "/api/owner/uploads", owner_upload_start)
    add("POST", "/api/owner/uploads/ticket", owner_upload_ticket)
    add("POST", "/api/owner/uploads/direct", owner_upload_direct)
    add("PUT", "/api/owner/uploads/{id}", owner_upload_chunk)
    add("POST", "/api/owner/uploads/{id}/finish", owner_upload_finish)
    add("DELETE", "/api/owner/uploads/{id}", owner_upload_cancel)
    add("DELETE", "/api/owner/media/{id}", owner_delete_media)
    add("POST", "/api/owner/media/backfill-tg", owner_backfill_tg_copies)
    add("POST", "/api/owner/products/{id}/media/reorder", owner_reorder_media)
    add("GET", "/media/{id}", media)


def api_middleware_errorhandler_factory():
    """Превращает DBUnavailable/_Forbidden в аккуратные JSON-ответы (не 500 с traceback)."""
    @web.middleware
    async def middleware(request, handler):
        try:
            return await handler(request)
        except DBUnavailable:
            return _err(503, "db_unavailable", "Сервис временно недоступен. Попробуйте позже.")
        except _Forbidden:
            return _err(403, "forbidden", "Недостаточно прав")
        except MiniAppAuthError as exc:
            return _err(401, "auth", "Нужно открыть из мессенджера")
    return middleware
