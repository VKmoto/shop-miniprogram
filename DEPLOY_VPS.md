# Деплой на VPS aikeybot.ru (Docker) — ветка `feature/agent-api`

> Ветка **не деплоится на Amvera**. `main` остаётся на Amvera как есть.
> На этом VPS уже работают другие проекты, поэтому наш деплой использует
> существующие Postgres, Redis и Nginx Proxy Manager и **не занимает 80/443**.

## Что уже есть на VPS

- `152.228.115.141`, Ubuntu 26.04, Docker Compose.
- `postgres` — PostgreSQL 16, сеть `internal`, порт только `127.0.0.1:5432`.
  Базы соседей: `botdb`, `invora`, `marketplace`.
- `redis` — Redis 7, сеть `internal`, порт только `127.0.0.1:6379`.
- `npm` — Nginx Proxy Manager, сети `proxy`, порты 80/443/81/8443.
  Пароль панели утерян, поэтому поддомены ведутся вручную в
  `/home/deploy/apps/proxy/data/nginx/custom/http.conf`.
- `tg-tunnel` — SOCKS5-туннель на хост-порту `18888` (Telegram через старый VPS).
- Наш проект: `/home/deploy/apps/shop`, пользователь `deploy`, ветка `feature/agent-api`.
- Отдельная база и роль `shop` уже созданы в существующем Postgres.
  Пароль лежит на VPS в `/root/shop_db_password` (root-only, `chmod 600`).

SSH-порт 22 временно закрыт хостером. Доступ:
`ssh -p 2233 root@152.228.115.141`, в `~/.ssh/config` алиас `newvps` уже с `Port 2233`.
Пользователь `deploy` имеет deploy-ключ `~/.ssh/shop_deploy` и алиас `github-shop`.

> **Внимание (спотыкач каждого агента):** кавычки PowerShell ломают однострочные
> `ssh`-команды с пайпами, `grep -E` и SQL. Складывайте скрипт в переменную,
> кодируйте в base64 и выполняйте `ssh newvps "echo <b64> | base64 -d | bash"`;
> вывод — в UTF-8-файл (`Out-File -Encoding utf8`) и читать через `read`.
> Подробности — в `AGENTS.md`.

## Важно до запуска

- **Не запускайте VPS-копию с теми же токенами ботов, что и прод на Amvera.**
  Один бот имеет один вебхук. Нужны новые токены ботов или остановленный прод
  на Amvera.
- Наша база `shop` — **новая и пустая**. Данные с Amvera автоматически не
  переносятся.
- Медиа (фото/видео) хранятся в мессенджерах; персистентно нужен только
  Postgres.
- `WEBHOOK_URL` — публичный HTTPS-адрес без пути и завершающего слэша:
  `https://shop.aikeybot.ru`.
- A-запись `shop.aikeybot.ru` → `152.228.115.141` должна существовать **до**
  выпуска сертификата и запуска ботов. Без неё можно собрать контейнер и
  проверить его локально, но Telegram/MAX вебхуки работать не будут.
- Приложение запускается **в одном экземпляре** (планировщик, кэши и SSE — в
  памяти процесса).

## 1. Код и настройки

```bash
cd /home/deploy/apps/shop
sudo -u deploy git pull --ff-only
sudo -u deploy cp -n .env.vps.example .env
sudo -u deploy nano .env
```

В `.env` обязательно заполнить:

- `DATABASE_URL` — пароль взять из `/root/shop_db_password`:
  `postgresql://shop:<пароль>@postgres:5432/shop`;
- хотя бы один из `TELEGRAM_BOT_TOKEN` / `MAX_BOT_TOKEN` и соответствующий
  `*_OWNER_ID`;
- `WEBHOOK_URL=https://shop.aikeybot.ru`, `WEBHOOK_SECRET` (случайная строка
  5–256 символов `A-Za-z0-9_-`);
- `TELEGRAM_PROXY=socks5://host.docker.internal:18888` (Telegram с российского
  VPS напрямую недоступен);
- при желании Redis (контейнер `redis`, отдельная DB 1):
  `REDIS_URL=redis://:<URL-encoded пароль>@redis:6379/1`.
  Пароль Redis лежит в `/home/deploy/apps/infra/docker-compose.yml`; спецсимволы
  в пароле нужно URL-кодировать. Если Redis не нужен — приложение тихо
  работает без него (FSM в памяти).

## 2. Запуск

```bash
cd /home/deploy/apps/shop
sudo -u deploy docker compose -f docker-compose.vps.yml up -d --build
sudo -u deploy docker compose -f docker-compose.vps.yml ps
sudo -u deploy docker compose -f docker-compose.vps.yml logs -f app
```

