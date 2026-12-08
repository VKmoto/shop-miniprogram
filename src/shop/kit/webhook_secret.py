"""Проверка секретов вебхуков. Должна вызываться ДО любой бизнес-логики."""
import hmac
import logging
import re
from aiohttp import web
from shop.config import WEBHOOK_SECRET

logger = logging.getLogger("shop.security")

# MAX принимает в secret только A-Z, a-z, 0-9 и дефис (5..256 символов).
# Наш WEBHOOK_SECRET может содержать другие знаки — тогда подписка создаётся,
# но события могут не доставляться. Для MAX отправляем «приведённый» вариант.
_MAX_SECRET_OK = re.compile(r"[^A-Za-z0-9-]")


def max_webhook_secret() -> str:
    """Секрет в формате, который принимает MAX (A-Za-z0-9-, 5..256 символов)."""
    cleaned = _MAX_SECRET_OK.sub("-", WEBHOOK_SECRET or "")
    if len(cleaned) < 5:
        cleaned = f"{cleaned}-shop".lstrip("-") or "shop-secret"
    return cleaned[:256]


def _check_header(request: web.Request, header: str) -> bool:
    incoming = request.headers.get(header, "")
    if not incoming:
        logger.warning("Отклонён запрос без %s от %s", header, request.remote)
        return False
    if not hmac.compare_digest(incoming, WEBHOOK_SECRET):
        logger.warning("Отклонён запрос с неверным секретом от %s", request.remote)
        return False
    return True


def verify_max_request(request: web.Request) -> bool:
    """Заголовок X-Max-Bot-Api-Secret (постановка MAX Bot API).

    Принимаем и исходный секрет, и «приведённый» к алфавиту MAX: подписка могла
    быть создана раньше с одного варианта, а сейчас используется другой.
    """
    incoming = request.headers.get("X-Max-Bot-Api-Secret", "")
    if not incoming:
        logger.warning("Отклонён запрос без X-Max-Bot-Api-Secret от %s", request.remote)
        return False
    for candidate in (WEBHOOK_SECRET, max_webhook_secret()):
        if candidate and hmac.compare_digest(incoming, candidate):
            return True
    logger.warning("Отклонён запрос с неверным секретом MAX от %s", request.remote)
    return False


def verify_telegram_request(request: web.Request) -> bool:
    """Заголовок X-Telegram-Bot-Api-Secret-Token (set_webhook secret_token)."""
    return _check_header(request, "X-Telegram-Bot-Api-Secret-Token")


# Обратная совместимость со старым именем из референса.
verify_webhook_request = verify_max_request