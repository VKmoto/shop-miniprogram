"""Проверка секретов вебхуков. Должна вызываться ДО любой бизнес-логики."""
import hmac
import logging
import re
from typing import Optional

from aiohttp import web

from shop.tenant_runtime import webhook_secret as active_webhook_secret

logger = logging.getLogger("shop.security")

# MAX принимает в secret только A-Z, a-z, 0-9 и дефис (5..256 символов).
# Наш WEBHOOK_SECRET может содержать другие знаки — тогда подписка создаётся,
# но события могут не доставляться. Для MAX отправляем «приведённый» вариант.
_MAX_SECRET_OK = re.compile(r"[^A-Za-z0-9-]")


def max_webhook_secret(secret: Optional[str] = None) -> str:
    """Секрет в формате, который принимает MAX (A-Za-z0-9-, 5..256 символов)."""
    base = active_webhook_secret("max") if secret is None else secret
    cleaned = _MAX_SECRET_OK.sub("-", base or "")
    if len(cleaned) < 5:
        cleaned = f"{cleaned}-shop".lstrip("-") or "shop-secret-0"
    return cleaned[:256]


def normalize_max_secret(secret: str) -> str:
    """Привести секрет бота к формату MAX (A-Za-z0-9-, 5..256 символов).

    Используется при регистрации вебхука в панели: секрет магазина может
    содержать другие знаки, но MAX принимает только A-Za-z0-9-.
    """
    cleaned = _MAX_SECRET_OK.sub("-", secret or "")
    if len(cleaned) < 5:
        cleaned = f"{cleaned}-shop".lstrip("-") or "shop-secret-0"
    return cleaned[:256]


def _check_header(request: web.Request, header: str, secret: str) -> bool:
    incoming = request.headers.get(header, "")
    if not incoming:
        logger.warning("Отклонён запрос без %s от %s", header, request.remote)
        return False
    if not hmac.compare_digest(incoming, secret):
        logger.warning("Отклонён запрос с неверным секретом от %s", request.remote)
        return False
    return True


def verify_max_request(request: web.Request, secret: Optional[str] = None) -> bool:
    """Заголовок X-Max-Bot-Api-Secret (постановка MAX Bot API).

    Принимаем и исходный секрет, и «приведённый» к алфавиту MAX: подписка могла
    быть создана раньше с одного варианта, а сейчас используется другой.

    secret — секрет конкретного магазина; без него берётся активный tenant или
    legacy-настройка.
    """
    incoming = request.headers.get("X-Max-Bot-Api-Secret", "")
    if not incoming:
        logger.warning("Отклонён запрос без X-Max-Bot-Api-Secret от %s", request.remote)
        return False
    base = active_webhook_secret("max") if secret is None else secret
    for candidate in (base, max_webhook_secret(base)):
        if candidate and hmac.compare_digest(incoming, candidate):
            return True
    logger.warning("Отклонён запрос с неверным секретом MAX от %s", request.remote)
    return False


def verify_telegram_request(request: web.Request, secret: Optional[str] = None) -> bool:
    """Заголовок X-Telegram-Bot-Api-Secret-Token (set_webhook secret_token)."""
    base = active_webhook_secret("telegram") if secret is None else secret
    return _check_header(request, "X-Telegram-Bot-Api-Secret-Token", base)


# Обратная совместимость со старым именем из референса.
verify_webhook_request = verify_max_request