- Приложение накатывает миграции Alembic при старте.
- Healthcheck в образе; `ps` покажет `healthy`.
- Локальная проверка с VPS: `curl -s http://127.0.0.1:8080/` → `ok`.
- Наружу порт 8080 не публикуется; вход — через Nginx Proxy Manager.

Для локальной проверки без A-записи/сертификата можно временно поставить в
`.env` `WEBHOOK_URL=` (пусто) и тестовый токен: приложение поднимется, но
вебхуки Telegram/MAX регистрироваться не будут.

## 3. Nginx и сертификат

Блок-заготовка лежит в репозитории: `deploy/nginx/shop.aikeybot.ru.conf`.
Порядок на VPS (от root; общий файл Nginx не ломаем — только дописываем):

1. Сделать резервную копию `custom/http.conf`.
2. Добавить **только server-блок `:80`** из `shop.aikeybot.ru.conf` в
   `/home/deploy/apps/proxy/data/nginx/custom/http.conf`.
3. Проверить и перезагрузить:
   ```bash
   docker exec npm nginx -t
   docker exec npm nginx -s reload
   ```
4. После появления A-записи выпустить сертификат (certbot внутри `npm`):
   ```bash
   docker exec npm certbot certonly --webroot \
     -w /data/letsencrypt-acme-challenge \
     -d shop.aikeybot.ru --cert-name shop.aikeybot.ru \
     --non-interactive --agree-tos --no-eff-email
   ```
5. Добавить server-блок `:443` (весь остальной файл `shop.aikeybot.ru.conf`),
   снова `nginx -t` и `nginx -s reload`.

Существующий cron на VPS продлевает сертификаты:
`docker exec npm certbot renew -q --webroot -w /data/letsencrypt-acme-challenge`.
Новый сертификат попадёт в это продление автоматически.

Настройки блока: корень `/` отдаёт 302 на `/app/` (health приложения при этом
остаётся доступен напрямую в контейнере), `client_max_body_size 60m`, SSE
`/v1/events` без буферизации и с `proxy_read_timeout 3600s`, `/media/` без
буферизации, `proxy_pass` на `shop-app:8080` по сети `proxy` с резолвом Docker DNS.

## 4. Обновление

```bash
cd /home/deploy/apps/shop
sudo -u deploy git pull --ff-only
sudo -u deploy docker compose -f docker-compose.vps.yml up -d --build
```

Миграции применятся при старте. Старые образы: `docker image prune -f`.

**ВАЖНО: при включённом рантайме вебхуки ботов обрабатывает контейнер `worker`
(shop-worker), а не `app`. Команда выше обновляет только `app` — worker остаётся
на старом образе, и изменения бота (например, текст приветствия) НЕ применяются,
хотя настройки успешно сохраняются. Уже был прод-баг: «подпись бота сохраняется,
но не меняется» — worker работал с образом старше фичи приветствия.
Всегда обновляйте ОБА сервиса:**

```bash
cd /home/deploy/apps/shop
sudo -u deploy docker compose -f docker-compose.vps.yml --profile tenant up -d --build
```

## 5. Резервные копии

Наша база живёт в общем контейнере `postgres`; соседние базы не трогаем.

```bash
# бэкап только нашей базы
docker exec postgres pg_dump -U app shop > /root/shop-backup-$(date +%F).sql
```

Восстановление в нашу базу (только после остановки app):
```bash
cd /home/deploy/apps/shop
sudo -u deploy docker compose -f docker-compose.vps.yml stop app
docker exec postgres psql -U app -d shop -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
docker exec -i postgres psql -U app -d shop < /root/shop-backup-YYYY-MM-DD.sql
sudo -u deploy docker compose -f docker-compose.vps.yml start app
```

## 5.1. Управляющий контур (мультитенантность, этапы 0–1)

Управляющая база — `shop_control` (роль `shop_control`) в том же
PostgreSQL-кластере; не путать с tenant-базой магазина `shop`.

- Мастер-ключ: `/root/shop_platform_master_key` (root-only, не в git).
- Пароль control DB: `/root/shop_control_db_password` (root-only).
- Переменные в `/home/deploy/apps/shop/.env`:
  `CONTROL_DATABASE_URL`, `PLATFORM_MASTER_KEY`, `PLATFORM_DOMAIN`.
- Миграции control DB не запускаются при старте приложения — только явно.
- Текущий магазин зарегистрирован как tenant `shop` (host
  `shop.aikeybot.ru`); переключение рантайма на мультитенантность будет
  отдельным этапом (см. `docs/MULTITENANT_PLAN.md`).
- Мультитенантный рантайм включается `MULTITENANT_RUNTIME_ENABLED=true` в
  `.env`; до этапа 7 флаг должен оставаться `false` — магазин работает в
  прежнем режиме. Tenant-вебхуки: `https://hooks.aikeybot.ru/t/<slug>/telegram`
  и `/max` (Nginx-блок для `hooks` появится на этапе запуска).

