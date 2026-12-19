"""Owner-эндпоинты раздела «Промо» (SPEC §6.6) — тонкий слой над promo_repo/services.

Паттерн ровно как в api/handlers.py: переиспользуем _require_owner / _json_body /
_err / _int / DB_KEY; авторизация и ошибка-хендлер — общие (через то же приложение).
Бизнес-логика НЕ здесь: CRUD идёт в promo_repo, сборка текста/кнопок и отправка —
в services.promo. Экспортируем setup_promo_routes(app); НЕ правим handlers.py
(подключение в main.create_app делает владелец — см. отчёт).

Формат ответов (JSON) для мини-аппа:
    promo       = {id, code, text, cover_media_id, targets, is_active, created_at}
    targets[i]  = {platform, chat_id, message_id?, pinned?}
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

from aiohttp import web

from shop.db import promo_repo
from shop.api.dispatcher import DISPATCHER_KEY
from shop.api.handlers import (
    DB_KEY,
    _err,
    _int,
    _json_body,
    _require_owner,
)
from shop.db import catalog_repo, media_repo
from shop.kit.i18n import t
from shop.services import promo as promo_svc


# ------------------------------------------------------------------ обложка: очистка осиротевших
async def _delete_orphan_cover(session, cover_media_id: Optional[int]) -> None:
    """Удалить строку обложки, если она больше нигде не нужна.

    Удаляем ТОЛЬКО обложки промо (product_id IS NULL) — фото товара не трогаем.
    Если на эту же строку ссылается другое промо-сообщение — не удаляем.
    """
    if cover_media_id is None:
        return
    media = await catalog_repo.get_media(session, cover_media_id)
    if media is None or getattr(media, "product_id", None) is not None:
        return  # нет строки или это медиа товара — удаляем только обложки промо
    # Ещё одно промо ссылается на ту же обложку? Тогда оставляем.
    still_used = await promo_repo.cover_used_by_other(session, cover_media_id)
    if still_used:
        return
    await media_repo.delete_media(session, cover_media_id)


# ------------------------------------------------------------------ сериализация промо
def _iso(dt) -> str:
    return dt.isoformat() if dt else ""


def serialize_promo(p) -> dict:
    """ORM PromoMessage → JSON для админки (id строкой, даты ISO, targets как есть)."""
    return {
        "id": str(p.id),
        "code": p.code,
        "text": p.text or "",
        "cover_media_id": None if p.cover_media_id is None else str(p.cover_media_id),
        "targets": list(p.targets or []),
        "is_active": bool(p.is_active),
        "created_at": _iso(p.created_at),
        # товарное промо (миграция 0020_promo_product)
        "product_id": None if getattr(p, "product_id", None) is None else str(p.product_id),
        "sections": list(getattr(p, "sections", None) or []),
        "excluded_media_ids": [str(i) for i in (getattr(p, "excluded_media_ids", None) or [])],
        "description_override": str(getattr(p, "description_override", "") or ""),
    }


def _normalize_excluded_media(raw: Any) -> list[int]:
    """Список id медиа, исключённых из промо → канон list[int] без дублей."""
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for item in raw:
        try:
            v = int(str(item).strip())
        except (TypeError, ValueError):
            continue
        if v > 0 and v not in out:
            out.append(v)
    return out


def _normalize_targets(raw: Any) -> list[dict]:
    """Привести присланный список чатов к канону [{platform,chat_id,message_id?,pinned?}].

    Пропускаем записи без chat_id/platform; platform приводим к lower; pinned по
    умолчанию True (владелец жмёт «Опубликовать+закрепить»). Остальные поля сохраняем.
    """
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        platform = str(item.get("platform") or "").strip().lower()
        chat_id = str(item.get("chat_id") or "").strip()
        if not platform or not chat_id:
            continue
        entry: dict = {"platform": platform, "chat_id": chat_id}
        message_id = item.get("message_id")
        entry["message_id"] = None if message_id in (None, "") else str(message_id)
        entry["pinned"] = bool(item.get("pinned", True))
        # Сохраняем произвольные доп. поля (title и т.п.), не затирая их.
        for k, v in item.items():
            if k not in entry:
                entry[k] = v
        out.append(entry)
    return out


# ------------------------------------------------------------------ handlers
async def promo_list(request: web.Request) -> web.Response:
    """GET /api/owner/promo — список промо-сообщений (свежие сверху).

    Query `only_active=1` — только активные (для «живого» выбора владелицей)."""
    await _require_owner(request)
    only_active = (request.query.get("only_active") or "").lower() in ("1", "true", "yes", "да")
    database = request.app[DB_KEY]
    async with database.session() as session:
        rows = await promo_repo.list_all(session, only_active=only_active)
        return web.json_response({"promo": [serialize_promo(p) for p in rows]})


async def promo_create(request: web.Request) -> web.Response:
    """POST /api/owner/promo — создать промо.

    Два вида:
    - классическое: {text, cover_media_id?, code?, is_active?, targets?};
    - товарное: {product_id, sections?, excluded_media_ids?, description_override?,
      code?, is_active?, targets?} — text не нужен, описание берётся из товара.
    """
    await _require_owner(request)
    body = await _json_body(request)
    text = str(body.get("text") or "").strip()
    product_id = _int(body.get("product_id"))
    if not text and product_id is None:
        return _err(400, "bad_request", "Нужен текст промо-сообщения или товар")
    code = promo_svc.normalize_promo_code(body.get("code"))
    cover_media_id = _int(body.get("cover_media_id"))
    is_active = body["is_active"] if "is_active" in body else True
    targets = _normalize_targets(body.get("targets"))
    sections = promo_svc.normalize_sections(body.get("sections"))
    excluded = _normalize_excluded_media(body.get("excluded_media_ids"))
    description_override = str(body.get("description_override") or "").strip()

    database = request.app[DB_KEY]
    async with database.session() as session:
        # Товарное промо: проверяем, что товар существует (FK иначе упал бы позже).
        if product_id is not None:
            if await catalog_repo.get_product(session, product_id, with_media=False) is None:
                return _err(404, "not_found", "Товар не найден")
        # Промо без медиа неэффективны: не даём создать/оставить без фото/видео.
        # Проверка здесь, при создании — отправка медиа не перепроверяет.
        candidate = SimpleNamespace(
            product_id=product_id, cover_media_id=cover_media_id,
            sections=sections, excluded_media_ids=excluded,
        )
        if not await promo_svc.promo_has_media(session, candidate):
            return _err(400, "no_media", t("promo.no_media_warning"))
        # Если код уже занят — аккуратно догенерируем (уникальность в колонке).
        if await promo_repo.get_by_code(session, code) is not None:
            code = promo_repo.generate_code()
        promo = await promo_repo.create(
            session,
            code=code,
            text=text or "",
            cover_media_id=cover_media_id,
            targets=targets,
            is_active=bool(is_active),
            product_id=product_id,
            sections=sections,
            excluded_media_ids=excluded,
            description_override=description_override,
        )
        return web.json_response(serialize_promo(promo))


async def promo_update(request: web.Request) -> web.Response:
    """PATCH /api/owner/promo/{id} — обновить text / cover_media_id / is_active / code."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    body = await _json_body(request)

    fields: dict = {}
    if "text" in body:
        text = str(body["text"] or "").strip()
        if not text:
            return _err(400, "bad_request", "Текст не может быть пустым")
        fields["text"] = text
    if "cover_media_id" in body:
        fields["cover_media_id"] = _int(body["cover_media_id"])
    if "is_active" in body:
        fields["is_active"] = bool(body["is_active"])
    if "code" in body:
        # Код меняем только валидным значением; при пересечении — догенерация ниже.
        fields["code"] = promo_svc.normalize_promo_code(body["code"])
    # Товарное промо: привязку к товару и блоки можно менять и после создания.
    if "product_id" in body:
        fields["product_id"] = _int(body.get("product_id"))
    if "sections" in body:
        fields["sections"] = promo_svc.normalize_sections(body.get("sections"))
    if "excluded_media_ids" in body:
        fields["excluded_media_ids"] = _normalize_excluded_media(body.get("excluded_media_ids"))
    if "description_override" in body:
        fields["description_override"] = str(body.get("description_override") or "").strip()

    database = request.app[DB_KEY]
    async with database.session() as session:
        promo = await promo_repo.get(session, pid)
        if promo is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
        old_cover = promo.cover_media_id
        if "code" in fields:
            clash = await promo_repo.get_by_code(session, fields["code"])
            if clash is not None and clash.id != pid:
                fields["code"] = promo_repo.generate_code()
        if fields.get("product_id") is not None:
            if await catalog_repo.get_product(session, fields["product_id"], with_media=False) is None:
                return _err(404, "not_found", "Товар не найден")
        # Промо без медиа неэффективны: проверяем ИТОГОВОЕ состояние после правки.
        # Берём текущее промо, накладываем изменения из body — и если медиа не
        # осталось, отказываем с напоминанием.
        merged_product_id = fields.get("product_id", promo.product_id)
        merged_cover_id = fields.get("cover_media_id", promo.cover_media_id)
        merged_sections = fields.get("sections", promo.sections)
        merged_excluded = fields.get("excluded_media_ids", promo.excluded_media_ids)
        candidate = SimpleNamespace(
            product_id=merged_product_id, cover_media_id=merged_cover_id,
            sections=merged_sections, excluded_media_ids=merged_excluded,
        )
        if not await promo_svc.promo_has_media(session, candidate):
            return _err(400, "no_media", t("promo.no_media_warning"))
        if fields:
            await promo_repo.update(session, pid, **fields)
        # Сменили обложку — убираем старую, если она осиротела (была обложкой промо).
        if "cover_media_id" in fields and fields["cover_media_id"] != old_cover:
            await _delete_orphan_cover(session, old_cover)
        promo = await promo_repo.get(session, pid)
        return web.json_response(serialize_promo(promo))


