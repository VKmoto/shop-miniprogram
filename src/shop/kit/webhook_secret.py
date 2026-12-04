"""Проверка секретов вебхуков. Должна вызываться ДО любой бизнес-логики."""
import hmac
import logging
from aiohttp import web
from shop.config import WEBHOOK_SECRET

logger = logging.getLogger("shop.security")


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
    """Заголовок X-Max-Bot-Api-Secret (постановка MAX Bot API)."""
    return _check_header(request, "X-Max-Bot-Api-Secret")


def verify_telegram_request(request: web.Request) -> bool:
    """Заголовок X-Telegram-Bot-Api-Secret-Token (set_webhook secret_token)."""
    return _check_header(request, "X-Telegram-Bot-Api-Secret-Token")


# Обратная совместимость со старым именем из референса.
verify_webhook_request = verify_max_request