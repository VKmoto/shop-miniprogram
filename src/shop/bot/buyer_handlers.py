"""Вход покупателя в боте: приветствие-витрина и «Мои заказы».

Корзина и оформление — в мини-аппе (не здесь). От бота покупатель получает:
- короткое приветствие;
- кнопку «Магазин» (web_app/open_app deep link в мини-апп);
- кнопку «📦 Мои заказы» (callback a=="mine") — список его заказов со статусами.

Кнопку «Написать продавцу» в бот НЕ ставим (решение владелицы): вся связь — через
чат заказа в мини-аппе. К тому же username владелицы у нас нет в env (get_me()
вернул бы username бота, не продавца), так что ссылка в боте была бы нерабочей.

build_shop_button различает платформы:
- Telegram: ButtonSpec(kind="web_app", ...) — адаптер сам соберёт url из WEBHOOK_URL;
- MAX: нужен deep link `https://max.ru/<username>?startapp=shop`, username берём
  из api.get_me() и лениво кэшируем по платформе в модуле.
"""
from __future__ import annotations

import logging

from shop.bot.owner_handlers import _full_number  # noqa: F401  (переиспользуем хелпер номера)
from shop.db import account_repo
from shop.db.models import Setting
from shop.kit.i18n import status_label, t
from shop.messengers.base import ButtonSpec
from shop.tenant_runtime import tenant_cache_key, webhook_url as active_webhook_url

logger = logging.getLogger("shop.bot")

# Ленивый кэш (id, username) по платформе — get_me() не дёргаем на каждый апдейт.
_ME_CACHE: dict[str, tuple[str, str]] = {}

ACTION_MINE = "mine"
# Вход в браузерную версию: кнопка есть ТОЛЬКО в MAX — она нужна людям, у которых
# нет доступа к Telegram (в браузере telegram.org часто заблокирован).
ACTION_WEBLOGIN = "weblogin"


async def _get_me_cached(api) -> tuple[str, str]:
    """(id, username) бота по платформе. Пустой username НЕ кэшируем.

    Иначе разовый сбой get_me навсегда оставлял бота «без username»: кнопка
    мини-аппа уходила без поля bot, и MAX отклонял всё сообщение целиком
    («Field 'webApp' cannot be null») — из-за этого не приходило приветствие.
    """
    platform = getattr(api, "platform", "") or ""
    cache_key = tenant_cache_key(platform)
    cached = _ME_CACHE.get(cache_key)
    if cached is not None:
        return cached
    me = await api.get_me()
    pair = (str(me[0]), str(me[1]))
    if pair[1]:
        _ME_CACHE[cache_key] = pair
    return pair


async def build_shop_button(api) -> ButtonSpec:
    """Кнопка «Магазин».

    MAX: обычная кнопка-ССЫЛКА `https://max.ru/<бот>?startapp=shop` — так делает
    рабочий референс (city-marketplace-bot). Тип open_app в MAX собирается не
    всегда и роняет всё сообщение («Field 'webApp' cannot be null»), из-за чего
    не приходило приветствие.
    Telegram: web_app — адаптер сам подставит url из WEBHOOK_URL.
    """
    platform = getattr(api, "platform", "") or ""
    if platform == "max":
        _id, username = await _get_me_cached(api)
        username = (username or "").lstrip("@")
        if username:
            return ButtonSpec(
                kind="link", text=t("app.shop_button"),
                url=f"https://max.ru/{username}?startapp=shop",
            )
        # username неизвестен — ведём на веб-версию, чтобы кнопка не пропала
        base = active_webhook_url()
        return ButtonSpec(
            kind="link", text=t("app.shop_button"),
            url=f"{base}/app?startapp=shop" if base else "",
        )
    return ButtonSpec(kind="web_app", text=t("app.shop_button"), app_path="")


async def build_greeting_buttons(api) -> list[list[ButtonSpec]]:
    """Кнопки приветствия.

    В MAX мини-апп открывается кнопкой-ССЫЛКОЙ на max.ru (так делает рабочий
    референс): тип open_app там не всегда собирается и роняет всё сообщение
    («Field 'webApp' cannot be null» — из-за этого не приходило приветствие).
    В Telegram — обычная web_app-кнопка.
    """
    mine_btn = ButtonSpec(
        kind="callback", text=t("app.my_orders_button"), payload={"a": ACTION_MINE}
    )
    shop_btn = await build_shop_button(api)
    rows: list[list[ButtonSpec]] = [[shop_btn, mine_btn]]
    if getattr(api, "platform", "") == "max":
        # вход с компьютера нужен только тут: у пользователей MAX нет Telegram
        rows.append([ButtonSpec(kind="callback", text=t("app.web_login_button"),
                                payload={"a": ACTION_WEBLOGIN})])
    return rows


