"""Браузерная панель хостера (этап 4).

Минимальный серверный HTML без SPA-сборки: вход по паролю + TOTP, список
магазинов, создание магазина (ставит provisioning job), приостановка/возврат и
повтор provisioning. Доступ только на admin-хосте.
"""
from __future__ import annotations

import html
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import quote

from aiohttp import web
from sqlalchemy import delete, select

from shop.control.auth import (
    hash_password,
    new_csrf_token,
    new_session_token,
    token_hash,
    verify_password,
    verify_totp,
)
from shop.control.crypto import SecretBox
from shop.control.db import control_database
from shop.control.models import (
    AdminSession,
    AdminUser,
    AuditLog,
    ProvisioningJob,
    Tenant,
)
from shop.control.registry import (
    BotSpec,
    create_tenant,
    get_tenant_bots,
    get_tenant_by_host,
    get_tenant_by_slug,
    get_tenant_primary_host,
    list_tenants,
    validate_slug,
)
from shop.control.settings import admin_host, platform_domain, platform_master_key

COOKIE = "shop_admin_session"
SESSION_TTL_S = 12 * 3600
CSRF_FIELD = "csrf"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _host(request: web.Request) -> str:
    return (request.host or "").split(":", 1)[0].strip().lower()


def _is_admin_host(request: web.Request) -> bool:
    return _host(request) == admin_host()


def _admin_only(request: web.Request) -> None:
    if not _is_admin_host(request):
        raise web.HTTPNotFound()


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _page(title: str, body: str, *, csrf: str = "") -> str:
    return (
        "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>" + _e(title) + " — панель хостера</title><style>"
        "body{margin:0;background:#f5f2ec;color:#28221c;font:15px/1.45 system-ui,Segoe UI,Arial,sans-serif}"
        "main{max-width:1100px;margin:0 auto;padding:28px 18px 60px}"
        "h1{font-size:26px;margin:0 0 6px}h2{font-size:18px;margin:26px 0 10px}"
        "a{color:#38643d}.muted{color:#766b5e}.card{background:#fff;border:1px solid #e4dccf;border-radius:14px;padding:18px;margin:12px 0;box-shadow:0 3px 14px rgba(55,40,20,.05)}"
        "table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e4dccf;border-radius:12px;overflow:hidden}"
        "th,td{padding:10px 9px;border-bottom:1px solid #eee7dc;text-align:left;vertical-align:top;font-size:14px}"
        "th{background:#efe9de;font-weight:600}tr:last-child td{border-bottom:0}"
        ".pill{display:inline-block;padding:2px 8px;border-radius:999px;background:#e8efe4;font-size:12px}"
        ".error{color:#a33d27}.ok{color:#38643d}.small{font-size:12px;color:#766b5e}"
        "input,textarea,button{font:inherit}input[type=text],input[type=password],input[type=number],select,textarea{width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid #cfc5b7;border-radius:8px;background:#fff}"
        "label{display:block;margin:10px 0 4px;font-size:13px;font-weight:600}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0 16px}"
        "button,button[type=submit]{cursor:pointer;border:1px solid #c8bca9;border-radius:8px;padding:8px 13px;background:#fff;color:#28221c}"
        "button.primary{background:#38643d;color:#fff;border-color:#38643d}"
        "button.danger{color:#9b3324}"
        "form.inline{display:inline-block;margin:2px 4px 2px 0}.topline{display:flex;justify-content:space-between;gap:12px;align-items:center}"
        "details{margin:10px 0}summary{cursor:pointer;font-weight:600}"
        "</style></head><body><main>" + body + "</main></body></html>"
    )


def _html(title: str, body: str, *, csrf: str = "", status: int = 200) -> web.Response:
    return web.Response(
        text=_page(title, body, csrf=csrf), status=status,
        content_type="text/html", charset="utf-8",
        headers={"Cache-Control": "no-store"},
    )


