# Shop — интернет-магазин в Telegram и MAX

Витрина товаров до 500 позиций в двух мессенджерах (Telegram + MAX) с корзиной,
заказами без эквайринга (оплата вне системы), админкой владелицы по Owner ID,
чек-листом сборки, напоминаниями о залежавшихся заказах, статистикой,
ручной загрузкой заказов «с телефона» и промо-сообщением с кнопкой «Открыть магазин».

## Документация

| Файл | О чём |
|---|---|
| [SPEC.md](SPEC.md) | Спецификация: доменная модель, статусы, медиа-конвейер, эндпоинты, риски |
| [PLAN.md](PLAN.md) | План выполнения по этапам с критериями готовности |
| [ARCHITECTURE.md](ARCHITECTURE.md) | **Живая** архитектура текущего состояния (обновляется по мере кода) |
| [OWNER_GUIDE.md](OWNER_GUIDE.md) | Мануал владелицы: просто и по шагам |
| [DEPLOY_VPS.md](DEPLOY_VPS.md) | Деплой ветки агентского API на свой VPS (Docker + PostgreSQL), настройка nginx/Traefik |
| [.env.example](.env.example) | Все переменные окружения |

> Ветка `feature/agent-api` готовится к переезду на VPS: в ней есть `Dockerfile`,
> `docker-compose.yml` (приложение + PostgreSQL) и `.env.vps.example`.
> `main` по-прежнему деплоится на Amvera.

## Стек

Python 3.12 · aiohttp (вебхуки/API/раздача мини-аппа) · aiogram 3 (Telegram) ·
свой клиент MAX Bot API (platform-api2.max.ru) · PostgreSQL (asyncpg + SQLAlchemy 2 + Alembic) ·
APScheduler · React 19 + Vite + TypeScript + Tailwind 4 (единый мини-апп на обе платформы) ·
деплой — Amvera (контейнер + аддон Postgres).

## Быстрый старт (разработка)

```powershell
copy .env.example .env      # заполнить токены
python -m venv .venv ; .venv\Scripts\activate
pip install -r requirements.txt
python -m shop.main          # http://localhost:8080  -> "ok"
python -m pytest             # тесты (без интеграционных: -k "not integration")
python tools\check_names.py  # гейт «нет латиницы вместо русских имён»
cd src\shop\web\miniapp
npm.cmd install ; npm.cmd run typecheck ; npm.cmd run build
```

Проверка экранов без авторизации: `python tools\dev_stub_server.py` поднимает
собранный бандл с заглушками API на `http://127.0.0.1:8791/app/` (удобно для
админки и карточки товара).

С ноутбука в РФ доступ к api.telegram.org может резаться провайдером —
для локальной разработки используется SOCKS5-туннель (`127.0.0.1:1080`).
К MAX нужен сертификат НУЦ Минцифры (включён в проект) и, при необходимости,
`TLS_MAX_VERSION=1.2`. На Amvera оба ограничивающих фактора отсутствуют.

## Статус

Магазин работает на проде (Amvera): каталог, корзина, заказы, админка,
фасовки, медиа (фото/видео), отчёт по остаткам, промо. Идёт оптимизация
скорости и UX. Живое состояние — в [ARCHITECTURE.md](ARCHITECTURE.md),
история решений — там же в разделе «Журнал архитектурных решений».
