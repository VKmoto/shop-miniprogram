"""Браузерная панель хостера (этап 4).

Минимальный серверный HTML без SPA-сборки: вход по паролю + TOTP, список
магазинов, создание магазина (ставит provisioning job), приостановка/возврат и
повтор provisioning. Доступ только на admin-хосте.
"""
from __future__ import annotations

import html
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional
from urllib.parse import quote

from aiohttp import web
from sqlalchemy import delete, select, text

from shop.control.auth import (
    new_csrf_token,
    new_session_token,
    token_hash,
    verify_password,
    verify_totp,
)
from shop.control.billing import assign_plan, mark_invoice_paid
from shop.control.crypto import SecretBox
from shop.control.db import control_database
from shop.control.models import (
    AdminSession,
    AdminUser,
    AuditLog,
    BackupRun,
    ControlOutbox,
    Invoice,
    Plan,
    ProvisioningJob,
    Subscription,
    Tenant,
    TenantBot,
)
from shop.control.registry import (
    BotSpec,
    create_plan,
    create_tenant,
    generate_webhook_secret,
    get_tenant_bots,
    get_tenant_by_host,
    get_tenant_by_slug,
    get_tenant_primary_host,
    list_tenants,
    validate_platform,
    validate_slug,
)
from shop.control.provisioning import build_tenant_db_url
from shop.control.settings import admin_host, hooks_host, platform_domain, platform_master_key
from shop.kit.webhook_secret import normalize_max_secret
from shop.db.session import Database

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
        "<title>" + _e(title) + " — панель хостера</title>"
        "<link rel=\"preconnect\" href=\"https://fonts.googleapis.com\">"
        "<link rel=\"preconnect\" href=\"https://fonts.gstatic.com\" crossorigin>"
        "<link href=\"https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap\" rel=\"stylesheet\">"
        "<style>"
        ":root{--bg:#f5f3ff;--card:#fff;--text:#1e1b4b;--muted:#6b7280;--border:#e0e7ff;"
        "--primary:#6366f1;--primary-hover:#4f46e5;--accent:#059669;--danger:#dc2626;"
        "--focus:#6366f1;--surface2:#eef2ff;--row-hover:#f8fafc}"
        "*{box-sizing:border-box}"
        "body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 'Plus Jakarta Sans',system-ui,sans-serif;-webkit-font-smoothing:antialiased}"
        "main{max-width:1120px;margin:0 auto;padding:32px 20px 64px}"
        "h1{font-size:24px;font-weight:700;margin:0 0 4px;letter-spacing:-.02em}"
        "h2{font-size:17px;font-weight:600;margin:28px 0 12px;color:var(--text)}"
        "a{color:var(--primary);text-decoration:none;font-weight:500}a:hover{color:var(--primary-hover);text-decoration:underline}"
        ".muted{color:var(--muted)}.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:20px;margin:16px 0;box-shadow:0 1px 3px rgba(0,0,0,.04)}"
        ".card.ok{border-left:4px solid var(--accent);background:#f0fdf4}.card.error{border-left:4px solid var(--danger);background:#fef2f2}"
        "table{width:100%;border-collapse:separate;border-spacing:0;background:var(--card);border:1px solid var(--border);border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.04)}"
        "th,td{padding:14px 16px;border-bottom:1px solid var(--border);text-align:left;vertical-align:top;font-size:14px}"
        "th{background:var(--surface2);font-weight:600;color:var(--text);font-size:13px;text-transform:uppercase;letter-spacing:.03em}"
        "tr:last-child td{border-bottom:0}tr:hover td{background:var(--row-hover)}"
        ".pill{display:inline-block;padding:3px 10px;border-radius:999px;background:var(--surface2);font-size:12px;font-weight:600;color:var(--primary)}"
        ".error{color:var(--danger)}.ok{color:var(--accent)}.small{font-size:12px;color:var(--muted);margin-top:2px}"
        "input,textarea,button,select{font:inherit}input[type=text],input[type=password],input[type=number],select,textarea{width:100%;padding:10px 12px;border:1px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);transition:border-color .15s,box-shadow .15s}"
        "input:focus,select:focus,textarea:focus{outline:none;border-color:var(--focus);box-shadow:0 0 0 3px rgba(99,102,241,.15)}"
        "label{display:block;margin:12px 0 4px;font-size:13px;font-weight:600;color:var(--text)}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0 20px}"
        "button,button[type=submit]{cursor:pointer;border:1px solid var(--border);border-radius:8px;padding:10px 16px;background:var(--card);color:var(--text);font-weight:500;transition:all .15s;display:inline-flex;align-items:center;gap:6px}"
        "button:hover{background:var(--surface2);border-color:var(--primary)}"
        "button.primary{background:var(--primary);color:#fff;border-color:var(--primary)}"
        "button.primary:hover{background:var(--primary-hover);border-color:var(--primary-hover)}"
        "button.danger{color:var(--danger);border-color:#fecaca}button.danger:hover{background:#fef2f2;border-color:var(--danger)}"
        "form.inline{display:inline-block;margin:2px 6px 2px 0}.topline{display:flex;justify-content:space-between;gap:16px;align-items:center;margin-bottom:8px}"
        "details{margin:12px 0;border:1px solid var(--border);border-radius:8px;overflow:hidden}"
        "details[open]{background:var(--surface2)}"
        "summary{cursor:pointer;font-weight:600;padding:12px 16px;background:var(--surface2);transition:background .15s;list-style:none;display:flex;align-items:center;gap:8px}"
        "summary:hover{background:#e0e7ff}summary::-webkit-details-marker{display:none}summary::before{content:'▸';transition:transform .15s;color:var(--muted)}"
        "details[open] summary::before{transform:rotate(90deg)}"
        "details>form,details>div{padding:16px}"
        "@media(max-width:640px){main{padding:20px 12px 40px}table{font-size:13px}th,td{padding:10px 12px}.topline{flex-direction:column;align-items:flex-start}}"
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
        f"<p class=\"muted\">Платформа {_e(platform_domain())} · "
        "<a href=\"/admin/billing\">Тарифы и счета</a></p></div>"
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
            action_html = (
                f"<a href=\"/admin/tenants/{_e(t.slug)}/billing\">Биллинг</a> "
                f"<a href=\"/admin/tenants/{_e(t.slug)}/health\">Состояние</a> "
            )
            for action, label, cls in actions:
                action_html += (
                    f"<form class=\"inline\" method=\"post\" action=\"/admin/tenants/{_e(t.slug)}/action\">"
                    f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
                    f"<input type=\"hidden\" name=\"action\" value=\"{action}\">"
                    f"<button class=\"{cls}\" type=\"submit\">{label}</button></form>"
                )
            bots_html = _bots_html(t, bots, csrf)
            parts.append(
                "<tr>"
                f"<td><b>{_e(t.slug)}</b><div class=\"small\">ID {_e(t.id)}</div></td>"
                f"<td>{_e(t.name)}<div class=\"small\">{_e(row['host'])}</div></td>"
                f"<td><span class=\"pill\">{_e(t.status)}</span></td>"
                f"<td>{bots_html}</td>"
                f"<td>{job_html}</td><td>{action_html or '—'}</td></tr>"
            )
        parts.append("</tbody></table>")
    parts.append("<p class=\"small\">Сессия панели действует 12 часов. Все действия пишутся в аудит.</p>")
    return "".join(parts)