async def _send_greeting(api, upd, *, database) -> None:
    # Если мессенджер не передал chat_id (бывает у MAX в bot_started), сообщаем
    # об этом в лог: раньше приветствие уходило в никуда и пользователь видел
    # молчание.
    if not upd.chat_id:
        logger.warning(
            "greeting: пустой chat_id для %s user=%s — приветствие не отправлено",
            upd.platform, upd.user_id,
        )
        return
    buttons = await build_greeting_buttons(api)
    text = await _greeting_text(database)
    await api.send_text(upd.chat_id, text, buttons)


async def _greeting_text(database) -> str:
    """Текст приветствия: настраиваемый владелицей, с фолбэком на i18n.

    Владелица может изменить его в настройках магазина (админка → Настройки →
    «Приветствие бота»). Пустой строке — фолбэк на перевод из ru.json.
    """
    try:
        async with database.session() as session:
            s = await session.get(Setting, "settings")
            val = (s.value if s else {}) or {}
            text = str(val.get("greeting_text") or "").strip()
            if text:
                return text
    except Exception:  # noqa: BLE001 — БД недоступна: используем перевод
        logger.exception("greeting: не удалось прочитать настройку, использую перевод")
    return t("greeting.text")


async def handle_started(api, upd, *, database) -> None:
    """Старт бота (TG my_chat_member / MAX bot_started): приветствие + кнопки."""
    await _send_greeting(api, upd, database=database)


async def handle_message(api, upd, *, database) -> None:
    """Текстовое сообщение / /start: то же приветствие-витрина.

    Никаких текстовых команд: всё делается кнопками (решение владелицы).
    """
    await _send_greeting(api, upd, database=database)


def _label(status: str) -> str:
    return status_label(status)


def build_my_orders_text(orders: list[dict]) -> str:
    """Список заказов покупателя. orders — [{number,status,total}] (уже простые)."""
    if not orders:
        return t("orders.none")
    lines: list[str] = [t("orders.list_header")]
    for o in orders:
        number = o.get("number", "") or ""
        label = _label(o.get("status", "") or "")
        total = o.get("total", "0.00")
        lines.append(t("orders.list_line", number=number, label=label, total=total))
    return "\n".join(lines)


async def _send_web_login_code(api, upd, *, database) -> None:
    """Прислать код входа в браузер по кнопке «Войти с компьютера».

    Почему через бота: страница /web не может опереться на telegram.org (в РФ он
    часто недоступен), а бот живёт в мессенджере, который у человека работает.
    Код идёт отдельным сообщением с кнопкой «Скопировать код» — один тап, и он в
    буфере обмена; на странице останется нажать «Вставить».
    """
    from shop.services import web_login as web_login_svc

    if not upd.chat_id:
        logger.warning("login: пустой chat_id для %s user=%s", upd.platform, upd.user_id)
        return
    async with database.session() as session:
        account = await account_repo.upsert_account(
            session, platform=upd.platform, external_id=str(upd.user_id),
        )
        code = await web_login_svc.issue_code(session, int(account.id))
    base = active_webhook_url()
    url = f"{base}/web/" if base else "/web/"
    text = (
        f"{t('web_login.title')}\n\n"
        f"{t('web_login.code_line', code=code)}\n"
        f"{t('web_login.ttl', minutes=web_login_svc.CODE_TTL_MIN)}\n\n"
        f"{t('web_login.howto', url=url)}"
    )
    buttons = [[ButtonSpec(
        kind="clipboard", text=t("web_login.copy_button"), copy_text=code,
    )]]
    await api.send_text(upd.chat_id, text, buttons)


async def handle_buyer_callback(api, upd, *, database) -> None:
    """Callback покупателя: «Мои заказы» или «Войти с компьютера» (код)."""
    data = upd.data or {}
    action = str(data.get("a") or "")

    if action == ACTION_WEBLOGIN:
        await _send_web_login_code(api, upd, database=database)
        return

    if action != ACTION_MINE:
        await api.answer_callback(upd.callback_id, notification=t("orders.unknown_command"))
        return

    from shop.api.serialize import money
    from shop.services import orders as orders_svc

    async with database.session() as session:
        account = await account_repo.upsert_account(
            session, platform=upd.platform, external_id=str(upd.user_id),
        )
        orders = await orders_svc.list_mine(session, account.id)
        rows = [
            {
                "number": o.number,
                "status": o.status,
                "total": money(o.total),
            }
            for o in orders
        ]

    text = build_my_orders_text(rows)
    await api.send_text(upd.chat_id, text)