async def promo_delete(request: web.Request) -> web.Response:
    """DELETE /api/owner/promo/{id} — удалить промо-сообщение и его обложку."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        promo = await promo_repo.get(session, pid)
        if promo is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
        old_cover = promo.cover_media_id
        await promo_repo.delete(session, pid)
        await _delete_orphan_cover(session, old_cover)
        return web.json_response({"ok": True})


async def promo_upload_cover(request: web.Request) -> web.Response:
    """POST /api/owner/promo/{id}/cover (multipart: file) — загрузить обложку промо.

    Байты уходят в обе включённые платформы, в БД — одна строка ProductMedia с
    product_id=None; она же становится cover_media_id этого промо. Старая обложка,
    если была, удаляется (осиротевшая). kind всегда photo.
    """
    from shop.media import upload as media_upload

    await _require_owner(request)
    pid = _int(request.match_info["id"])
    reader = await request.multipart()
    part = await reader.next()
    if part is None:
        return _err(400, "bad_request", "Ожидается multipart-файл")
    data = await part.read(decode=False)
    database = request.app[DB_KEY]
    async with database.session() as session:
        promo = await promo_repo.get(session, pid)
        if promo is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
        old_cover = promo.cover_media_id
    try:
        info = await media_upload.save_promo_cover(
            database, data=data, filename=part.filename or "cover",
        )
    except media_upload.MediaUploadError as exc:
        return _err(400, "media", str(exc))
    new_cover = info["id"]
    async with database.session() as session:
        if await promo_repo.get(session, pid) is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
        await promo_repo.update(session, pid, cover_media_id=new_cover)
        # Старая обложка больше не нужна (её заменили) — убираем, если осиротела.
        if old_cover is not None and old_cover != new_cover:
            await _delete_orphan_cover(session, old_cover)
        promo = await promo_repo.get(session, pid)
        return web.json_response(serialize_promo(promo))


async def promo_send_me(request: web.Request) -> web.Response:
    """POST /api/owner/promo/{id}/send-me — «Отправить мне» (TG): владелица перешлёт/закрепит сама."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        promo = await promo_repo.get(session, pid)
        if promo is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
        # Промо без медиа неэффективны: проверяем СИНХРОННО до постановки задачи
        # в воркер, чтобы владелица сразу увидела всплывающее сообщение о том,
        # что не так (а не «отправлено», но молча пустое).
        if not await promo_svc.promo_has_media(session, promo):
            return _err(400, "no_media", t("promo.no_media_warning"))
    dispatcher = request.app[DISPATCHER_KEY]
    delivered = await promo_svc.send_promo_to_owner(dispatcher, database, promo_id=pid)
    if not delivered:
        return _err(502, "not_delivered", "Не удалось поставить сообщение в очередь ни на одну платформу")
    return web.json_response({"ok": True, "delivered": True})