def _bots_html(tenant: Tenant, bots: list[TenantBot], csrf: str) -> str:
    """Список ботов магазина + формы добавления/изменения/удаления."""
    parts: list[str] = []
    if not bots:
        parts.append("<div class=\"small muted\">нет ботов</div>")
    for bot in bots:
        state = "" if bot.enabled else " (выключен)"
        webhook = str(bot.webhook_status or "")
        webhook_html = (
            f"<div class=\"small\">вебхук: {_e(webhook)}"
            + (f" — {_e(str(bot.webhook_last_error)[:80])}" if bot.webhook_last_error else "")
            + "</div>"
        )
        parts.append(
            f"<div><b>{_e(bot.platform)}</b>{_e(state)}"
            f"<div class=\"small\">owner {_e(bot.owner_id or '—')}"
            + (f" · {_e(bot.bot_username)}" if bot.bot_username else "")
            + "</div>" + webhook_html + "</div>"
        )
        parts.append(
            f"<details><summary>Изменить {_e(bot.platform)}</summary>"
            f"<form method=\"post\" action=\"/admin/tenants/{_e(tenant.slug)}/bots\">"
            f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
            f"<input type=\"hidden\" name=\"action\" value=\"update\">"
            f"<input type=\"hidden\" name=\"platform\" value=\"{_e(bot.platform)}\">"
            "<div><label>Новый токен (пусто — не менять)</label>"
            f"<input name=\"token\" type=\"password\" autocomplete=\"off\"></div>"
            "<div><label>Owner ID</label>"
            f"<input name=\"owner_id\" type=\"text\" inputmode=\"numeric\" value=\"{_e(bot.owner_id or '')}\"></div>"
            f"<label style=\"font-weight:400\"><input style=\"width:auto\" type=\"checkbox\" name=\"enabled\" value=\"on\""
            + (" checked" if bot.enabled else "") + "> бот включён</label>"
            "<p><button type=\"submit\">Сохранить</button></p></form>"
            f"<form method=\"post\" action=\"/admin/tenants/{_e(tenant.slug)}/bots\">"
            f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
            f"<input type=\"hidden\" name=\"action\" value=\"delete\">"
            f"<input type=\"hidden\" name=\"platform\" value=\"{_e(bot.platform)}\">"
            "<p><button class=\"danger\" type=\"submit\">Удалить бота</button></p></form>"
            "</details>"
        )
    missing = [p for p in ("telegram", "max") if p not in {b.platform for b in bots}]
    if missing:
        parts.append(
            f"<details><summary>＋ Добавить бота ({_e(', '.join(missing))})</summary>"
            f"<form method=\"post\" action=\"/admin/tenants/{_e(tenant.slug)}/bots\">"
            f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(csrf)}\">"
            "<input type=\"hidden\" name=\"action\" value=\"add\">"
            "<div><label>Платформа</label><select name=\"platform\">"
            + "".join(f"<option value=\"{_e(p)}\">{_e(p)}</option>" for p in missing)
            + "</select></div>"
            "<div><label>Токен</label>"
            "<input name=\"token\" type=\"password\" autocomplete=\"off\" required></div>"
            "<div><label>Owner ID (владелица)</label>"
            "<input name=\"owner_id\" type=\"text\" inputmode=\"numeric\"></div>"
            "<p><button class=\"primary\" type=\"submit\">Добавить</button></p></form></details>"
        )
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