def _redirect(path: str) -> web.HTTPFound:
    return web.HTTPFound(path)


def _secure(request: web.Request) -> bool:
    return bool(request.secure or (request.headers.get("X-Forwarded-Proto") or "").lower() == "https")


async def _session_for(request: web.Request) -> Optional[tuple[AdminUser, AdminSession]]:
    token = request.cookies.get(COOKIE, "")
    if not token:
        return None
    database = control_database()
    try:
        async with database.session() as session:
            row = (await session.execute(
                select(AdminSession, AdminUser)
                .join(AdminUser, AdminUser.id == AdminSession.user_id)
                .where(
                    AdminSession.token_hash == token_hash(token),
                    AdminSession.expires_at > utcnow(),
                    AdminUser.is_active.is_(True),
                )
            )).first()
            if row is None:
                return None
            return row[1], row[0]
    finally:
        await database.dispose()


def _login_page(error: str = "") -> web.Response:
    error_html = f'<p class="error">{_e(error)}</p>' if error else ""
    body = (
        "<h1>Панель хостера</h1><p class=\"muted\">Вход в управление магазинами</p>"
        + error_html +
        "<div class=\"card\" style=\"max-width:380px\">"
        "<form method=\"post\" action=\"/admin/login\">"
        "<label for=\"login\">Логин</label><input id=\"login\" name=\"login\" type=\"text\" autocomplete=\"username\" required>"
        "<label for=\"password\">Пароль</label><input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"current-password\" required>"
        "<label for=\"code\">Код из приложения-аутентификатора</label>"
        "<input id=\"code\" name=\"code\" type=\"text\" inputmode=\"numeric\" autocomplete=\"one-time-code\" placeholder=\"6 цифр\" required>"
        "<p style=\"margin-top:16px\"><button class=\"primary\" type=\"submit\">Войти</button></p>"
        "</form></div>"
    )
    return _html("Вход", body)


async def login_get(request: web.Request) -> web.Response:
    _admin_only(request)
    return _login_page()


async def login_post(request: web.Request) -> web.Response:
    _admin_only(request)
    form = await request.post()
    login = str(form.get("login") or "").strip()
    password = str(form.get("password") or "")
    code = str(form.get("code") or "")
    database = control_database()
    try:
        async with database.session() as session:
            user = await session.scalar(select(AdminUser).where(AdminUser.login == login))
            error = ""
            if user is None or not user.is_active or not verify_password(password, user.password_hash):
                error = "Неверный логин или пароль"
            elif not user.totp_secret_enc:
                error = "Для пользователя не настроен TOTP"
            else:
                try:
                    secret = SecretBox(platform_master_key()).decrypt(user.totp_secret_enc)
                except Exception:
                    secret = ""
                if not secret or not verify_totp(secret, code):
                    error = "Неверный код аутентификатора"
            if error:
                return _login_page(error)
            token = new_session_token()
            csrf = new_csrf_token()
            expires = utcnow() + timedelta(seconds=SESSION_TTL_S)
            session.add(AdminSession(
                user_id=user.id, token_hash=token_hash(token), csrf_token=csrf,
                expires_at=expires,
            ))
            user.last_login_at = utcnow()
            session.add(AuditLog(
                actor=user.login, action="admin.login", target=user.login,
                details={"ok": True}, ip=request.remote,
            ))
    finally:
        await database.dispose()
    resp = _redirect("/admin/")
    resp.set_cookie(
        COOKIE, token, max_age=SESSION_TTL_S, httponly=True, samesite="Lax",
        secure=_secure(request), path="/",
    )
    return resp


async def logout(request: web.Request) -> web.Response:
    _admin_only(request)
    token = request.cookies.get(COOKIE, "")
    if token:
        database = control_database()
        try:
            async with database.session() as session:
                await session.execute(delete(AdminSession).where(AdminSession.token_hash == token_hash(token)))
                session.add(AuditLog(actor="admin", action="admin.logout", target="panel", details={}, ip=request.remote))
        finally:
            await database.dispose()
    resp = _redirect("/admin/login")
    resp.del_cookie(COOKIE, path="/")
    return resp


