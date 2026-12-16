"""Публичный машинный API для внешних агентов (`/v1/*`).

Отличия от внутреннего `/api/*`:
- авторизация по токену агента (`Authorization: Bearer …`), а не initData;
- деньги в копейках (`{"amount": 45000, "currency": "RUB"}`), без строк;
- только машинные коды ошибок — агент не должен парсить русский текст;
- никаких экранов/кнопок: одна операция — один вызов.

Политику (включены ли агенты, нужно ли подтверждение) задаёт владелец в
админке; здесь мы её только проверяем.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from aiohttp import web
from sqlalchemy import select

from shop.api.handlers import DB_KEY, _json_body, _load_product_media
from shop.db import catalog_repo
from shop.db.models import ApiAgent
from shop.services import agents as agents_svc
from shop.tenant_runtime import (
    feature_enabled,
    max_bot_token,
    max_owner_id,
    telegram_bot_token,
    telegram_owner_id,
)

ACCESS_ERRORS = {
    "unauthorized": (401, "unauthorized", "Нужен токен агента"),
    "agent_disabled": (403, "agents_disabled", "Агенты выключены владельцем"),
    "kind_disabled": (403, "kind_disabled", "Этот тип агента выключен владельцем"),
}


def _err(status: int, code: str, message: str, **details: Any) -> web.Response:
    payload: dict[str, Any] = {"code": code, "message": message}
    if details:
        payload["details"] = details
    return web.json_response({"error": payload}, status=status)


def _kopeks(value: Any) -> int:
    """Деньги в копейках: единственный безопасный формат для агента."""
    from decimal import Decimal, InvalidOperation

    try:
        return int((Decimal(str(value)) * 100).to_integral_value())
    except (InvalidOperation, TypeError, ValueError):
        return 0


def _money(value: Any) -> dict[str, Any]:
    return {"amount": _kopeks(value), "currency": "RUB"}


async def _auth(request: web.Request) -> tuple[Any, web.Response | None]:
    if not feature_enabled("agent_api"):
        return None, _err(403, "feature_disabled", "Агентский API выключен для магазина")
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    database = request.app[DB_KEY]
    async with database.session() as session:
        auth, problem = await agents_svc.authenticate(session, token)
        if problem:
            status, code, message = ACCESS_ERRORS[problem]
            return None, _err(status, code, message)
        if not agents_svc.check_rate(auth.agent.id, auth.settings.max_messages_per_minute):
            return None, web.json_response(
                {"error": {"code": "rate_limited", "message": "Слишком много запросов"}},
                status=429, headers={"Retry-After": "60"},
            )
    return auth, None


def _agent_payload(auth: Any) -> dict[str, Any]:
    return {
        "id": str(auth.agent.id),
        "name": auth.agent.name,
        "kind": auth.kind,
        "scopes": auth.scopes,
        "require_confirmation": auth.settings.require_confirmation,
        "sandbox": auth.settings.sandbox,
    }


# ------------------------------------------------------------------ meta
def _meta(auth: Any) -> dict[str, Any]:
    return {
        "name": "RawFerma",
        "api_version": "v1",
        "currency": "RUB",
        "money_format": "integer_minor_units",
        "openapi": "/v1/openapi.json",
        "mcp": "/mcp",
        "agent": _agent_payload(auth),
        "capabilities": {
            "catalog": True,
            "orders_draft": True,
            "orders_create": True,
            "chat": True,
            "events": True,
            "mcp": True,
        },
        "limits": {
            "requests_per_minute": auth.settings.max_messages_per_minute,
            "orders_per_hour": auth.settings.max_orders_per_hour,
        },
    }


# ------------------------------------------------------------------ каталог
def _variant(v: Any) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "label": v.label,
        "price": _money(v.price),
        "stock": v.stock,
        "is_active": bool(getattr(v, "is_active", True)),
        "media": [{"id": str(m.id), "kind": m.kind, "url": f"/media/{m.id}"}
                  for m in getattr(v, "media", []) if not m.is_broken],
    }


def _product_brief(p: Any) -> dict[str, Any]:
    first = next((m for m in getattr(p, "media", [])
                  if not m.is_broken and not getattr(m, "is_poster", False)), None)
    return {
        "id": str(p.id),
        "title": p.title,
        "price_from": _money(p.price),
        "has_variants": bool(getattr(p, "variants", [])),
        "stock": p.stock,
        "category_id": str(p.category_id) if p.category_id else None,
        "cover_url": f"/media/{first.id}" if first is not None else None,
    }


def _product_full(p: Any) -> dict[str, Any]:
    return {
        **_product_brief(p),
        "description": p.description or "",
        "variants": [_variant(v) for v in getattr(p, "variants", [])
                     if getattr(v, "is_active", True)],
        "media": [{"id": str(m.id), "kind": m.kind, "url": f"/media/{m.id}"}
                  for m in getattr(p, "media", [])
                  if not m.is_broken and not getattr(m, "is_poster", False)],
    }


async def v1_meta(request: web.Request) -> web.Response:
    auth, problem = await _auth(request)
    if problem:
        return problem
    return web.json_response(_meta(auth))


async def v1_catalog(request: web.Request) -> web.Response:
    auth, problem = await _auth(request)
    if problem:
        return problem
    limit = min(max(int(request.query.get("limit", "20") or 20), 1), 60)
    offset = max(int(request.query.get("offset", "0") or 0), 0)
    query = (request.query.get("q") or "").strip() or None
    category_id = request.query.get("category_id")
    database = request.app[DB_KEY]
    async with database.session() as session:
        products, total = await catalog_repo.list_products_page(
            session, limit=limit, offset=offset, query=query,
            category_id=int(category_id) if category_id else None,
            only_active=True,
        )
        return web.json_response({
            "products": [_product_brief(p) for p in products],
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(products) < total,
        })


async def v1_product(request: web.Request) -> web.Response:
    auth, problem = await _auth(request)
    if problem:
        return problem
    try:
        pid = int(request.match_info["id"])
    except ValueError:
        return _err(404, "not_found", "Товар не найден")
    database = request.app[DB_KEY]
    async with database.session() as session:
        product = await catalog_repo.get_product(session, pid)
        if product is None or not product.is_active:
            return _err(404, "not_found", "Товар не найден")
        await _load_product_media(session, product)
        return web.json_response(_product_full(product))


def openapi_spec() -> dict[str, Any]:
    """Минимальная, но валидная спецификация того, что уже работает.

    Дополняется по мере готовности черновиков/заказов/чата — агент читает её
    программно, поэтому «обещать» нерабочие ручки нельзя.
    """
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "RawFerma Agent API",
            "version": "1.0.0",
            "description": "Машинный доступ для ассистентов покупателя и владельца.",
        },
        "servers": [{"url": "/"}],
        "components": {
            "securitySchemes": {
                "agentToken": {"type": "http", "scheme": "bearer"},
            },
            "schemas": {
                "Money": {
                    "type": "object",
                    "required": ["amount", "currency"],
                    "properties": {
                        "amount": {"type": "integer", "description": "копейки"},
                        "currency": {"type": "string", "const": "RUB"},
                    },
                },
                "ProductBrief": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "title": {"type": "string"},
                        "price_from": {"$ref": "#/components/schemas/Money"},
                        "has_variants": {"type": "boolean"},
                        "stock": {"type": ["integer", "null"]},
                        "category_id": {"type": ["string", "null"]},
                        "cover_url": {"type": ["string", "null"]},
                    },
                },
                "Error": {
                    "type": "object",
                    "properties": {
                        "error": {
                            "type": "object",
                            "required": ["code", "message"],
                            "properties": {
                                "code": {"type": "string"},
                                "message": {"type": "string"},
                                "retryable": {"type": "boolean"},
                                "details": {"type": "object"},
                            },
                        }
                    },
                },
            },
        },
        "security": [{"agentToken": []}],
        "paths": {
            "/v1/meta": {
                "get": {"summary": "Визитка API и права агента",
                        "responses": {"200": {"description": "OK"}}},
            },
            "/v1/catalog": {
                "get": {
                    "summary": "Каталог порциями",
                    "parameters": [
                        {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                        {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                        {"name": "q", "in": "query", "schema": {"type": "string"}},
                        {"name": "category_id", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "OK"}, "401": {"$ref": "#/components/schemas/Error"}},
                },
            },
            "/v1/products/{id}": {
                "get": {
                    "summary": "Товар с фасовками и медиа",
                    "parameters": [{"name": "id", "in": "path", "required": True,
                                    "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "OK"}, "404": {"$ref": "#/components/schemas/Error"}},
                },
            },
            "/v1/orders/draft": {
                "post": {
                    "summary": "Черновик заказа: состав, итог, предупреждения",
                    "responses": {"200": {"description": "OK"}, "400": {"$ref": "#/components/schemas/Error"}},
                },
            },
            "/v1/orders": {
                "post": {
                    "summary": "Создать заказ из черновика (Idempotency-Key)",
                    "responses": {
                        "200": {"description": "Заказ создан"},
                        "409": {"$ref": "#/components/schemas/Error"},
                    },
                },
            },
            "/v1/orders/{number}": {
                "get": {"summary": "Статус и состав заказа",
                        "responses": {"200": {"description": "OK"}, "404": {"$ref": "#/components/schemas/Error"}}},
            },
            "/v1/orders/{number}/messages": {
                "get": {"summary": "Сообщения чата заказа",
                        "responses": {"200": {"description": "OK"}}},
                "post": {"summary": "Отправить сообщение (с пометкой агента)",
                         "responses": {"200": {"description": "OK"}, "429": {"$ref": "#/components/schemas/Error"}}},
            },
            "/v1/orders/{number}/status": {
                "post": {"summary": "Сменить статус заказа (ассистент владельца)",
                         "responses": {"200": {"description": "OK"},
                                       "403": {"$ref": "#/components/schemas/Error"},
                                       "409": {"$ref": "#/components/schemas/Error"}}},
            },
            "/v1/events": {
                "get": {"summary": "SSE-поток событий по заказам агента",
                        "responses": {"200": {"description": "text/event-stream"}}},
            },
            "/mcp": {
                "post": {"summary": "MCP (JSON-RPC 2.0): initialize, tools/list, tools/call",
                         "responses": {"200": {"description": "OK"}}},
            },
        },
    }


async def v1_openapi(request: web.Request) -> web.Response:
    return web.json_response(openapi_spec())


# ------------------------------------------------------------------ админка
async def owner_agent_settings_get(request: web.Request) -> web.Response:
    from shop.api.handlers import _require_owner

    await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        settings = await agents_svc.get_settings(session)
        return web.json_response(settings.as_dict())


async def owner_agent_settings_patch(request: web.Request) -> web.Response:
    from shop.api.handlers import _require_owner

    await _require_owner(request)
    body = await _json_body(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        settings = await agents_svc.update_settings(session, body)
        return web.json_response(settings.as_dict())


async def owner_agents_list(request: web.Request) -> web.Response:
    from shop.api.handlers import _require_owner

    await _require_owner(request)
    database = request.app[DB_KEY]
    async with database.session() as session:
        settings = await agents_svc.get_settings(session)
        rows = (await session.execute(
            select(ApiAgent).order_by(ApiAgent.id.desc())
        )).scalars().all()
        return web.json_response({
            "settings": settings.as_dict(),
            "agents": [
                {
                    "id": str(a.id), "name": a.name, "kind": a.kind,
                    "hint": a.token_hint, "is_active": bool(a.is_active),
                }
                for a in rows
            ],
        })


async def owner_agents_create(request: web.Request) -> web.Response:
    from shop.api.handlers import _require_owner

    await _require_owner(request)
    body = await _json_body(request)
    kind = str(body.get("kind") or "buyer")
    if kind not in ("buyer", "owner"):
        return _err(400, "bad_kind", "kind должен быть buyer или owner")
    database = request.app[DB_KEY]
    token = agents_svc.generate_token()
    async with database.session() as session:
        agent = ApiAgent(
            name=str(body.get("name") or "Агент")[:120],
            kind=kind,
            token_hash=agents_svc.hash_token(token),
            token_hint=agents_svc.token_hint(token),
            is_active=True,
        )
        session.add(agent)
        await session.flush()
        return web.json_response({
            "id": str(agent.id),
            "name": agent.name,
            "kind": agent.kind,
            # токен показывается ОДИН раз — в БД только хеш
            "token": token,
            "scopes": agents_svc.scopes_for(kind),
        })


async def owner_agents_delete(request: web.Request) -> web.Response:
    from shop.api.handlers import _require_owner

    await _require_owner(request)
    try:
        agent_id = int(request.match_info["id"])
    except ValueError:
        return _err(404, "not_found", "Агент не найден")
    database = request.app[DB_KEY]
    async with database.session() as session:
        agent = await session.get(ApiAgent, agent_id)
        if agent is None:
            return _err(404, "not_found", "Агент не найден")
        agent.is_active = False
        return web.json_response({"ok": True})




# ------------------------------------------------------------------ заказы
def _order_money(value: Any) -> dict[str, Any]:
    return _money(value)


def _wants_confirmation(auth: Any) -> bool:
    return bool(auth.settings.require_confirmation)


async def _load_products(session: Any, items: list[dict]) -> tuple[list[dict], list[str]]:
    """Проверить состав: товары/фасовки существуют и активны.

    Возвращает позиции с ценой и названием (копейки считаем отдельно) и
    предупреждения (например, «осталось меньше, чем просят»).
    """
    from decimal import Decimal

    from shop.db import variant_repo

    resolved: list[dict] = []
    warnings: list[str] = []
    for row in items[:50]:
        try:
            product_id = int(row.get("product_id"))
            qty = int(row.get("qty") or 0)
        except (TypeError, ValueError):
            return [], ["Некорректная позиция"]
        if qty < 1:
            return [], ["Количество должно быть больше нуля"]
        product = await catalog_repo.get_product(session, product_id)
        if product is None or not product.is_active:
            return [], [f"Товар {product_id} недоступен"]
        variant_id = row.get("variant_id")
        if variant_id:
            variant = await variant_repo.get_variant(session, int(variant_id))
            if variant is None or variant.product_id != product.id or not variant.is_active:
                return [], [f"Фасовка {variant_id} недоступна"]
            title = f"{product.title} ({variant.label})"
            price = Decimal(str(variant.price))
            stock = variant.stock
        else:
            title = product.title
            price = Decimal(str(product.price))
            stock = product.stock
        if stock is not None and qty > stock:
            warnings.append(f"{title}: осталось {stock} шт")
        resolved.append({
            "product_id": product.id,
            "variant_id": int(variant_id) if variant_id else None,
            "title": title,
            "price": str(price),
            "qty": qty,
            "stock": stock,
        })
    if not resolved:
        return [], ["Пустой состав заказа"]
    return resolved, warnings


async def v1_order_draft(request: web.Request) -> web.Response:
    """Черновик: считает итог и предупреждения, но ничего не создаёт."""
    auth, problem = await _auth(request)
    if problem:
        return problem
    body = await _json_body(request)
    if not auth.can("orders:write"):
        return _err(403, "forbidden", "Нет права создавать заказы")
    items = body.get("items") or []
    customer = body.get("customer") or {}
    if not isinstance(items, list) or not items:
        return _err(400, "bad_items", "Нужен список позиций")
    database = request.app[DB_KEY]
    async with database.session() as session:
        resolved, warnings = await _load_products(session, items)
    if not resolved:
        return _err(400, "bad_items", warnings[0] if warnings else "Пустой состав")

    total_kopeks = sum(
        _kopeks(row["price"]) * int(row["qty"]) for row in resolved
    )
    draft_items = [
        {
            "product_id": str(row["product_id"]),
            "variant_id": str(row["variant_id"]) if row["variant_id"] else None,
            "title": row["title"],
            "qty": row["qty"],
            "price": {"amount": _kopeks(row["price"]), "currency": "RUB"},
            "sum": {"amount": _kopeks(row["price"]) * int(row["qty"]), "currency": "RUB"},
        }
        for row in resolved
    ]
    payload = {
        "agent_id": int(auth.agent.id),
        "items": [
            {
                "product_id": row["product_id"], "variant_id": row["variant_id"],
                "qty": row["qty"], "title": row["title"], "price": row["price"],
            }
            for row in resolved
        ],
        "customer": {
            "name": str(customer.get("name") or "")[:120],
            "phone": str(customer.get("phone") or "")[:40],
        },
        "delivery": body.get("delivery") or {},
        "note": str(body.get("note") or "")[:500],
    }
    from shop.services.agent_draft import sign_draft

    return web.json_response({
        "draft_id": sign_draft(payload),
        "expires_in": 30 * 60,
        "items": draft_items,
        "total": {"amount": total_kopeks, "currency": "RUB"},
        "warnings": warnings,
        "require_confirmation": _wants_confirmation(auth),
    })


async def v1_order_create(request: web.Request) -> web.Response:
    """Создать заказ из подписанного черновика (с идемпотентностью)."""
    auth, problem = await _auth(request)
    if problem:
        return problem
    if not auth.can("orders:write"):
        return _err(403, "forbidden", "Нет права создавать заказы")
    body = await _json_body(request)
    from shop.services.agent_draft import verify_draft

    payload = verify_draft(str(body.get("draft_id") or ""))
    if payload is None:
        return _err(400, "bad_draft", "Черновик устарел или повреждён — создайте новый")
    if int(payload.get("agent_id") or 0) != int(auth.agent.id):
        return _err(403, "bad_draft", "Черновик создан другим агентом")

    confirmation = body.get("confirmation")
    if _wants_confirmation(auth) and not confirmation:
        return _err(
            409, "confirmation_required",
            "Владелец требует подтверждения человеком: передайте confirmation",
            retryable=False,
        )

    import hashlib
    import uuid

    idem = str(body.get("idempotency_key") or uuid.uuid4().hex)[:80]
    attempt_key = hashlib.sha256(f"agent:{auth.agent.id}:{idem}".encode("utf-8")).hexdigest()

    from shop.services import orders as orders_svc

    customer = payload.get("customer") or {}
    replay = False
    try:
        async with request.app[DB_KEY].session() as session:
            from shop.db.models import MiniAppAttempt

            existing_attempt = await session.get(MiniAppAttempt, attempt_key)
            replay = bool(existing_attempt and existing_attempt.order_number)
            order = await orders_svc.create_manual_order(
                session,
                customer_name=str(customer.get("name") or ""),
                customer_phone=str(customer.get("phone") or ""),
                platform="agent",
                source="agent_sandbox" if auth.settings.sandbox else "agent",
                items=payload.get("items") or [],
                delivery=payload.get("delivery") or {},
                note=str(payload.get("note") or ""),
                agent_id=int(auth.agent.id),
                attempt_id=attempt_key,
            )
            number = order.number
            total = order.total
            items_view = [
                {
                    "title": it.title_snap,
                    "qty": int(it.qty),
                    "price": _money(it.price_snap),
                    "sum": _money(Decimal(str(it.price_snap)) * int(it.qty)),
                }
                for it in (order.items or [])
            ]
    except Exception as exc:  # noqa: BLE001
        from shop.services.orders import OrderError

        if isinstance(exc, OrderError):
            return _err(400, "checkout_failed", str(exc))
        raise

    # Уведомляем владелицу о новом заказе агента (как и о заказе покупателя).
    # Повтор с тем же idempotency_key и заказы из песочницы не плодят пуши.
    if not replay and not auth.settings.sandbox:
        try:
            from shop import config
            from shop.api.dispatcher import DISPATCHER_KEY
            from shop.bot.notify import notify_owner

            owner_platform = ""
            if telegram_bot_token() and telegram_owner_id():
                owner_platform = "telegram"
            elif max_bot_token() and max_owner_id():
                owner_platform = "max"
            if owner_platform:
                await notify_owner(
                    request.app[DISPATCHER_KEY], request.app[DB_KEY],
                    platform=owner_platform, order_number=number,
                )
        except Exception:  # noqa: BLE001 — уведомление не должно ломать создание
            from shop import config

            config.logger.exception("не удалось уведомить владельца о заказе агента %s", number)

    return web.json_response({
        "number": number,
        "status": "new",
        "sandbox": getattr(order, "source", "") == "agent_sandbox",
        "total": _money(total),
        "items": items_view,
        "confirmation": {"by": (confirmation or {}).get("by", "agent")} if confirmation else None,
        "next_steps": [
            "Продавец подтвердит заказ",
            "Оплата — переводом; реквизиты придут в чат заказа",
        ],
        "chat_url": f"/app/#/order/{__import__('urllib.parse', fromlist=['quote']).quote(number, safe='')}/chat",
    })


def _agent_can_see_order(auth: Any, order: Any) -> bool:
    """Доступ агента к заказу: свой (buyer) или любой (owner) + граница песочницы."""
    if getattr(auth.settings, "sandbox", False):
        if getattr(order, "source", "") != "agent_sandbox":
            return False
    if "orders:status" not in auth.scopes and order.agent_id != auth.agent.id:
        return False
    return True


def _agent_order_view(order: Any) -> dict[str, Any]:
    """Единый формат заказа для /v1 (деньги — копейки, есть признак песочницы)."""
    return {
        "number": order.number,
        "status": order.status,
        "sandbox": getattr(order, "source", "") == "agent_sandbox",
        "total": _money(order.total),
        "created_at": order.created_at.isoformat() if order.created_at else "",
        "last_activity_at": order.last_activity_at.isoformat() if order.last_activity_at else "",
        "customer": {
            "name": order.customer_name or "",
            "phone": order.customer_phone or "",
        },
        "delivery": order.delivery or {},
        "items": [
            {
                "title": it.title_snap, "qty": int(it.qty),
                "price": _money(it.price_snap),
            }
            for it in (order.items or [])
        ],
    }


async def v1_order_get(request: web.Request) -> web.Response:
    auth, problem = await _auth(request)
    if problem:
        return problem
    number = request.match_info["number"]
    from shop.services import orders as orders_svc

    async with request.app[DB_KEY].session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        if not _agent_can_see_order(auth, order):
            return _err(404, "not_found", "Заказ не найден")
        return web.json_response(_agent_order_view(order))


async def v1_order_status(request: web.Request) -> web.Response:
    """POST /v1/orders/{number}/status — сменить статус (только ассистент владельца)."""
    auth, problem = await _auth(request)
    if problem:
        return problem
    if not auth.can("orders:status"):
        return _err(403, "forbidden", "Нет права менять статус заказа")
    body = await _json_body(request)
    to_status = str(body.get("to_status") or body.get("status") or "").strip()
    if not to_status:
        return _err(400, "bad_request", "Нужен to_status")
    note = str(body.get("note") or "")
    from shop.domain.orders import IllegalTransition
    from shop.services import orders as orders_svc

    async with request.app[DB_KEY].session() as session:
        order = await orders_svc.get_order(session, request.match_info["number"])
        if order is None or not _agent_can_see_order(auth, order):
            return _err(404, "not_found", "Заказ не найден")
        try:
            order = await orders_svc.change_status(
                session, order, to_status, actor="agent", note=note,
            )
        except IllegalTransition as exc:
            return _err(409, "illegal_transition", str(exc))
        except orders_svc.OrderError as exc:
            return _err(400, "bad_status", str(exc))
        return web.json_response(_agent_order_view(order))


async def v1_events(request: web.Request) -> web.StreamResponse:
    """GET /v1/events — SSE-поток событий по заказам этого агента."""
    import asyncio
    import json

    from shop.services import agent_events

    auth, problem = await _auth(request)
    if problem is not None:
        return problem
    if not (auth.can("orders:read") or auth.can("chat:read")):
        return _err(403, "forbidden", "Нет права слушать события")

    queue = agent_events.subscribe(int(auth.agent.id))
    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)
    try:
        await response.write(b": connected\n\n")
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=15.0)
            except asyncio.TimeoutError:
                await response.write(b": ping\n\n")
            else:
                payload = json.dumps(event, ensure_ascii=False)
                event_id = event.get("id", "")
                event_type = str(event.get("type") or "message")
                chunk = (
                    f"id: {event_id}\n"
                    f"event: {event_type}\n"
                    f"data: {payload}\n\n"
                )
                await response.write(chunk.encode("utf-8"))
            transport = request.transport
            if transport is None or transport.is_closing():
                break
    except (asyncio.CancelledError, ConnectionResetError, RuntimeError):
        pass
    finally:
        agent_events.unsubscribe(int(auth.agent.id), queue)
    return response


# ------------------------------------------------------------------ чат
async def _order_for_chat(request: web.Request, auth: Any, session: Any) -> Any:
    """Заказ для чата: покупательский агент — только свои заказы."""
    from shop.services import orders as orders_svc

    order = await orders_svc.get_order(session, request.match_info["number"])
    if order is None:
        return None
    if not _agent_can_see_order(auth, order):
        return None
    return order


async def v1_chat_messages(request: web.Request) -> web.Response:
    auth, problem = await _auth(request)
    if problem:
        return problem
    if not auth.can("chat:read"):
        return _err(403, "forbidden", "Нет права читать чат")
    from shop.db import chat_repo
    from shop.services import chat as chat_svc

    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await _order_for_chat(request, auth, session)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        after = request.query.get("after_id")
        rows = await chat_repo.list_messages(session, order.id)
        if after and after.isdigit():
            rows = [m for m in rows if int(m.id) > int(after)]
        return web.json_response({"messages": [chat_svc.message_view(m) for m in rows[-200:]]})


async def v1_chat_send(request: web.Request) -> web.Response:
    auth, problem = await _auth(request)
    if problem:
        return problem
    if not auth.can("chat:write"):
        return _err(403, "forbidden", "Нет права писать в чат")
    if not agents_svc.check_rate(auth.agent.id, auth.settings.max_messages_per_minute):
        return web.json_response(
            {"error": {"code": "rate_limited", "message": "Слишком часто"}},
            status=429, headers={"Retry-After": "60"},
        )
    body = await _json_body(request)
    text = str(body.get("text") or "").strip()
    if not text:
        return _err(400, "empty_message", "Пустое сообщение")
    from shop.services import chat as chat_svc

    database = request.app[DB_KEY]
    async with database.session() as session:
        order = await _order_for_chat(request, auth, session)
        if order is None:
            return _err(404, "not_found", "Заказ не найден")
        author = "owner" if auth.kind == "owner" else "buyer"
        message = await chat_svc.add_user_message(
            session, order, author=author, text=text[:4000],
            author_id=f"agent:{auth.agent.id}",
            agent_id=int(auth.agent.id), agent_name=auth.agent.name or "Ассистент",
        )
        await session.flush()
        return web.json_response(chat_svc.message_view(message))


# ------------------------------------------------------------------ MCP
class _SubRequest:
    """Лёгкая подмена aiohttp-Request: MCP-инструмент вызывает ту же ручку /v1.

    Так бизнес-логика не дублируется: MCP — только тонкий транспорт поверх
    уже проверенных HTTP-ручек (права, лимиты, валидация, формат денег).
    """

    def __init__(self, base: web.Request, *, body: Any = None,
                 query: Any = None, match_info: Any = None) -> None:
        self.app = base.app
        self.headers = base.headers
        self._body = body if body is not None else {}
        self.query = {str(k): str(v) for k, v in (query or {}).items()}
        self.match_info = dict(match_info or {})

    async def text(self) -> str:
        import json

        return json.dumps(self._body, ensure_ascii=False)


_MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_catalog",
        "description": "Поиск товаров в каталоге магазина: цены в копейках, наличие, медиа.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Поисковая строка"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 60},
                "offset": {"type": "integer", "minimum": 0},
                "category_id": {"type": "string"},
            },
        },
    },
    {
        "name": "get_product",
        "description": "Карточка товара с фасовками, ценами в копейках и медиа.",
        "inputSchema": {
            "type": "object",
            "properties": {"product_id": {"type": "string"}},
            "required": ["product_id"],
        },
    },
    {
        "name": "create_draft",
        "description": "Рассчитать состав и итог заказа. Ничего не создаёт; возвращает подписанный draft_id (30 мин).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "product_id": {"type": "string"},
                            "variant_id": {"type": "string"},
                            "qty": {"type": "integer", "minimum": 1},
                        },
                        "required": ["product_id", "qty"],
                    },
                },
                "customer": {"type": "object"},
                "delivery": {"type": "object"},
                "note": {"type": "string"},
            },
            "required": ["items"],
        },
    },
    {
        "name": "create_order",
        "description": "Создать заказ из черновика. При require_confirmation нужен confirmation от человека.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {"type": "string"},
                "idempotency_key": {"type": "string"},
                "confirmation": {"type": "object"},
            },
            "required": ["draft_id"],
        },
    },
    {
        "name": "get_order",
        "description": "Статус, состав, итог и история заказа.",
        "inputSchema": {
            "type": "object",
            "properties": {"number": {"type": "string"}},
            "required": ["number"],
        },
    },
    {
        "name": "list_messages",
        "description": "Сообщения чата заказа (по возрастанию времени).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "number": {"type": "string"},
                "after_id": {"type": "string"},
            },
            "required": ["number"],
        },
    },
    {
        "name": "send_message",
        "description": "Отправить сообщение в чат заказа (с пометкой, что пишет ассистент).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "number": {"type": "string"},
                "text": {"type": "string"},
                "client_msg_id": {"type": "string"},
                "agent": {"type": "object"},
            },
            "required": ["number", "text"],
        },
    },
]


async def _mcp_tool_call(request: web.Request, name: str, arguments: Any) -> Any:
    args = arguments if isinstance(arguments, dict) else {}

    def _need(*fields: str) -> None:
        missing = [f for f in fields if args.get(f) in (None, "")]
        if missing:
            raise ValueError(f"Не хватает аргумента: {', '.join(missing)}")

    if name == "search_catalog":
        query = {
            "query": args.get("query") or args.get("q") or "",
            "limit": args.get("limit"),
            "offset": args.get("offset"),
            "category_id": args.get("category_id"),
        }
        sub = _SubRequest(
            request,
            query={k: v for k, v in query.items() if v not in (None, "")},
        )
        return await v1_catalog(sub)
    if name == "get_product":
        _need("product_id")
        return await v1_product(_SubRequest(request, match_info={"id": str(args["product_id"])}))
    if name == "create_draft":
        return await v1_order_draft(_SubRequest(request, body=args))
    if name == "create_order":
        return await v1_order_create(_SubRequest(request, body=args))
    if name == "get_order":
        _need("number")
        return await v1_order_get(_SubRequest(request, match_info={"number": str(args["number"])}))
    if name == "list_messages":
        _need("number")
        q = {"after_id": args["after_id"]} if args.get("after_id") is not None else {}
        return await v1_chat_messages(
            _SubRequest(request, match_info={"number": str(args["number"])}, query=q)
        )
    if name == "send_message":
        _need("number", "text")
        body = {
            "text": args.get("text"),
            "client_msg_id": args.get("client_msg_id"),
            "agent": args.get("agent"),
        }
        return await v1_chat_send(
            _SubRequest(request, match_info={"number": str(args["number"])}, body=body)
        )
    raise ValueError(f"Неизвестный инструмент: {name}")


def _mcp_error(req_id: Any, code: int, message: str, *, status: int = 200) -> web.Response:
    return web.json_response(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status=status,
    )


def _mcp_tool_result(resp: web.Response) -> dict[str, Any]:
    import json

    text = getattr(resp, "text", None)
    if not isinstance(text, str):
        text = ""
    result: dict[str, Any] = {
        "content": [{"type": "text", "text": text}],
        "isError": int(getattr(resp, "status", 200)) >= 400,
    }
    try:
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001
        parsed = None
    if isinstance(parsed, dict):
        result["structuredContent"] = parsed
    return result


async def mcp_endpoint(request: web.Request) -> web.Response:
    """POST /mcp — MCP (JSON-RPC 2.0) поверх агентского API `/v1`.

    Поддерживаются методы MCP: initialize, notifications/initialized, ping,
    tools/list, tools/call. Транспорт — обычный HTTP POST с JSON; заголовок
    Authorization: Bearer <токен агента> обязателен.
    """
    import json

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return _mcp_error(None, -32700, "Parse error")
    if not isinstance(body, dict):
        return _mcp_error(None, -32600, "Invalid Request")
    req_id = body.get("id")
    auth, problem = await _auth(request)
    if problem is not None:
        status = int(getattr(problem, "status", 401))
        return _mcp_error(
            req_id, -32001,
            {401: "unauthorized", 403: "forbidden", 429: "rate_limited"}.get(status, "error"),
            status=status,
        )
    method = str(body.get("method") or "")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}

    if method == "initialize":
        protocol = str(params.get("protocolVersion") or "2025-03-26")
        return web.json_response({
            "jsonrpc": "2.0", "id": req_id,
            "result": {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "RawFerma", "version": "1.0"},
            },
        })
    if method == "notifications/initialized" or method.startswith("notifications/"):
        return web.Response(status=202)
    if method == "ping":
        return web.json_response({"jsonrpc": "2.0", "id": req_id, "result": {}})
    if method == "tools/list":
        return web.json_response({"jsonrpc": "2.0", "id": req_id, "result": {"tools": _MCP_TOOLS}})
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            resp = await _mcp_tool_call(request, name, arguments)
        except ValueError as exc:
            return _mcp_error(req_id, -32602, str(exc))
        except Exception as exc:  # noqa: BLE001 — ошибка инструмента не должна рвать MCP
            return web.json_response({
                "jsonrpc": "2.0", "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(
                        {"error": {"code": "tool_failed", "message": str(exc)}}, ensure_ascii=False
                    )}],
                    "isError": True,
                },
            })
        return web.json_response({"jsonrpc": "2.0", "id": req_id, "result": _mcp_tool_result(resp)})
    return _mcp_error(req_id, -32601, f"Метод не поддерживается: {method}")


def setup_agent_routes(app: web.Application) -> None:
    """Регистрирует /v1/* и админские ручки агентов."""
    app.router.add_get("/v1/meta", v1_meta)
    app.router.add_get("/v1/openapi.json", v1_openapi)
    app.router.add_get("/v1/catalog", v1_catalog)
    app.router.add_get("/v1/products/{id}", v1_product)
    app.router.add_post("/v1/orders/draft", v1_order_draft)
    app.router.add_post("/v1/orders", v1_order_create)
    app.router.add_get("/v1/orders/{number}", v1_order_get)
    app.router.add_get("/v1/orders/{number}/messages", v1_chat_messages)
    app.router.add_post("/v1/orders/{number}/messages", v1_chat_send)
    app.router.add_post("/v1/orders/{number}/status", v1_order_status)
    app.router.add_get("/v1/events", v1_events)
    # MCP (JSON-RPC 2.0) поверх тех же ручек: удобно подключать ИИ-клиенты.
    app.router.add_post("/mcp", mcp_endpoint)

    app.router.add_get("/api/owner/agents/settings", owner_agent_settings_get)
    app.router.add_patch("/api/owner/agents/settings", owner_agent_settings_patch)
    app.router.add_get("/api/owner/agents", owner_agents_list)
    app.router.add_post("/api/owner/agents", owner_agents_create)
    app.router.add_delete("/api/owner/agents/{id}", owner_agents_delete)
