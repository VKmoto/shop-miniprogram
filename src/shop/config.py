"""Конфигурация приложения. Все секреты — только из переменных окружения.

Заимствует подход референсного проекта (city-marketplace-bot): понятные ошибки
на старте вместо загадочных падений в рантайме, и валидация типичных ошибок
деплоя (голое имя хоста Postgres-аддона Amvera, секрет вебхука не из нужного
набора, http вместо https).
"""
import logging
import os
import re

from dotenv import load_dotenv

load_dotenv()

APP_VERSION = "0.1.0"

# В контейнере Amvera время UTC, проект работает в России.
TIMEZONE = (os.getenv("TIMEZONE") or "Europe/Moscow").strip() or "Europe/Moscow"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} должен быть целым числом, а сейчас '{raw}'") from exc


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "да")


def _validate_dsn(name: str, url: str, schemes: tuple, example: str) -> None:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme.lower() not in schemes:
        raise RuntimeError(
            f"{name} должен быть URL со схемой {('/'.join(schemes))}://..., "
            f"а сейчас это '{url}'. Голого имени хоста недостаточно: нужны схема, "
            f"логин, пароль и имя базы. Пример: {example}"
        )
    if not parsed.hostname:
        raise RuntimeError(f"{name} не содержит хоста: '{url}'. Пример: {example}")


# === Мессенджеры ===
# Глобальные токены/секреты — ТОЛЬКО fallback для legacy single-tenant режима
# и стендов. В мультитенантном рантайме (MULTITENANT_RUNTIME_ENABLED=true)
# все секреты берутся из control DB (шифруются мастер-ключом), поэтому здесь
# жёсткого требования нет: глобальные tenant-секреты удаляются из .env
# после переноса магазина (этап 7).
TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_OWNER_ID = _env_int("TELEGRAM_OWNER_ID", 0)
MAX_BOT_TOKEN = (os.getenv("MAX_BOT_TOKEN") or "").strip()
MAX_OWNER_ID = _env_int("MAX_OWNER_ID", 0)
MAX_API_BASE = (os.getenv("MAX_API_BASE") or "https://platform-api2.max.ru").strip()

# === База / кэш ===
DATABASE_URL = os.getenv("DATABASE_URL")
REDIS_URL = (os.getenv("REDIS_URL") or "").strip()
# Мультитенантный рантайм включается только явно (этап 7 — перенос магазина).
# До этого приложение работает в прежнем single-tenant режиме.
MULTITENANT_RUNTIME_ENABLED = _env_bool("MULTITENANT_RUNTIME_ENABLED", False)
SHOP_LEGACY_SLUG = (os.getenv("SHOP_LEGACY_SLUG") or "shop").strip() or "shop"
_required = {"DATABASE_URL": DATABASE_URL}
_missing = [k for k, v in _required.items() if not v]
if _missing:
    raise RuntimeError(f"Отсутствуют обязательные переменные окружения: {', '.join(_missing)}")
_validate_dsn(
    "DATABASE_URL",
    DATABASE_URL,
    ("postgresql", "postgres"),
    "postgresql://user:password@amvera-<user>-cnpg-<project>-rw:5432/<dbname>",
)
if REDIS_URL:
    _validate_dsn("REDIS_URL", REDIS_URL, ("redis", "rediss"), "redis://:password@host:6379/0")

# === Вебхуки / сервер ===
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")
WEBHOOK_URL = (os.getenv("WEBHOOK_URL") or "").strip()
PORT = _env_int("PORT", 80)
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

if WEBHOOK_SECRET and not re.fullmatch(r"[A-Za-z0-9_-]{5,256}", WEBHOOK_SECRET):
    raise RuntimeError(
        "WEBHOOK_SECRET должен состоять из 5–256 символов A-Za-z0-9_- "
        f"(требование MAX Bot API), а сейчас '{WEBHOOK_SECRET}'."
    )
if WEBHOOK_URL and not WEBHOOK_URL.startswith("https://"):
    raise RuntimeError(
        f"WEBHOOK_URL должен начинаться с https:// (требование MAX Bot API), "
        f"а сейчас '{WEBHOOK_URL}'."
    )

# === Магазин ===
N_DAYS_REMINDER = _env_int("N_DAYS_REMINDER", 3)
if N_DAYS_REMINDER < 1:
    raise RuntimeError(f"N_DAYS_REMINDER должен быть 1 или больше, а сейчас {N_DAYS_REMINDER}")
# Порог напоминания «владелица не ответила в чате» (часы). Дефолт для env;
# переопределяется владелицей в настройках (Setting "settings" → reminder_hours).
REMINDER_HOURS = _env_int("REMINDER_HOURS", 4)
if REMINDER_HOURS < 1:
    raise RuntimeError(f"REMINDER_HOURS должен быть 1 или больше, а сейчас {REMINDER_HOURS}")
RETENTION_DAYS = _env_int("RETENTION_DAYS", 180)
if RETENTION_DAYS < 1:
    raise RuntimeError(f"RETENTION_DAYS должен быть 1 или больше, а сейчас {RETENTION_DAYS}")
LOCALE = (os.getenv("LOCALE") or "ru").strip()

# === Служба доставки (когда появятся ключи) ===
DELIVERY_PROVIDER = (os.getenv("DELIVERY_PROVIDER") or "none").strip().lower()
CDEK_URL = (os.getenv("CDEK_URL") or "https://api.cdek.ru").strip()
CDEK_CLIENT_ID = (os.getenv("CDEK_CLIENT_ID") or "").strip()
CDEK_CLIENT_SECRET = (os.getenv("CDEK_CLIENT_SECRET") or "").strip()

# === Сети (для локальной разработки в РФ) ===
# ТСПУ иногда ломает TLS 1.3 к MAX; на Amvera переменную не задавать.
TLS_MAX_VERSION = (os.getenv("TLS_MAX_VERSION") or "").strip()
# socks5://127.0.0.1:1080 — локально Telegramreach только через туннель; на Amvera пусто.
TELEGRAM_PROXY = (os.getenv("TELEGRAM_PROXY") or "").strip()

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("shop")

# Типичная ошибка деплоя на Amvera: домен задали, секрет забыли — бот при этом
# молчит (Telegram не пришлёт X-Telegram-Bot-Api-Secret-Token, приложение
# отклоняет такие запросы). Прячем загадку в понятную строку лога на старте.
if WEBHOOK_URL and not WEBHOOK_SECRET:
    logger.warning(
        "WEBHOOK_URL задан, а WEBHOOK_SECRET пуст — бот НЕ сможет принимать "
        "вебхуки (запросы отклоняются). Задайте WEBHOOK_SECRET в панели Amvera."
    )
if not WEBHOOK_URL:
    logger.warning(
        "WEBHOOK_URL пуст — вебхуки не регистрируются, бот будет молчать. "
        "Задайте публичный https-домен проекта (без пути) в панели Amvera."
    )