async def _require_admin(request: web.Request, *, require_csrf: bool = False) -> tuple[AdminUser, AdminSession, Mapping[str, Any]]:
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


# ------------------------------------------------------------------ боты магазина
async def _sync_bot_webhooks(slug: str, box: SecretBox, platform: str, token: str) -> tuple[str, Optional[str]]:
    """Перерегистрировать вебхук бота после смены токена.

    Вызывать ПОСЛЕ коммита транзакции панели: иначе вторая сессия (NullPool —
    отдельное соединение) не видит незакоммиченную строку бота, а открытая
    транзакция держит блокировку строки на время медленного сетевого вызова.
    Возвращает (статус, текст ошибки). Ошибка НЕ откатывает сохранение: токен
    уже записан, а вебхук переустановит watchdog (раз в час) — состояние видно
    в панели и в колонке «Боты».
    """
    from shop.messengers.max import MaxAdapter
    from shop.messengers.telegram import TelegramAdapter

    database = control_database()
    try:
        async with database.session() as session:
            t = await get_tenant_by_slug(session, slug)
            if t is None:
                return "error", "магазин не найден"
            primary_host = await get_tenant_primary_host(session, t.id)
            bot = await session.scalar(
                select(TenantBot).where(
                    TenantBot.tenant_id == t.id, TenantBot.platform == platform
                )
            )
            if bot is None:
                return "error", "бот не найден в реестре"
            secret = box.decrypt(bot.webhook_secret_enc or "")
    finally:
        await database.dispose()

    url = f"https://{hooks_host()}/t/{slug}/{platform}"
    adapter = (
        MaxAdapter(token=token) if platform == "max"
        else TelegramAdapter(token=token, webhook_url=f"https://{primary_host}")
    )
    # MAX принимает в secret только A-Za-z0-9- (5..256): нормализуем, иначе
    # подписка отклоняется с "Field 'secret' does not match required pattern".
    reg_secret = normalize_max_secret(secret) if platform == "max" else secret
    try:
        await adapter.register_webhook(url, reg_secret)
    except Exception as exc:  # noqa: BLE001 — причину покажем хостеру
        return "error", f"{type(exc).__name__}: {str(exc)[:200]}"
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001
                pass

    database = control_database()
    try:
        async with database.session() as session:
            bot = await session.scalar(
                select(TenantBot).join(Tenant, Tenant.id == TenantBot.tenant_id).where(
                    Tenant.slug == slug, TenantBot.platform == platform
                )
            )
            if bot is not None:
                bot.webhook_status = "registered"
                bot.webhook_url = url
                bot.webhook_last_error = None
    finally:
        await database.dispose()
    return "registered", None