async def _dashboard_data() -> list[dict[str, Any]]:
    database = control_database()
    rows: list[dict[str, Any]] = []
    try:
        async with database.session() as session:
            tenants = await list_tenants(session)
            jobs = list((await session.scalars(
                select(ProvisioningJob).order_by(ProvisioningJob.id.desc())
            )).all())
            latest_jobs: dict[str, ProvisioningJob] = {}
            for job in jobs:
                latest_jobs.setdefault(str(job.tenant_id), job)
            for tenant in tenants:
                bots = await get_tenant_bots(session, tenant.id)
                host = await get_tenant_primary_host(session, tenant.id)
                rows.append({
                    "tenant": tenant,
                    "host": host or tenant.subdomain,
                    "bots": bots,
                    "job": latest_jobs.get(str(tenant.id)),
                })
    finally:
        await database.dispose()
    return rows


def _dashboard_html(rows: list[dict[str, Any]], csrf: str, notice: str = "", error: str = "") -> str:
    parts: list[str] = []
    parts.append(
        "<div class=\"topline\"><div><h1>Магазины</h1>"
        f"<p class=\"muted\">Платформа {_e(platform_domain())}</p></div>"
        "<form method=\"post\" action=\"/admin/logout\">"
        f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
        "<button type=\"submit\">Выйти</button></form></div>"
    )
    if notice:
        parts.append(f"<div class=\"card ok\">{_e(notice)}</div>")
    if error:
        parts.append(f"<div class=\"card error\">{_e(error)}</div>")
    parts.append("<div class=\"card\"><details><summary>＋ Создать магазин</summary>")
    parts.append(
        "<form method=\"post\" action=\"/admin/tenants\">"
        f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
        "<div class=\"grid\">"
        "<div><label for=\"slug\">Slug (латиница, цифры, дефис)</label>"
        "<input id=\"slug\" name=\"slug\" type=\"text\" required pattern=\"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\"></div>"
        "<div><label for=\"name\">Название</label><input id=\"name\" name=\"name\" type=\"text\" required></div>"
        "<div><label for=\"tg_token\">Telegram-токен (необязательно)</label>"
        "<input id=\"tg_token\" name=\"telegram_token\" type=\"password\" autocomplete=\"off\"></div>"
        "<div><label for=\"tg_owner\">Telegram owner ID</label>"
        "<input id=\"tg_owner\" name=\"telegram_owner_id\" type=\"text\" inputmode=\"numeric\"></div>"
        "<div><label for=\"max_token\">MAX-токен (необязательно)</label>"
        "<input id=\"max_token\" name=\"max_token\" type=\"password\" autocomplete=\"off\"></div>"
        "<div><label for=\"max_owner\">MAX owner ID</label>"
        "<input id=\"max_owner\" name=\"max_owner_id\" type=\"text\" inputmode=\"numeric\"></div>"
        "</div>"
        "<label style=\"font-weight:400\"><input style=\"width:auto\" type=\"checkbox\" name=\"agent_api\" value=\"1\"> включить агентский API</label>"
        "<p class=\"small\">Магазин получит поддомен <code>&lt;slug&gt;." + _e(platform_domain()) + "</code>. Токены проверятся и будут зашифрованы; после создания запустится provisioning.</p>"
        "<p><button class=\"primary\" type=\"submit\">Создать магазин</button></p></form></details></div>"
    )
    parts.append("<h2>Реестр магазинов</h2>")
    if not rows:
        parts.append("<div class=\"card muted\">Магазинов пока нет.</div>")
    else:
        parts.append("<table><thead><tr><th>Slug</th><th>Название / домен</th><th>Статус</th><th>Боты</th><th>Provisioning</th><th>Действия</th></tr></thead><tbody>")
        for row in rows:
            t: Tenant = row["tenant"]
            bots = row["bots"]
            job = row["job"]
            platforms = ", ".join(b.platform + ("" if b.enabled else " (off)") for b in bots) or "—"
            job_html = "—"
            if job is not None:
                job_html = f"<span class=\"pill\">{_e(job.status)}</span>"
                if job.step:
                    job_html += f"<div class=\"small\">шаг: {_e(job.step)}</div>"
                if job.last_error:
                    job_html += f"<div class=\"small error\">{_e(str(job.last_error)[:300])}</div>"
            actions = []
            if t.status == "active":
                actions.append(("suspend", "Приостановить", "danger"))
            elif t.status == "suspended":
                actions.append(("resume", "Возобновить", "primary"))
            if t.status in ("provisioning", "suspended"):
                actions.append(("retry", "Повторить provisioning", ""))
            action_html = ""
            for action, label, cls in actions:
                action_html += (
                    f"<form class=\"inline\" method=\"post\" action=\"/admin/tenants/{_e(t.slug)}/action\">"
                    f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
                    f"<input type=\"hidden\" name=\"action\" value=\"{action}\">"
                    f"<button class=\"{cls}\" type=\"submit\">{label}</button></form>"
                )
            parts.append(
                "<tr>"
                f"<td><b>{_e(t.slug)}</b><div class=\"small\">ID {_e(t.id)}</div></td>"
                f"<td>{_e(t.name)}<div class=\"small\">{_e(row['host'])}</div></td>"
                f"<td><span class=\"pill\">{_e(t.status)}</span></td>"
                f"<td>{_e(platforms)}</td>"
                f"<td>{job_html}</td><td>{action_html or '—'}</td></tr>"
            )
        parts.append("</tbody></table>")
    parts.append("<p class=\"small\">Сессия панели действует 12 часов. Все действия пишутся в аудит.</p>")
    return "".join(parts)