async def promo_publish(request: web.Request) -> web.Response:
    """POST /api/owner/promo/{id}/publish — пост+pin в явный список MAX-чатов."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    database = request.app[DB_KEY]
    async with database.session() as session:
        if await promo_repo.get(session, pid) is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
    dispatcher = request.app[DISPATCHER_KEY]
    result = await promo_svc.publish_to_max_targets(dispatcher, database, promo_id=pid)
    return web.json_response({"ok": True, **result})


async def promo_set_targets(request: web.Request) -> web.Response:
    """PUT /api/owner/promo/{id}/targets — задать список MAX-чатов [{chat_id,...}]."""
    await _require_owner(request)
    pid = _int(request.match_info["id"])
    body = await _json_body(request)
    # Тело: {"targets":[...]} либо голый список.
    raw_targets = body.get("targets") if isinstance(body, dict) else body
    targets = _normalize_targets(raw_targets)
    database = request.app[DB_KEY]
    async with database.session() as session:
        if await promo_repo.get(session, pid) is None:
            return _err(404, "not_found", "Промо-сообщение не найдено")
        await promo_repo.set_targets(session, pid, targets)
        promo = await promo_repo.get(session, pid)
        return web.json_response(serialize_promo(promo))


# ------------------------------------------------------------------ routing
def setup_promo_routes(app: web.Application) -> None:
    """Зарегистрировать owner-роуты «Промо». Вызвать из main.create_app
    рядом с setup_api_routes(app) (сам handlers.py не трогаем)."""
    r = app.router
    add = r.add_route
    add("GET", "/api/owner/promo", promo_list)
    add("POST", "/api/owner/promo", promo_create)
    add("PATCH", "/api/owner/promo/{id}", promo_update)
    add("DELETE", "/api/owner/promo/{id}", promo_delete)
    add("POST", "/api/owner/promo/{id}/send-me", promo_send_me)
    add("POST", "/api/owner/promo/{id}/publish", promo_publish)
    add("POST", "/api/owner/promo/{id}/cover", promo_upload_cover)
    add("PUT", "/api/owner/promo/{id}/targets", promo_set_targets)