async def tenant_bots_handler(request: web.Request) -> web.Response:
    """Добавить/изменить/удалить бота магазина (токен и owner ID).

    Формы: action=add|update|delete, platform=telegram|max, token, owner_id.
    Пустой token при update — токен не меняется, меняются только owner ID и
    включённость. Удаление снимает вебхук, чтобы мессенджер не слал_updates в
    никуда.
    """
    user, session, form = await _require_admin(request, require_csrf=True)
    slug = str(request.match_info.get("slug") or "")
    action = str(form.get("action") or "")
    platform = str(form.get("platform") or "")
    token = str(form.get("token") or "").strip()
    owner_id = str(form.get("owner_id") or "").strip()
    if action not in ("add", "update", "delete"):
        return _redirect("/admin/?error=" + quote("Неизвестное действие с ботом"))
    try:
        platform = validate_platform(platform)
    except ValueError as exc:
        return _redirect("/admin/?error=" + quote(str(exc)))
    if owner_id and not owner_id.isdigit():
        return _redirect("/admin/?error=" + quote("Owner ID должен быть числом"))

    database = control_database()
    box = SecretBox(platform_master_key())
    # Сетевые вызовы к мессенджерам — ПОСЛЕ коммита: внутренняя сессия не видит
    # незакоммиченную строку бота, а открытая транзакция на время медленного
    # вызова (тоннель до Telegram может висеть десятки секунд) держит лок строки.
    sync_token: Optional[str] = None
    detach_token: Optional[str] = None
    try:
        async with database.session() as db_session:
            tenant = await get_tenant_by_slug(db_session, slug)
            if tenant is None:
                raise web.HTTPNotFound(text="tenant not found")
            existing = await db_session.scalar(
                select(TenantBot).where(
                    TenantBot.tenant_id == tenant.id,
                    TenantBot.platform == platform,
                )
            )
            if action == "delete":
                if existing is None:
                    return _redirect(
                        "/admin/?error=" + quote(f"У магазина {slug} нет бота {platform}")
                    )
                # Токен читаем до удаления; сам вебхук снимаем после коммита
                # (best-effort: падение сети не должно мешать удалению).
                detach_token = box.decrypt(existing.token_enc)
                await db_session.delete(existing)
                await db_session.flush()
                notice = f"Бот {platform} удалён"
            elif action == "add":
                if existing is not None:
                    return _redirect(
                        "/admin/?error=" + quote(f"Бот {platform} уже есть — используйте «Изменить»")
                    )
                if not token:
                    return _redirect("/admin/?error=" + quote("Укажите токен бота"))
                db_session.add(TenantBot(
                    tenant_id=tenant.id,
                    platform=platform,
                    token_enc=box.encrypt(token),
                    webhook_secret_enc=box.encrypt(generate_webhook_secret()),
                    owner_id=owner_id or None,
                    enabled=True,
                ))
                await db_session.flush()
                sync_token = token
                notice = f"Бот {platform} добавлен"
            else:  # update
                if existing is None:
                    return _redirect(
                        "/admin/?error=" + quote(f"У магазина {slug} нет бота {platform}")
                    )
                if owner_id:
                    existing.owner_id = owner_id
                if token:
                    existing.token_enc = box.encrypt(token)
                    existing.enabled = True
                    sync_token = token
                elif "enabled" in form:
                    existing.enabled = form.get("enabled") == "on"
                await db_session.flush()
                notice = (
                    f"Бот {platform} обновлён" if token
                    else f"Бот {platform}: владелец и доступность обновлены"
                )
            db_session.add(AuditLog(
                actor=user.login, action=f"tenant.bots.{action}", tenant_id=tenant.id,
                target=tenant.slug, ip=request.remote,
                details={"platform": platform, "owner_id": owner_id or None,
                         "token_changed": bool(token)},
            ))

        # Транзакция закоммичена — строка видна другим сессиям.
        webhook_error: Optional[str] = None
        if detach_token:
            await _detach_webhook(platform, detach_token)
            notice += ", вебхук снят"
        if sync_token:
            _, webhook_error = await _sync_bot_webhooks(slug, box, platform, sync_token)
            if webhook_error:
                notice += f", но вебхук не зарегистрирован: {webhook_error}"
    except ValueError as exc:
        return _redirect("/admin/?error=" + quote(str(exc)))
    finally:
        await database.dispose()

    _reset_tenant_cache(request, slug)
    return _redirect("/admin/?notice=" + quote(notice))


async def _detach_webhook(platform: str, token: str) -> None:
    """Снять вебхук бота (без падения, если мессенджер недоступен)."""
    from shop.messengers.max import MaxAdapter
    from shop.messengers.telegram import TelegramAdapter

    try:
        adapter = (
            MaxAdapter(token=token) if platform == "max"
            else TelegramAdapter(token=token)
        )
    except Exception:  # noqa: BLE001 — битый токен: удаляем запись без вебхука
        return
    try:
        await adapter.delete_webhook()
    except Exception:  # noqa: BLE001 — снятие вебхука best-effort
        pass
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001
                pass