async def dashboard(request: web.Request) -> web.Response:
    _admin_only(request)
    current = await _session_for(request)
    if current is None:
        return _redirect("/admin/login")
    user, session = current
    rows = await _dashboard_data()
    notice = str(request.query.get("notice") or "")
    error = str(request.query.get("error") or "")
    return _html("Магазины", _dashboard_html(rows, session.csrf_token, notice, error), csrf=session.csrf_token)


async def _require_admin(request: web.Request, *, require_csrf: bool = False) -> tuple[AdminUser, AdminSession, dict]:
    _admin_only(request)
    current = await _session_for(request)
    if current is None:
        raise web.HTTPFound("/admin/login")
    user, session = current
    form = await request.post() if require_csrf else {}
    if require_csrf:
        if not hmac_compare(str(form.get(CSRF_FIELD) or ""), session.csrf_token):
            raise web.HTTPForbidden(text="CSRF")
    return user, session, form


def hmac_compare(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


async def create_tenant_handler(request: web.Request) -> web.Response:
    user, session, form = await _require_admin(request, require_csrf=True)
    slug_raw = str(form.get("slug") or "")
    name = str(form.get("name") or "").strip()
    error = ""
    bots: list[BotSpec] = []
    try:
        slug = validate_slug(slug_raw)
        if not name:
            raise ValueError("Укажите название магазина")
        tg_token = str(form.get("telegram_token") or "").strip()
        tg_owner = str(form.get("telegram_owner_id") or "").strip()
        max_token = str(form.get("max_token") or "").strip()
        max_owner = str(form.get("max_owner_id") or "").strip()
        if tg_token:
            if not tg_owner.isdigit():
                raise ValueError("Укажите числовой Telegram owner ID")
            bots.append(BotSpec(platform="telegram", token=tg_token, owner_id=tg_owner))
        if max_token:
            if not max_owner.isdigit():
                raise ValueError("Укажите числовой MAX owner ID")
            bots.append(BotSpec(platform="max", token=max_token, owner_id=max_owner))
        if not bots:
            raise ValueError("Укажите хотя бы один токен бота (Telegram или MAX)")
    except ValueError as exc:
        return _redirect("/admin/?error=" + quote(str(exc)))

    database = control_database()
    try:
        async with database.session() as session:
            by_slug = await get_tenant_by_slug(session, slug)
            by_host = await get_tenant_by_host(session, f"{slug}.{platform_domain()}")
            if by_slug is not None or by_host is not None:
                raise ValueError(f"Магазин или поддомен «{slug}» уже занят")
            tenant = await create_tenant(
                session, slug=slug, name=name, bots=bots,
                status="provisioning",
                features={"agent_api": bool(form.get("agent_api"))},
                master_key=SecretBox(platform_master_key()),
            )
            session.add(ProvisioningJob(
                tenant_id=tenant.id, kind="create_tenant", status="pending",
                dedupe_key=f"provision:{tenant.id}:create",
            ))
            session.add(AuditLog(
                actor=user.login, action="tenant.create", tenant_id=tenant.id,
                target=slug, ip=request.remote,
                details={"platforms": [b.platform for b in bots], "name": name},
            ))
            notice = "Магазин создан, поставлена задача provisioning"
    except ValueError as exc:
        return _redirect("/admin/?error=" + quote(str(exc)))
    except Exception as exc:  # noqa: BLE001 — не раскрываем секреты/стек в UI
        return _redirect("/admin/?error=" + quote(f"Не удалось создать магазин: {type(exc).__name__}"))
    finally:
        await database.dispose()
    return _redirect("/admin/?notice=" + quote(notice))


async def tenant_action(request: web.Request) -> web.Response:
    user, session, form = await _require_admin(request, require_csrf=True)
    slug = str(request.match_info.get("slug") or "")
    action = str(form.get("action") or "")
    if action not in ("suspend", "resume", "retry"):
        raise web.HTTPBadRequest(text="bad action")
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await get_tenant_by_slug(session, slug)
            if tenant is None:
                raise web.HTTPNotFound(text="tenant not found")
            if action == "suspend":
                tenant.status = "suspended"
                tenant.suspended_at = utcnow()
                notice = "Магазин приостановлен"
            elif action == "resume":
                tenant.status = "active"
                tenant.suspended_at = None
                notice = "Магазин возобновлён"
            else:
                job = await session.scalar(
                    select(ProvisioningJob)
                    .where(ProvisioningJob.tenant_id == tenant.id)
                    .order_by(ProvisioningJob.id.desc())
                )
                if job is None:
                    session.add(ProvisioningJob(
                        tenant_id=tenant.id, kind="create_tenant", status="pending",
                        dedupe_key=f"provision:{tenant.id}:retry:{secrets.token_hex(6)}",
                    ))
                else:
                    job.status = "pending"
                    job.last_error = None
                    job.step = None
                    job.attempts = 0
                    job.available_at = utcnow()
                notice = "Provisioning поставлен в очередь повторно"
            session.add(AuditLog(
                actor=user.login, action=f"tenant.{action}", tenant_id=tenant.id,
                target=tenant.slug, ip=request.remote, details={},
            ))
    finally:
        await database.dispose()
    return _redirect("/admin/?notice=" + quote(notice))


def setup_panel_routes(app: web.Application) -> None:
    app.router.add_get("/admin", dashboard)
    app.router.add_get("/admin/", dashboard)
    app.router.add_get("/admin/login", login_get)
    app.router.add_post("/admin/login", login_post)
    app.router.add_post("/admin/logout", logout)
    app.router.add_post("/admin/tenants", create_tenant_handler)
    app.router.add_post("/admin/tenants/{slug}/action", tenant_action)
