"""Вход в магазин из обычного браузера через Telegram Login Widget.

Как это устроено
----------------
1. Браузер открывает `/web/` — это тот же мини-апп, но не внутри мессенджера,
   поэтому initData взять неоткуда.
2. На экране входа показывается **Telegram Login Widget** (кнопка «Log in with
   Telegram»), привязанная к нашему боту и домену магазина.
3. Telegram возвращает подписанные данные пользователя (id, имя, auth_date, hash).
   Подпись проверяется алгоритмом из документации Telegram:
       secret = SHA256(bot_token)
       hash   = HMAC_SHA256(secret, "key1=value1\nkey2=value2…")  (ключи по алфавиту)
4. Мы выпускаем СВОЙ сеансовый токен в cookie (HMAC на WEBHOOK_SECRET) и дальше
   все запросы /api/* авторизуем по нему — так же, как по X-Init-Data.

Почему свой токен, а не «доверять виджету на каждом запросе»: данные виджета
приходят один раз, их нельзя переиспользовать как заголовок, а auth_date быстро
устаревает. Cookie-сеанс живёт 30 дней и не требует повторного логина.

ВАЖНО для владельца бота: в @BotFather нужно выполнить `/setdomain` и указать
домен магазина (например `rawferma-rawferma.mia0.amvera.tech`), иначе Telegram
не покажет виджет на этом домене.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Optional

logger = logging.getLogger("shop.web_auth")

# Сколько живёт сеанс в браузере (30 дней).
SESSION_TTL_S = 30 * 24 * 3600
# Максимальный возраст данных виджета: старую подпись не принимаем (защита от
# повторного использования перехваченного ответа).
WIDGET_MAX_AGE_S = 24 * 3600

COOKIE_NAME = "shop_session"


def verify_widget(payload: dict, bot_token: str,
                  *, max_age_s: int = WIDGET_MAX_AGE_S,
                  now: Optional[float] = None) -> Optional[dict]:
    """Проверить подпись Telegram Login Widget. Вернуть данные или None.

    payload — то, что прислал виджет: id, first_name, last_name, username,
    photo_url, auth_date, hash. Пустые поля отбрасываем (Telegram их не включает
    в строку проверки).
    """
    if not isinstance(payload, dict) or not bot_token:
        return None
    received = str(payload.get("hash") or "")
    if not received:
        return None
    data = {
        k: v for k, v in payload.items()
        if k != "hash" and v is not None and str(v) != ""
    }
    if "auth_date" not in data or "id" not in data:
        return None
    check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hashlib.sha256(bot_token.encode()).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        logger.warning("widget: подпись не сошлась (id=%s)", data.get("id"))
        return None
    try:
        auth_date = int(data["auth_date"])
    except (TypeError, ValueError):
        return None
    if (now or time.time()) - auth_date > max_age_s:
        logger.warning("widget: данные устарели (auth_date=%s)", auth_date)
        return None
    return data


def sign_session(secret: str, account_id: int, platform: str,
                 *, now: Optional[float] = None) -> str:
    """Собрать сеансовый токен: `<account_id>.<platform>.<ts>.<hmac>`."""
    ts = int(now or time.time())
    raw = f"{int(account_id)}.{platform}.{ts}"
    sig = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{raw}.{sig}"


def read_session(secret: str, token: str,
                 *, ttl_s: int = SESSION_TTL_S,
                 now: Optional[float] = None) -> Optional[tuple[int, str]]:
    """Проверить сеансовый токен. Вернуть (account_id, platform) или None."""
    if not token or not secret:
        return None
    parts = token.split(".")
    if len(parts) != 4:
        return None
    account_id, platform, ts_raw, sig = parts
    if platform not in ("telegram", "max"):
        return None
    raw = f"{account_id}.{platform}.{ts_raw}"
    expected = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        ts = int(ts_raw)
    except (TypeError, ValueError):
        return None
    if (now or time.time()) - ts > ttl_s:
        return None
    try:
        return int(account_id), platform
    except (TypeError, ValueError):
        return None