def _reset_tenant_cache(request: web.Request, slug: str) -> None:
    """Сбросить кэш рантайма магазина, чтобы изменения вступили в силу сразу.

    Кэш tenant-контекста живёт 60 с, а диспетчер и медиа-клиенты — без срока.
    Без сброса новый токен подхватился бы только после истечения кэша, а старый
    диспетчер продолжал бы работать со старыми ботами.
    """
    from shop.tenant_runtime import TENANT_RUNTIME_KEY

    runtime = request.app.get(TENANT_RUNTIME_KEY)
    reset = getattr(runtime, "invalidate", None)
    if callable(reset):
        reset(slug)


def _fmt_dt(value: Any) -> str:
    return value.strftime("%d.%m.%Y %H:%M") if value else "—"


async def billing_page(request: web.Request) -> web.Response:
    _admin_only(request)
    current = await _session_for(request)
    if current is None:
        return _redirect("/admin/login")
    _user, session = current
    database = control_database()
    try:
        async with database.session() as db_session:
            plans = list((await db_session.scalars(select(Plan).order_by(Plan.id))).all())
            parts = [
                "<p><a href=\"/admin/\">← Магазины</a></p><h1>Тарифы и счета</h1>",
            ]
            notice = str(request.query.get("notice") or "")
            error = str(request.query.get("error") or "")
            if notice:
                parts.append(f"<div class=\"card ok\">{_e(notice)}</div>")
            if error:
                parts.append(f"<div class=\"card error\">{_e(error)}</div>")
            parts.append("<table><thead><tr><th>Код</th><th>Название</th><th>Цена/мес</th><th>Функции</th></tr></thead><tbody>")
            for plan in plans:
                features = ", ".join(k for k, v in (plan.features or {}).items() if v) or "—"
                parts.append(
                    f"<tr><td>{_e(plan.code)}</td><td>{_e(plan.name)}</td>"
                    f"<td>{_e(plan.price_month)} {_e(plan.currency)}</td>"
                    f"<td>{_e(features)}</td></tr>"
                )
            if not plans:
                parts.append("<tr><td colspan=\"4\" class=\"muted\">Тарифов пока нет.</td></tr>")
            parts.append("</tbody></table>")
            parts.append(
                "<div class=\"card\"><h2>Создать тариф</h2>"
                "<form method=\"post\" action=\"/admin/plans\">"
                f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(session.csrf_token)}\">"
                "<div class=\"grid\">"
                "<div><label>Код (латиница)</label><input name=\"code\" type=\"text\" required></div>"
                "<div><label>Название</label><input name=\"name\" type=\"text\" required></div>"
                "<div><label>Цена за месяц, ₽</label><input name=\"price_month\" type=\"text\" inputmode=\"decimal\" required></div>"
                "</div>"
                "<label style=\"font-weight:400\"><input style=\"width:auto\" type=\"checkbox\" name=\"agent_api\" value=\"1\"> включить агентский API</label>"
                "<p><button class=\"primary\" type=\"submit\">Создать тариф</button></p></form></div>"
            )
            html_body = "".join(parts)
    finally:
        await database.dispose()
    return _html("Тарифы", html_body, csrf=session.csrf_token)


async def create_plan_handler(request: web.Request) -> web.Response:
    user, session, form = await _require_admin(request, require_csrf=True)
    from decimal import Decimal, InvalidOperation

    try:
        code = str(form.get("code") or "").strip().lower()
        name = str(form.get("name") or "").strip()
        if not code or not name:
            raise ValueError("Укажите код и название тарифа")
        try:
            price = Decimal(str(form.get("price_month") or "0").replace(",", "."))
        except InvalidOperation:
            raise ValueError("Цена должна быть числом")
        database = control_database()
        try:
            async with database.session() as db_session:
                await create_plan(
                    db_session, code=code, name=name, price_month=price,
                    features={"agent_api": bool(form.get("agent_api"))},
                )
                db_session.add(AuditLog(
                    actor=user.login, action="plan.create", target=code,
                    ip=request.remote, details={"price": str(price)},
                ))
        finally:
            await database.dispose()
    except Exception as exc:  # noqa: BLE001
        return _redirect("/admin/billing?error=" + quote(str(exc)[:200]))
    return _redirect("/admin/billing?notice=" + quote(f"Тариф {code} создан"))


