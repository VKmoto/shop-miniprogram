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

from typing import Any

from aiohttp import web
from sqlalchemy import select

from shop.api.handlers import DB_KEY, _json_body, _load_product_media
from shop.db import catalog_repo
from shop.db.models import ApiAgent
from shop.services import agents as agents_svc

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
        "agent": _agent_payload(auth),
        "capabilities": {
            "catalog": True,
            "orders_draft": False,     # появится в следующем шаге ветки
            "orders_create": False,
            "chat": False,
            "events": False,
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


def setup_agent_routes(app: web.Application) -> None:
    """Регистрирует /v1/* и админские ручки агентов."""
    app.router.add_get("/v1/meta", v1_meta)
    app.router.add_get("/v1/openapi.json", v1_openapi)
    app.router.add_get("/v1/catalog", v1_catalog)
    app.router.add_get("/v1/products/{id}", v1_product)

    app.router.add_get("/api/owner/agents/settings", owner_agent_settings_get)
    app.router.add_patch("/api/owner/agents/settings", owner_agent_settings_patch)
    app.router.add_get("/api/owner/agents", owner_agents_list)
    app.router.add_post("/api/owner/agents", owner_agents_create)
    app.router.add_delete("/api/owner/agents/{id}", owner_agents_delete)
