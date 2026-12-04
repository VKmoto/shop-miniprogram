import os
import sys
from pathlib import Path

# env ДО импорта config — тот же приём, что в референсе: конфигурация
# валидируется на импорте, поэтому переменные должны стоять заранее.
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/shop")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("MAX_BOT_TOKEN", "")
os.environ.setdefault("WEBHOOK_SECRET", "test-webhook-secret")
os.environ.setdefault("WEBHOOK_URL", "https://example.amveracloud.com")
os.environ.setdefault("REDIS_URL", "")
os.environ.setdefault("TLS_MAX_VERSION", "")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