async def tenant_billing_page(request: web.Request) -> web.Response:
    _admin_only(request)
    current = await _session_for(request)
    if current is None:
        return _redirect("/admin/login")
    _user, session = current
    slug = str(request.match_info.get("slug") or "")
    database = control_database()
    try:
        async with database.session() as db_session:
            tenant = await get_tenant_by_slug(db_session, slug)
            if tenant is None:
                raise web.HTTPNotFound(text="tenant not found")
            plans = list((await db_session.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.id))).all())
            subscription = await db_session.scalar(
                select(Subscription).where(Subscription.tenant_id == tenant.id).order_by(Subscription.id.desc())
            )
            plan = await db_session.get(Plan, subscription.plan_id) if subscription and subscription.plan_id else None
            invoices = list((await db_session.scalars(
                select(Invoice).where(Invoice.tenant_id == tenant.id).order_by(Invoice.id.desc())
            )).all())
            notice = str(request.query.get("notice") or "")
            error = str(request.query.get("error") or "")
            parts = [f"<p><a href=\"/admin/\">← Магазины</a></p><h1>Биллинг: {_e(tenant.name)}</h1>"
                     f"<p class=\"muted\">{_e(tenant.slug)} · {_e(tenant.status)}</p>"]
            if notice:
                parts.append(f"<div class=\"card ok\">{_e(notice)}</div>")
            if error:
                parts.append(f"<div class=\"card error\">{_e(error)}</div>")
            if subscription is not None:
                parts.append(
                    "<div class=\"card\"><b>Текущая подписка:</b> "
                    f"{_e(plan.name if plan else '—')} · <span class=\"pill\">{_e(subscription.status)}</span>"
                    f" · режим: <b>{_e(tenant.billing_mode or 'free')}</b>"
                    f"<div class=\"small\">Период: {_e(_fmt_dt(subscription.period_start))} — {_e(_fmt_dt(subscription.period_end))}</div></div>"
                )
            else:
                parts.append("<div class=\"card muted\">Подписка ещё не назначена.</div>")
            if plans:
                current_plan_id = subscription.plan_id if subscription is not None else None
                options = "".join(
                    f"<option value=\"{p.id}\"{' selected' if p.id == current_plan_id else ''}>"
                    f"{_e(p.name)} — {_e(p.price_month)} {_e(p.currency)}/мес</option>"
                    for p in plans
                )
                selected = "<option value=\"\">— выбрать тариф —</option>" if subscription is None else ""
                current_mode = tenant.billing_mode or "free"
                radios = "".join(
                    "<label style=\"font-weight:400;display:inline-block;margin-right:14px\">"
                    f"<input style=\"width:auto\" type=\"radio\" name=\"mode\" value=\"{value}\""
                    f"{' checked' if current_mode == value else ''}> {label}</label>"
                    for value, label in (
                        ("free", "Бесплатно"),
                        ("monthly", "Оплата за месяц"),
                        ("yearly", "Оплата за год"),
                    )
                )
                parts.append(
                    "<div class=\"card\"><h2>Режим оплаты и тариф</h2>"
                    "<form method=\"post\" action=\"/admin/tenants/" + _e(slug) + "/billing/assign\">"
                    f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(session.csrf_token)}\">"
                    f"<div style=\"margin:8px 0 12px\">{radios}</div>"
                    f"<select name=\"plan_id\">{selected}{options}</select>"
                    "<p class=\"small\">Бесплатно — счета не выставляются. За месяц — сумма тарифа; за год — 12 × месячная цена со скидкой 10%.</p>"
                    "<p><button class=\"primary\" type=\"submit\">Применить</button></p></form></div>"
                )
            parts.append("<h2>Счета</h2><table><thead><tr><th>Номер</th><th>Сумма</th><th>Статус</th><th>Срок</th><th>Оплачен</th><th></th></tr></thead><tbody>")
            for invoice in invoices:
                action = ""
                if invoice.status != "paid":
                    action = (
                        f"<form method=\"post\" action=\"/admin/invoices/{invoice.id}/paid\" class=\"inline\">"
                        f"<input type=\"hidden\" name=\"{CSRF_FIELD}\" value=\"{_e(session.csrf_token)}\">"
                        "<button class=\"primary\" type=\"submit\">Отметить оплачено</button></form>"
                    )
                parts.append(
                    f"<tr><td>{_e(invoice.number or invoice.id)}</td>"
                    f"<td>{_e(invoice.amount)} {_e(invoice.currency)}</td>"
                    f"<td><span class=\"pill\">{_e(invoice.status)}</span></td>"
                    f"<td>{_e(_fmt_dt(invoice.due_at))}</td><td>{_e(_fmt_dt(invoice.paid_at))}</td>"
                    f"<td>{action}</td></tr>"
                )
            if not invoices:
                parts.append("<tr><td colspan=\"6\" class=\"muted\">Счетов пока нет.</td></tr>")
            parts.append("</tbody></table>")
            html_body = "".join(parts)
    finally:
        await database.dispose()
    return _html("Биллинг", html_body, csrf=session.csrf_token)