### Этап 3: outbox и воркер

- В tenant DB добавлены `outbox_events` и `webhook_inbox` (миграция
  `0018_outbox_webhooks`). Tenant-мигратор:

```bash
cd /home/deploy/apps/shop
sudo -u deploy docker compose -f docker-compose.vps.yml exec -T app \
  python -m shop.control.cli migrate-tenants
```

- Панель хостера: `https://admin.aikeybot.ru/admin/` (root редиректит на неё).
  Вход — пароль + TOTP; администратор создаётся/сбрасывается командой
  `docker exec -e ADMIN_PASSWORD=... -e ADMIN_LOGIN=admin shop-app python -m shop.control.cli create-admin`.
  Control-миграция `0002_admin_sessions` применяется командой
  `docker exec shop-app python -m shop.control.cli migrate`.
- Host-agent (этап 4): systemd-сервис `shop-host-agent` на `/opt/shop-host-agent`,
  слушает `:18100`, токен — `/root/shop_host_agent_token`, окружение —
  `/root/shop_host_agent.env`. Умеет только `POST /ensure-host` (Nginx-блок +
  certbot для разрешённого поддомена платформы); worker обращается к нему по
  `HOST_AGENT_URL=http://host.docker.internal:18100` и `HOST_AGENT_TOKEN`.
  Логи: `journalctl -u shop-host-agent`.
  Дополнительно через агент идут ежедневные `pg_dump` в
  `/home/deploy/backups/shop` на старом VPS (30 дней, лимит 5 ГБ) и письма
  алертов через `bbx mail`. Для worker порт `18100` открыт в UFW только для
  Docker-сети: `ufw allow from 172.16.0.0/12 to any port 18100 proto tcp`.
  Операторские команды (запускать только осознанно; `shop` защищён от
  удаления):
  - `docker exec shop-app python -m shop.control.cli export-tenant --slug <slug> --output /tmp/export-<slug>.sql`
    → затем `docker cp shop-app:/tmp/export-<slug>.sql .`;
  - `docker exec shop-app python -m shop.control.cli restore-tenant --slug <slug> --confirm <slug>`
    (по умолчанию последний успешный бэкап; перед восстановлением агент делает
    страховочный бэкап, база пересоздаётся);
  - `docker exec shop-app python -m shop.control.cli delete-tenant --slug <slug> --confirm <slug>`
    (отключает вебхуки, делает финальный бэкап, снимает Nginx-блок и удаляет БД).
- Воркер — отдельный профиль `tenant`. Сейчас он обрабатывает provisioning
  (создание tenant DB/роли/миграции), а tenant outbox/scheduler включаются
  только при `MULTITENANT_RUNTIME_ENABLED=true`. Запуск/обновление:

```bash
sudo -u deploy docker compose -f docker-compose.vps.yml --profile tenant up -d --build
```

- При включённом рантайме HTTP-вебхуки пишутся в `webhook_inbox` + `outbox`,
  а воркер обрабатывает их через `Dispatcher.process_now` с ретраями. Периодические
  задачи (напоминания, очистка) ставит только лидер scheduler'а через
  PostgreSQL advisory-lock.

```bash
cd /home/deploy/apps/shop
sudo -u deploy docker compose -f docker-compose.vps.yml exec -T app \
  python -m shop.control.cli migrate
sudo -u deploy docker compose -f docker-compose.vps.yml exec -T app \
  python -m shop.control.cli list-tenants
```

Неизвестные поддомены `*.aikeybot.ru` отдают `404` (шаблон блока:
`deploy/nginx/shop-wildcard-404.conf`); `shop.aikeybot.ru` продолжает
работать по своему exact-блоку.

## 6. Диагностика

- Приложение не поднялось: `docker compose -f docker-compose.vps.yml logs app`.
  Чаще всего — неверный пароль в `DATABASE_URL` или не задан токен.
- Бот молчит: проверьте A-запись, сертификат, `WEBHOOK_URL`/`WEBHOOK_SECRET`,
  логи watchdog; Telegram должен ходить через `TELEGRAM_PROXY`.
- 413 при загрузке видео: проверьте `client_max_body_size` в Nginx-блоке.
- SSE приходит одним куском: нужен `proxy_buffering off` для `/v1/events`.
- `nginx -t` перед каждым `reload` обязателен; общий `custom/http.conf`
  обслуживает и другие проекты.

## Альтернатива: самостоятельный Docker Compose

Файл `docker-compose.yml` (app + свой Postgres) остаётся для CI и локальной
разработки. В нём используются `POSTGRES_USER/PASSWORD/DB` и `DATABASE_URL` с
хостом `db`. На VPS aikeybot.ru применять его не нужно — production-вариант
это `docker-compose.vps.yml`.
