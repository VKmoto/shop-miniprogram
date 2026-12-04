"""Вход покупателя в боте: приветствие-витрина и «Мои заказы».

Корзина и оформление — в мини-аппе (не здесь). От бота покупатель получает:
- короткое приветствие про мёд/травы/пастилу/шоколад;
- кнопку «🛍 Открыть магазин» (web_app/open_app deep link в мини-апп);
- кнопку «📦 Мои заказы» (callback a=="mine") — список его заказов со статусами.

Кнопку «Написать продавцу» НЕ делаем ссылкой на профиль: username ВЛАДЕЛИЦЫ у нас
нет в env (get_me() вернёт username бота, не продавца). Как только OWNER username
появится — добавим link-кнопку через api.profile_link(owner_username).

build_shop_button различает платформы:
- Telegram: ButtonSpec(kind="web_app", ...) — адаптер сам соберёт url из WEBHOOK_URL;
- MAX: нужен deep link `https://max.ru/<username>?startapp=shop`, username берём
  из api.get_me() и лениво кэшируем по платформе в модуле.
"""
from __future__ import annotations

from shop.bot.owner_handlers import _full_number  # noqa: F401  (переиспользуем хелпер номера)
from shop.db import account_repo
from shop.domain.orders import STATUS_LABELS, OrderStatus
from shop.messengers.base import ButtonSpec

# Ленивый кэш (id, username) по платформе — get_me() не дёргаем на каждый апдейт.
_ME_CACHE: dict[str, tuple[str, str]] = {}

ACTION_MINE = "mine"

GREETING = (
    "🍯 Добро пожаловать в лавку здоровой еды!\n"
    "Мёд, сушёные травы, пастила и шоколад собственного производства.\n"
    "Откройте магазин, чтобы выбрать и оформить заказ."
)


async def _get_me_cached(api) -> tuple[str, str]:
    platform = getattr(api, "platform", "") or ""
    cached = _ME_CACHE.get(platform)
    if cached is not None:
        return cached
    me = await api.get_me()
    _ME_CACHE[platform] = tuple(me)  # type: ignore[assignment]
    return tuple(me)  # type: ignore[return-value]


async def build_shop_button(api) -> ButtonSpec:
    """Кнопка «Открыть магазин»: web_app для TG, open_app deep link для MAX."""
    platform = getattr(api, "platform", "") or ""
    if platform == "max":
        _id, username = await _get_me_cached(api)
        link = f"https://max.ru/{username.lstrip('@')}?startapp=shop" if username else ""
        return ButtonSpec(kind="web_app", text="🛍 Открыть магазин", url=link)
    # Telegram: адаптер подставит url = WEBHOOK_URL/app/<app_path> сам.
    return ButtonSpec(kind="web_app", text="🛍 Открыть магазин", app_path="")


async def build_greeting_buttons(api) -> list[list[ButtonSpec]]:
    shop_btn = await build_shop_button(api)
    mine_btn = ButtonSpec(
        kind="callback", text="📦 Мои заказы", payload={"a": ACTION_MINE}
    )
    # web_app — 1 «интерактивная» (лимит MAX ≤3 в ряду), callback не считается.
    return [[shop_btn, mine_btn]]


async def _send_greeting(api, upd) -> None:
    buttons = await build_greeting_buttons(api)
    await api.send_text(upd.chat_id, GREETING, buttons)


async def handle_started(api, upd, *, database) -> None:
    """Старт бота (TG my_chat_member / MAX bot_started): приветствие + кнопки."""
    await _send_greeting(api, upd)


async def handle_message(api, upd, *, database) -> None:
    """Текстовое сообщение / /start: то же приветствие-витрина."""
    await _send_greeting(api, upd)


def _label(status: str) -> str:
    try:
        return STATUS_LABELS[OrderStatus(status)]
    except ValueError:
        return status


def build_my_orders_text(orders: list[dict]) -> str:
    """Список заказов покупателя. orders — [{number,status,total}] (уже простые)."""
    if not orders:
        return "У вас пока нет заказов. Загляните в магазин 🍯"
    lines: list[str] = ["📦 Ваши заказы:"]
    for o in orders:
        number = o.get("number", "") or ""
        label = _label(o.get("status", "") or "")
        total = o.get("total", "0.00")
        lines.append(f"• {number} — {label} — {total} ₽")
    return "\n".join(lines)


async def handle_buyer_callback(api, upd, *, database) -> None:
    """Callback покупателя: «Мои заказы» (a=="mine")."""
    data = upd.data or {}
    action = str(data.get("a") or "")

    if action != ACTION_MINE:
        await api.answer_callback(upd.callback_id, notification="Нет такой команды")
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