async def assign_plan_handler(request: web.Request) -> web.Response:
    user, session, form = await _require_admin(request, require_csrf=True)
    slug = str(request.match_info.get("slug") or "")
    plan_id_raw = str(form.get("plan_id") or "").strip()
    mode = str(form.get("mode") or "monthly").strip().lower()
    database = control_database()
    try:
        async with database.session() as db_session:
            tenant = await get_tenant_by_slug(db_session, slug)
            if tenant is None:
                raise web.HTTPNotFound(text="tenant not found")
            plan = await db_session.get(Plan, int(plan_id_raw)) if plan_id_raw.isdigit() else None
            if plan is None:
                return _redirect(f"/admin/tenants/{slug}/billing?error=" + quote("Тариф не найден"))
            await assign_plan(db_session, tenant, plan, mode=mode)
            db_session.add(AuditLog(
                actor=user.login, action="billing.assign_plan", tenant_id=tenant.id,
                target=slug, ip=request.remote, details={"plan": plan.code, "mode": mode},
            ))
    finally:
        await database.dispose()
    return _redirect(f"/admin/tenants/{slug}/billing?notice=" + quote("Режим оплаты и тариф применены"))


async def mark_invoice_paid_handler(request: web.Request) -> web.Response:
    user, session, form = await _require_admin(request, require_csrf=True)
    invoice_id = str(request.match_info.get("id") or "")
    database = control_database()
    slug = ""
    try:
        async with database.session() as db_session:
            invoice = await db_session.get(Invoice, int(invoice_id)) if invoice_id.isdigit() else None
            if invoice is None:
                raise web.HTTPNotFound(text="invoice not found")
            tenant = await db_session.get(Tenant, invoice.tenant_id)
            slug = tenant.slug if tenant else ""
            if await mark_invoice_paid(db_session, invoice, actor=user.login) is not None:
                if tenant is not None:
                    db_session.add(AuditLog(
                        actor=user.login, action="billing.invoice_paid", tenant_id=tenant.id,
                        target=invoice.number or str(invoice.id), ip=request.remote, details={},
                    ))
    finally:
        await database.dispose()
    return _redirect(f"/admin/tenants/{slug}/billing?notice=" + quote("Оплата отмечена"))


