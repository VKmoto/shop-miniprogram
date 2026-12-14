# Деплой на новый VPS (Docker) — ветка `feature/agent-api`

> Ветка **не деплоится на Amvera**. `main` остаётся на Amvera как есть.
> Ниже — подготовка к запуску на своём VPS: приложение + PostgreSQL в
> `docker-compose`, HTTPS-прокси (nginx/Traefik) — ваш, снаружи.

## Что нужно на VPS

- Ubuntu 22.04/24.04 (или другой Linux с Docker), 1–2 ГБ RAM, 10+ ГБ диска.
- Docker Engine и плагин Compose (`docker compose version`).
- Домен, A-запись которого указывает на IP VPS.
- Открытые порты **80/443** (для HTTPS-прокси) и SSH. Порт приложения (8080)
  наружу открывать не нужно.
- Свой HTTPS-прокси (nginx/Traefik) с сертификатом (Let's Encrypt и т. п.).

## Важно до запуска

- **Не запускайте VPS-копию с теми же токенами ботов, что и прод на Amvera.**
  Один бот может иметь только один вебхук: два приложения начнут перебивать
  вебхуки друг у друга. Для новой площадки нужны **новые токены ботов** или
  остановленный прод на Amvera.
- База на VPS — **новая и пустая**. Данные с Amvera автоматически не
  переносятся (если понадобится — отдельный дамп/импорт).
- Медиа (фото/видео) по-прежнему хранятся в мессенджерах; на VPS персистентно
  нужен только volume PostgreSQL.
- `WEBHOOK_URL` — публичный HTTPS-адрес **без пути и без слэша в конце**,
  например `https://shop.example.com`. На него строятся вебхуки
  `/webhooks/telegram`, `/webhooks/max` и ссылки мини-аппа `/app`.
- `docs/AGENT_API.md` — про агентский API. Он доступен по `/v1/*` и `/mcp`
  только при включённых агентах (админка → «Настройки» → «Ассистенты»).

## 1. Клонирование и настройки

```bash
git clone <адрес-репозитория> shop-miniapp
cd shop-miniapp
git checkout feature/agent-api

cp .env.vps.example .env
chmod 600 .env
nano .env
```

В `.env` обязательно заполните:

- `POSTGRES_PASSWORD` и `DATABASE_URL` (пароль должен совпадать; если в пароле
  есть `@ : / ? # %`, экранируйте их URL-кодированием — проще пароль из букв и
  цифр);
- хотя бы один из `TELEGRAM_BOT_TOKEN` / `MAX_BOT_TOKEN` и соответствующий
  `*_OWNER_ID`;
- `WEBHOOK_URL` и `WEBHOOK_SECRET` (случайная строка 5–256 символов
  `A-Za-z0-9_-`).

## 2. Запуск

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f app
```

- Приложение при старте само накатывает миграции Alembic на базу.
- Healthcheck встроен в образ: `docker compose ps` покажет `healthy`.
- Проверка с VPS: `curl -s http://127.0.0.1:8080/` → `ok`.
- Watchdog сам переустановит вебхуки Telegram/MAX по `WEBHOOK_URL`
  (в логах — строки `watchdog ... register_webhook`).

Если поменяли `.env` — `docker compose up -d` пересоздаст контейнер с новыми
переменными (образ пересоберётся только при `--build`).

## Redis на VPS (уже есть отдельным контейнером)

Приложение использует Redis только для состояний бота (FSM); если Redis
недоступен или `REDIS_URL` пуст — оно тихо работает на памяти процесса. Ничего
обязательного в Redis не хранится. Два способа подключить существующий контейнер:

**A. Порт Redis опубликован на хосте** (`docker ps` показывает `0.0.0.0:6379->6379/tcp`
или `127.0.0.1:6379->6379/tcp`):

```dotenv
REDIS_URL=redis://host.docker.internal:6379/0
```

`host.docker.internal` уже добавлен в `app` (`extra_hosts: host-gateway`).
Если порт привязан только к `127.0.0.1` хоста, из контейнера он недоступен —
используйте вариант B или опубликуйте Redis на `0.0.0.0` (с паролем/файрволом).
С паролем: `redis://:ПАРОЛЬ@host.docker.internal:6379/0`.

**B. Redis в собственной docker-сети.** Узнайте сеть и имя контейнера:

```bash
docker inspect <redis-контейнер> --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}'
docker ps --format '{{.Names}}'
```

В `.env`:

```dotenv
REDIS_NETWORK=<имя_сети_из_первой_команды>
REDIS_URL=redis://<имя_redis_контейнера>:6379/0
```

и запускайте с дополнительным файлом:

```bash
docker compose -f docker-compose.yml -f docker-compose.redis.yml up -d --build
```

(в `.env`-примере есть оба варианта комментариями).

## 3. Прокси и HTTPS

Приложение слушает `127.0.0.1:8080` на VPS (порт меняется `APP_PORT` в `.env`).

### nginx на хосте (пример)

```nginx
server {
    listen 80;
    server_name shop.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name shop.example.com;

    ssl_certificate     /etc/letsencrypt/live/shop.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/shop.example.com/privkey.pem;

    # Видео товаров до 50 МБ + запас; иначе nginx вернёт 413 раньше приложения.
    client_max_body_size 60m;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }

    # SSE агентского API (GET /v1/events): без буферизации и с долгим таймаутом.
    location /v1/events {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 3600s;
    }

    # Видео /media/{id} отдаётся потоком/с Range — буферизация не нужна.
    location /media/ {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }
}
```

### Прокси в Docker (Traefik или nginx-контейнер)

Если ваш прокси — контейнер, `127.0.0.1:8080` ему не виден. Подключите `app`
к сети прокси: создайте `docker-compose.override.yml` рядом с
`docker-compose.yml`:

```yaml
services:
  app:
    networks:
      - proxy

networks:
  proxy:
    external: true
    name: <имя_сети_вашего_прокси>
```

и уберите/закомментируйте `ports` у `app` в основном compose (или задайте
`APP_BIND=0.0.0.0` и закройте 8080 файрволом). Для Traefik добавьте обычные
метки `traefik.enable=true` и роутер на порт 8080 контейнера. Настройки SSE
(`proxy_buffering off`, долгий `readTimeout`, отключённый gzip) остаются
актуальными и для Traefik: у HTTP-роутера должен быть достаточный readTimeout,
например `--entrypoints.websecure.http.readTimeout=1h`.

## 4. Обновление приложения

```bash
git pull --ff-only
docker compose up -d --build
docker compose logs --tail=100 app
```

Миграции БД накатятся автоматически при старте. Старые образы можно чистить:
`docker image prune -f`.

> **Один экземпляр `app`.** Планировщик, кэши и SSE-шина событий живут в
> памяти процесса. Не масштабируйте `app` в несколько реплик без переезда
> планировщика/событий на Redis — иначе напоминания и агентские события
> разъедутся по инстансам.

## 5. Резервные копии

```bash
# бэкап базы
docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > backup-$(date +%F).sql
```

(проще выполнять в каталоге проекта, где лежит `.env`, подставив значения из
`.env` вручную, если переменные не экспортированы в shell).

Восстановление в **пустую** базу:

```bash
docker compose stop app
docker compose exec -T db dropdb -U shop shop
docker compose exec -T db createdb -U shop shop
docker compose exec -T db psql -U shop -d shop < backup-YYYY-MM-DD.sql
docker compose start app
```

(`shop`/`shop` — из `POSTGRES_USER`/`POSTGRES_DB`.)

`docker compose down` **не** удаляет volume `postgres_data`. Не используйте
`docker compose down -v`, если не хотите потерять базу.

## 6. Диагностика

- Приложение не поднялось: `docker compose logs app` — чаще всего ошибка в
  `DATABASE_URL` (не совпал пароль) или не задан ни один токен мессенджера.
- Бот молчит: проверьте `WEBHOOK_URL` (должен быть https и доступен снаружи),
  `WEBHOOK_SECRET` и логи watchdog; порт 80/443 должны быть проброшены на
  прокси.
- 413 при загрузке видео: увеличьте `client_max_body_size` в прокси.
- SSE-поток рвётся/приходит только в конце: выключите буферизацию
  (`proxy_buffering off` / `proxy_read_timeout` ≥ 1 часа) для `/v1/events`.
- Порт 8080 наружу не публикуйте: доступ к нему должен быть только у прокси.
