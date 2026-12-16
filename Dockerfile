# Образ приложения для VPS (ветка feature/agent-api; main остаётся на Amvera).
# Сборка на VPS из git: docker compose up -d --build
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    PYTHONPATH=/app/src

WORKDIR /app

# ca-certificates — HTTPS к Telegram/MAX; tzdata — ZoneInfo("Europe/Moscow").
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Приложению нужны main.py, alembic.ini (миграции при старте) и src/ вместе
# с собранным бандлом мини-аппа (src/shop/web/miniapp/dist коммитится в git).
COPY main.py alembic.ini alembic_control.ini ./
COPY src ./src

# Приложение не пишет на диск; запускаем от непривилегированного пользователя.
USER nobody

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8080') + '/', timeout=4)"

CMD ["python", "main.py"]