async def tenant_health_page(request: web.Request) -> web.Response:
    _admin_only(request)
    current = await _session_for(request)
    if current is None:
        return _redirect("/admin/login")
    _user, admin_session = current
    slug = str(request.match_info.get("slug") or "")
    database = control_database()
    try:
        async with database.session() as db_session:
            tenant = await get_tenant_by_slug(db_session, slug)
            if tenant is None:
                raise web.HTTPNotFound(text="tenant not found")
            bots = await get_tenant_bots(db_session, tenant.id)
            subscription = await db_session.scalar(
                select(Subscription).where(Subscription.tenant_id == tenant.id).order_by(Subscription.id.desc())
            )
            plan = await db_session.get(Plan, subscription.plan_id) if subscription and subscription.plan_id else None
            backups = list((await db_session.scalars(
                select(BackupRun).where(BackupRun.tenant_id == tenant.id).order_by(BackupRun.id.desc()).limit(8)
            )).all())
            control_events = list((await db_session.scalars(
                select(ControlOutbox).where(ControlOutbox.tenant_id == tenant.id)
                .order_by(ControlOutbox.id.desc()).limit(8)
            )).all())
            tenant_db_error = ""
            migration = "—"
            outbox_counts: list[tuple[str, int]] = []
            webhook_inbox_count: Any = "—"
            if tenant.db_name and tenant.db_user and tenant.db_password_enc:
                try:
                    password = SecretBox(platform_master_key()).decrypt(tenant.db_password_enc)
                    url = build_tenant_db_url(
                        tenant.db_host or "postgres", int(tenant.db_port or 5432),
                        tenant.db_name, tenant.db_user, password,
                    )
                    tenant_database = Database(url)
                    try:
                        async with tenant_database._engine.connect() as conn:
                            migration = str((await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none() or "—")
                            outbox_counts = [
                                (str(row[0]), int(row[1]))
                                for row in (await conn.execute(text(
                                    "SELECT status, count(*) FROM outbox_events GROUP BY status ORDER BY status"
                                ))).all()
                            ]
                            webhook_inbox_count = (await conn.execute(text("SELECT count(*) FROM webhook_inbox"))).scalar_one()
                    finally:
                        await tenant_database.dispose()
                except Exception as exc:  # noqa: BLE001
                    tenant_db_error = type(exc).__name__
            parts = [
                f"<p><a href=\"/admin/\">← Магазины</a> · "
                f"<a href=\"/admin/tenants/{_e(slug)}/billing\">Биллинг</a></p>",
                f"<h1>Состояние: {_e(tenant.name)}</h1>",
                f"<p class=\"muted\">{_e(tenant.slug)} · <span class=\"pill\">{_e(tenant.status)}</span></p>",
            ]
            if subscription is not None:
                parts.append(
                    "<div class=\"card\"><b>Подписка:</b> "
                    f"{_e(plan.name if plan else '—')} · {_e(subscription.status)} · "
                    f"режим {_e(tenant.billing_mode or 'free')} · до {_e(_fmt_dt(subscription.period_end))}</div>"
                )
            parts.append("<h2>Боты и вебхуки</h2><table><thead><tr><th>Платформа</th><th>Бот</th><th>Bot ID</th><th>Вебхук</th></tr></thead><tbody>")
            for bot in bots:
                parts.append(
                    f"<tr><td>{_e(bot.platform)}</td><td>{_e(bot.bot_username or '—')}</td>"
                    f"<td>{_e(bot.bot_id or '—')}</td><td><span class=\"pill\">{_e(bot.webhook_status or '—')}</span></td></tr>"
                )
            if not bots:
                parts.append("<tr><td colspan=\"4\" class=\"muted\">Ботов нет.</td></tr>")
            parts.append("</tbody></table>")
            parts.append(
                "<h2>База и очередь</h2><div class=\"card\">"
                f"<div>База: <code>{_e(tenant.db_name or '—')}</code> · миграция: <b>{_e(migration)}</b></div>"
                f"<div>Входящие вебхуки: <b>{_e(webhook_inbox_count)}</b></div>"
                f"<div>Outbox tenant DB: {_e(', '.join(f'{k}: {v}' for k, v in outbox_counts) or '—')}</div>"
                + (f"<div class=\"error\">Не удалось прочитать tenant DB: {_e(tenant_db_error)}</div>" if tenant_db_error else "")
                + "</div>"
            )
            parts.append("<h2>Control outbox</h2><table><thead><tr><th>ID</th><th>Событие</th><th>Статус</th><th>Попытки</th><th>Ошибка</th></tr></thead><tbody>")
            for event in control_events:
                parts.append(
                    f"<tr><td>{_e(event.id)}</td><td>{_e(event.event_type)}</td>"
                    f"<td><span class=\"pill\">{_e(event.status)}</span></td><td>{_e(event.attempts)}</td>"
                    f"<td>{_e(str(event.last_error or '')[:200])}</td></tr>"
                )
            if not control_events:
                parts.append("<tr><td colspan=\"5\" class=\"muted\">Событий нет.</td></tr>")
            parts.append("</tbody></table>")
            parts.append("<h2>Бэкапы</h2><table><thead><tr><th>ID</th><th>Статус</th><th>Размер</th><th>Начало</th><th>Путь / ошибка</th></tr></thead><tbody>")
            for run in backups:
                detail = run.path if run.status == "success" else (run.error or "")
                parts.append(
                    f"<tr><td>{_e(run.id)}</td><td><span class=\"pill\">{_e(run.status)}</span></td>"
                    f"<td>{_e(run.size_bytes or '—')}</td><td>{_e(_fmt_dt(run.started_at))}</td>"
                    f"<td>{_e(str(detail)[:200])}</td></tr>"
                )
            if not backups:
                parts.append("<tr><td colspan=\"5\" class=\"muted\">Бэкапов пока нет.</td></tr>")
            parts.append("</tbody></table>")
            html_body = "".join(parts)
    finally:
        await database.dispose()
    return _html("Состояние", html_body, csrf=admin_session.csrf_token)


def setup_panel_routes(app: web.Application) -> None:
    app.router.add_get("/admin", dashboard)
    app.router.add_get("/admin/", dashboard)
    app.router.add_get("/admin/login", login_get)
    app.router.add_post("/admin/login", login_post)
    app.router.add_post("/admin/logout", logout)
    app.router.add_post("/admin/tenants", create_tenant_handler)
    app.router.add_post("/admin/tenants/{slug}/action", tenant_action)
    app.router.add_post("/admin/tenants/{slug}/bots", tenant_bots_handler)
    app.router.add_get("/admin/billing", billing_page)
    app.router.add_post("/admin/plans", create_plan_handler)
    app.router.add_get("/admin/tenants/{slug}/billing", tenant_billing_page)
    app.router.add_post("/admin/tenants/{slug}/billing/assign", assign_plan_handler)
    app.router.add_post("/admin/invoices/{id}/paid", mark_invoice_paid_handler)
    app.router.add_get("/admin/tenants/{slug}/health", tenant_health_page)
