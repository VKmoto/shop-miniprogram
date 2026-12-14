# Архитектура приложения

> **Живой документ.** Описывает текущее состояние архитектуры. Обновлять при каждом значимом изменении кода (новая таблица, новый эндпоинт, новый сервис, смена слоя). Начальная версия описывает спроектированную, но ещё не реализованную архитектуру — разделы отмечены статусом.
>
> Статусы раздела: 🔵 спроектировано · 🟡 в работе · 🟢 реализовано · ⚪ отложено.

Последнее обновление: 2026-12-04 (реализованы backend-слои: API, домен, БД, адаптеры,
бот-слой, HTTP /api/*, медиа-конвейер; мини-апп React написан; фоновые сервисы — в работе).

---

## 1. Общая схема

```
              ┌──────────────────────┐        ┌──────────────────────┐
   Покупатель │   Telegram-клиент    │        │     MAX-клиент       │
              │  (бот + мини-апп)    │        │  (бот + мини-апп)    │
              └──────────┬───────────┘        └──────────┬───────────┘
                         │ webhook/polling               │ webhook
                         │                               │
   Владелец  ────────────┘   (тот же мини-апп, роль     │
                            по Owner ID)                 │
                         ▼                               ▼
   ┌─────────────────────────────────────────────────────────────────┐
   │                        Бэкенд (aiohttp, Amvera)                   │
   │                                                                    │
   │  /webhooks/telegram   /webhooks/max   /media/{id}   /legal/*       │
   │  /api/owner/*  /api/orders  /api/catalog  /api/cart  /api/media    │
   │                                                                    │
   │  ┌────────────┐  ┌─────────────┐  ┌──────────────────────────┐    │
   │  │ handlers   │→ │ domain      │→ │ db (SQLAlchemy async)    │    │
   │  │ (сценарии) │  │ (статусы,   │  │  + Alembic migrations    │    │
   │  └─────┬──────┘  │  корзина)   │  └───────────┬──────────────┘    │
   │        │         └─────────────┘              │                    │
   │        ▼                                       ▼                    │
   │  ┌────────────────────────┐            ┌───────────────┐            │
   │  │ messengers (адаптеры)  │            │  PostgreSQL   │            │
   │  │  TelegramAdapter       │            │  (аддон CNPG) │            │
   │  │  MaxAdapter            │            └───────────────┘            │
   │  └───────────┬────────────┘                                         │
   │              │                                                      │
   │  ┌───────────┴───────────┐   ┌────────────────────────────────┐    │
   │  │ services (фон):        │   │ web/miniapp (React, статика)   │    │
   │  │ scheduler/notify/...   │   │  отдаётся тем же aiohttp       │    │
   │  └────────────────────────┘   └────────────────────────────────┘    │
   └─────────────────────────────────────────────────────────────────┘
                         │                               │
                         ▼                               ▼
                ┌─────────────────┐            ┌─────────────────┐
                │  Telegram Bot   │            │   MAX Bot API   │
                │  API (aiogram)  │            │ platform-api2   │
                └─────────────────┘            └─────────────────┘
```

Один контейнер на Amvera: вебхук-сервер aiohttp + aiogram + APScheduler + раздача статики мини-аппа. Postgres — отдельный аддон.

**Статус: 🟡** (бэкенд-слои реализованы и покрыты тестами; остаются раздача статики `/app`, юридические `/legal/*`, промо и деплой — Этапы 6–11 в [PLAN.md](PLAN.md)).

---

## 2. Слои

| Слой | Каталог | Ответственность | Зависимости | Статус |
|---|---|---|---|---|
| API/транспорт | `src/shop/api/` | aiohttp-роуты: вебхуки, `/api/*`, `/media`; диспетчер апдейтов; JSON-сериализация | handlers, services, db, bot | 🟢 |
| Сценарии HTTP | `src/shop/api/handlers.py` | пользовательские сценарии (каталог, корзина, заказ, админка) поверх репозиториев/сервисов | domain, services, db, media | 🟢 |
| Сценарии бота | `src/shop/bot/` | приветствие-витрина, «мои заказы», кнопки одобрения владелице, уведомление о заказе | domain, services, messengers | 🟢 |
| Домен | `src/shop/domain/` | чистые правила: статус-машина, корзина, расчёт сумм, валидация | без внешних | 🟢 |
| Мессенджеры | `src/shop/messengers/` | абстракция двух мессенджеров (base + telegram/max + max_client) | Telegram SDK / aiohttp→MAX | 🟢 |
| Данные | `src/shop/db/` | модели SQLAlchemy, сессия/Database, репозитории (catalog/account/cart/media) | asyncpg | 🟢 |
| Сервисы | `src/shop/services/orders.py` | сценарии заказов поверх репозиториев: checkout, статус-машина, ручной заказ | db, domain | 🟢 |
| Медиа | `src/shop/media/` | загрузка в мессенджер, валидация по сигнатурам, прокси `/media/{id}`, self-heal | db, messengers | 🟢 |
| Фоновые задачи | `src/shop/jobs/` | напоминания, очистка истории, webhook-watchdog, APScheduler-сборка | db, bot, messengers | 🟡 (в работе) |
| Мини-апп | `src/shop/web/miniapp/` | React SPA (покупатель + владелец), hash-роутер, экраны; ленивые чанки админки + `ChunkGuard` | `/api/*` | 🟢 |
| Каркас (kit) | `src/shop/kit/` | worker-пул, FSM, rate-limiter, валидация initData, TLS-НУЦ, money, timefmt, validation, search_parser, audit, i18n (`kit/i18n.py` + словари `src/shop/i18n/<locale>.json`) | config | 🟢 перенесён из референса |

Точка входа: корневая `main.py` (Amvera) → `shop.main.create_app()`; локально
`python -m shop.main` (с PYTHONPATH=src). Health-check `GET /` = `ok`. CI: pytest + `tools/check_names.py`.

Принцип зависимостей направлен вниз: domain не знает о мессенджерах и БД, messengers не знают о домене.

---

## 3. Слой адаптеров мессенджеров (ключевой) 🟢

Цель: домен и сценарии пишутся один раз, платформа — деталь.
Реализовано в `messengers/base.py` (контракт + `ButtonSpec` + `validate_rows` +
`NormalizedUpdate` + `MediaRef`), `messengers/max.py` (`MaxAdapter` поверх
перенесённого `max_client.py`), `messengers/telegram.py` (`TelegramAdapter` на aiogram 3,
SOCKS5 через `TELEGRAM_PROXY`).

```python
class MessengerAdapter(Protocol):
    async def send_text(chat_id, text, buttons=None) -> msg_id
    async def edit_text(chat_id, message_id, text, buttons=None) -> bool
    async def send_media(chat_id, media: MediaRef, caption, buttons=None) -> msg_id
    async def upload_media(data, filename, kind, owner_chat_id) -> MediaRef
    async def answer_callback(callback_id, text=None, notification=None, buttons=None) -> bool
    async def pin(chat_id, message_id) -> bool
    async def unpin(chat_id) -> bool
    def normalize_update(raw: dict) -> NormalizedUpdate | None
    async def register_webhook(url, secret) -> bool
    async def delete_webhook() -> bool
    async def get_me() -> (id, username)
    def profile_link(username) -> str
```

- `ButtonSpec{kind, text, payload, url, app_path}`, `kind ∈ {callback, link, web_app, request_contact}`.
  Маппинг: `web_app` → TG `web_app.url` / MAX `open_app{bot,bot_id,link}`;
  `callback` → TG `callback_data` (JSON ≤64 байт, проверка в `callback_data()`) /
  MAX `callback` (payload — JSON-строка).
- `validate_rows` — лимиты MAX (≤30 рядов, ≤7 кнопок в ряду, ≤3 «интерактивных»)
  проверяются для ОБОИХ мессенджеров: TG-кнопки тоже проходят (двойная защита).
- Входящие нормализуются в `NormalizedUpdate` — обработчик вебхува не знает сырых
  форматов ни TG, ни MAX. Личный диалог MAX — маршрут `u:<user_id>`.
- Различия платформ (лимиты клавиатур, «message or notification required» в
  answer_callback MAX, «пересылка сбрасывает кнопки» в MAX, «message is not
  modified» в TG edit) инкапсулированы в адаптерах.

---

## 4. Модель данных (PostgreSQL) 🟢 (модели + Alembic 0001 + репозитории готовы)

Обозначения: PK — первичный ключ, FK — внешний ключ. Полные поля — в [SPEC.md](SPEC.md) §2.

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `platform_accounts` | аккаунт в мессенджере | PK id; UNIQUE(platform, external_id); username, phone, profile_link, contact_shared |
| `people` | человек (агрегат аккаунтов) | PK id; is_owner |
| `categories` | дерево категорий | PK id; parent_id→self; name, emoji, sort_order, is_active |
| `products` | товар | PK id; category_id→categories; title, price NUMERIC(12,2), stock?, is_active, position |
| `product_media` | медиа карточки (в мессенджерах) | PK id; product_id→products; kind(photo/video), sort_order, tg_file_id, tg_file_unique_id, max_token, is_broken |
| `orders` | заказ | PK id; number; person_id?/account_id?; platform?, source, status; customer_name/phone; delivery JSONB; total; checkout_token UNIQUE; last_activity_at |
| `order_items` | позиции | PK id; order_id→orders; product_id; title_snap, price_snap, qty |
| `order_status_history` | журнал переходов | PK id; order_id; from_status, to_status, actor, note, created_at |
| `order_items_checklist` | чек-лист сборки | PK id; order_item_id; done, done_at |
| `carts` / `cart_items` | корзина | account-scoped |
| `payment_details` | реквизиты оплаты | label, value, sort_order, is_active |
| `settings` | настройки | key, value JSONB (N_days, retention…) |
| `contact_grants` | согласия на контакт | account_id, granted_at |
| `order_contacts` | история открытия контактов | order_id, channel, value, opened_at |
| `promo_messages` | промо-материалы | текст, обложка, коды атрибуции, список целей MAX |
| `miniapp_attempts` | идемпотентность сабмитов | key, order_id, expires_at (резерв без Redis) |

Миграции — **Alembic** (в референсе были ALTER-on-startup — не берём).

---

## 5. Статус-машина заказа 🟢

```
new → approved → assembling → shipped → completed
  ↘ (любой активный) → cancelled
```
- Переходы валидируются в **единой точке** `domain/orders.py` (паттерн claim→act→rollback из `publishing.py` референса), каждый переход пишется в `order_status_history`, все идемпотентны (защита от двойного нажатия).
- Смена статуса покупателю недоступна; только владелец (+ авто `cancelled` по таймауту, если выбрано удаление).

---

## 6. Медиа-конвейер 🟢 (`src/shop/media/`)

```
Владелица (мини-апп) → POST /api/owner/products/{id}/media?kind=photo|video
   ≤8 МБ  — одним multipart-запросом;
   >8 МБ  — кусками по 2 МБ: /api/owner/uploads/{start,chunk,finish,cancel}
            (сборка в памяти процесса, НА ДИСК НЕ ПИШЕМ; входной прокси
             Амверы режет тело на 8–12 МБ, отсюда дробление)
   → validate_photo/video (сигнатуры байт + размер)
   ├─ Telegram: sendPhoto/sendVideo  → tg_file_id (+ thumbnail → постер видео)
   └─ MAX:      upload_image/upload_video + сообщение-носитель
                → max_token + messenger_mid (+ thumbnail из /videos → постер)
   → строки product_media: сама медиа + отдельная строка-постер видео
     (is_poster=true, poster_for_id=…; в галерею не попадает, но даёт
      первый кадр в каталоге, карточке и админке)

Показ:
   мини-апп → GET /media/{id}:
       plan_source(media, platform) → режим выгрузки
       ├─ tg_file   → LazyTGDownload → байты + Cache-Control + in-memory кэш (300 с)
       ├─ max_token, фото  → 302 на свежую ссылку MAX (ссылка кэшируется ~90 с)
       └─ max_token, видео → ПОТОК байтов с нашего сервера + Range (206),
                             Cache-Control: immutable

Почему видео не редиректом: CDN MAX (`maxvd*.okcdn.ru`) отдаёт файл только
небраузерным клиентам — с браузерным User-Agent приходит 400 (тело `10`).
Поэтому 302 в вебвью не проигрывается в принципе; байты идут через наш прокси.
Отдаём потоком (aiohttp StreamResponse, чанки по 64 КБ), Range пробрасывается —
плеер стартует, не дожидаясь полной загрузки ролика на сервер.

Постеры видео: мессенджер сам делает первый кадр (Telegram thumbnail, MAX
`thumbnail` в GET /videos). Кадр хранится отдельной строкой-фото и привязан к
видео; без него в списках был чёрный прямоугольник и мелькал интерфейс плеера.
Старым видео постеры досоздаются фоновой задачей при старте приложения.

Self-heal: getFile не дал файл / битый token → mark_broken(is_broken=true) →
serialize скрывает; для MAX — восстановление сообщения-носителя (mid) и
видео-токена по сообщению.
Лимиты: фото ≤10 МБ, видео ≤50 МБ (MP4 по ftyp-бренду); входной прокси Амверы —
8 МБ за запрос, поэтому крупные файлы идут кусками (см. `media/chunked.py`).
```

---

## 6a. Каталог, кэши и скорость 🟢

```
GET /api/catalog?limit=12&offset=0&q=мёд&category_id=3
   → товары порцией + total/has_more; категории приходят только с offset=0

Мини-апп: первый экран (12 карточек) → следующие порции по IntersectionObserver
(за 600 px до конца). Поиск и раздел считаются НА СЕРВЕРЕ, иначе находились бы
только уже загруженные карточки.

Кэши:
   сервер (память процесса): каталог 45 с, список заказов владелицы 15 с;
       сбрасываются на любую запись (POST/PATCH/DELETE — по middleware);
   клиент (lib/api.ts): списки 5–20 с, повторный вход рисуется сразу;
   статика: assets с хэшем в имени → Cache-Control: immutable, max-age=1 год,
       gzip на лету (JS ~490 КБ → ~140 КБ); шапка — WebP ~130 КБ вместо 566 КБ.

Запросы, которые раньше тормозили:
   список заказов тянул историю и чек-листы каждого заказа (теперь 2 запроса:
       заказы + агрегат чек-листов);
   каталог делал по 2 запроса на товар (N+1) — теперь selectinload, 3 запроса;
   поиск — `title ILIKE` без индекса, добавлен GIN pg_trgm (миграция 0012).

Видео и переходы между экранами: ролики держат соединения браузера (HTTP/1.1 —
6 на хост). При навигации все `<video>` ставятся на паузу (router.navigate),
иначе новый экран ждал в очереди десятками секунд. Полную предзагрузку видео в
каталоге НЕ делаем: она выкачивала десятки мегабайт и всё замедляла.
```

---

## 6b. Локализация 🟢

Один словарь на весь проект: `src/shop/i18n/ru.json` (плоский `ключ → шаблон`),
подстановки `{0}`/`{name}`.

- бэкенд: `shop/kit/i18n.py` — `t()`, `status_label()`, `days_unit()`; словари
  `i18n/<locale>.json`, локаль из `config.LOCALE`;
- мини-апп: `web/miniapp/src/lib/i18n.ts` — `t()` читает ТОТ ЖЕ файл
  (`../../../../i18n/ru.json`), ключи интерфейса начинаются с `app.`;
- текстов в коде нет: `tests/test_frontend_i18n.py` падает, если в `.tsx`
  встретилась кириллица (комментарии игнорируются) или используется ключ,
  которого нет в словаре;
- `en.json` пока покрывает только серверные ключи (интерфейс одноязычный) —
  это зафиксировано в тесте паритета локалей.

---

## 7. Авторизация мини-аппа 🟢

Обе платформы подписывают initData одинаково:
```
secret_key = HMAC_SHA256("WebAppData", BOT_TOKEN)
hash       = HEX(HMAC_SHA256(secret_key, sorted "k=v" joined "\n"))   # без hash, auth_date ≤ 1ч
```
- Мини-апп → `X-Init-Data`; бэкенд проверяет токеном **своей** платформы (`utils/miniapp.py` из референса).
- Роль: id из провалидированных initData == `*_OWNER_ID` → владелец, иначе покупатель.
- Мутации — с `attempt_id` (идемпотентность; Redis→Postgres→память).
- `requestContact`/`request_contact` — телефон для доставки и прямого контакта.

---

## 8. HTTP-эндпоинты 🟢 (кроме /app)

| Метод/путь | Кто | Что | Статус |
|---|---|---|---|
| `POST /webhooks/telegram` | TG | апдейты (секрет `X-Telegram-Bot-Api-Secret-Token`; обработка в пуле воркеров) | 🟢 |
| `POST /webhooks/max` | MAX | апдейты (заголовок `X-Max-Bot-Api-Secret`) | 🟢 |
| `GET /` | health | `ok` (проверка, что контейнер поднялся) | 🟢 |
| `GET /media/{id}` | мини-апп | прокси медиа: TG-байты с кэшем; MAX-фото — 302 на свежую ссылку (кэш ~90 с); MAX-видео — поток байтов с Range | 🟢 |
| `GET /api/me` | все | роль/имя/согласие по X-Init-Data | 🟢 |
| `GET /api/catalog`, `/api/product/{id}` | покупатель | каталог (X-Init-Data) | 🟢 |
| `POST /api/cart/*` | покупатель | корзина | 🟢 |
| `POST /api/orders/checkout` | покупатель | создать заказ (attempt_id идемпотентно) + уведомить владелицу | 🟢 |
| `GET /api/orders/mine`, `/api/orders/{n}/timeline`, `POST /api/orders/{n}/consent-contact` | покупатель | свои заказы, таймлайн, согласие на контакт | 🟢 |
| `GET /api/owner/*` | владелец | статистика, заказы, товары, реквизиты, настройки | 🟢 |
| `POST /api/owner/products/*`, `PATCH/DELETE` | владелец | CRUD товара | 🟢 |
| `POST /api/owner/products/{id}/media`, `DELETE /api/owner/media/{id}` | владелец | загрузка/удаление медиа | 🟢 |
| `POST /api/owner/orders/manual` | владелец | ручной заказ | 🟢 |
| `POST /api/owner/orders/{n}/status|tracking|checklist/{id}` | владелец | статус-машина, трек, чек-лист | 🟢 |
| `GET/POST /api/owner/promo`, `PATCH/DELETE /api/owner/promo/{id}` | владелец | CRUD промо-сообщений (текст+обложка+кнопка «Открыть магазин») | 🟢 |
| `POST /api/owner/promo/{id}/send-me` | владелец | отправить промо себе в бота (TG — перешлёт сама) | 🟢 |
| `POST /api/owner/promo/{id}/publish` | владелец | пост+pin промо в явный список MAX-чатов | 🟢 |
| `PUT /api/owner/promo/{id}/targets` | владелец | задать список MAX-чатов для постинга | 🟢 |
| `GET /legal`, `/legal/{doc}` | все | юридические документы (белый список) | 🔵 |
| `GET /app/*` | все | статика мини-аппа (React SPA из `web/miniapp/dist`, коммитится в repo; сборка — GitHub Actions `build.yml`) | 🟢 |

**Атрибуция источника (промо).** Deep-link кнопки «Открыть магазин» несёт
`startapp=promo_<код>`; он приходит в подписанном `initData.start_param`. Бэкенд
в `checkout` резолвит его через `services.promo.resolve_promo_source_from_db`
(только АКТИВНЫЙ код) в `Order.source`; иначе `source="miniapp"`. Front `start_param`
НЕ передаёт — атрибут нельзя подделать (поле входит в HMAC-подпись initData).

---

## 8a. Доставка 🔵 (v1) / ⚪ (коннектор v1.5)

Исследование 2026-12-04 ([docs/DELIVERY.md](docs/DELIVERY.md)): публичных API-тарификаторов
нет ни у кого (СДЭК/Почта/Яндекс — авторизация договорного клиента).

- **v1:** варианты доставки и матрица «≈250–450 ₽» редактируются владелицей
  (`settings.delivery_options`), выбор на оформлении → `orders.delivery` JSONB;
  виджет ПВЗ СДЭК (`widget.cdek.ru`, открыт) на фронте; трек-номер — поле
  `delivery.tracking`, пишет владелица при переходе в `shipped`, покупатель видит
  в мини-аппе + ссылка отслеживания службы.
- **v1.5:** `services/delivery.py::DeliveryProvider { get_rates, create_order }`;
  реализации `manual` (v1) / `cdek` / `pochta` по env `DELIVERY_PROVIDER` после договора.

---

## 9. Фоновые сервисы 🟢 (`src/shop/jobs/`)

APScheduler `AsyncIOScheduler` in-process (`build_scheduler`/`setup_jobs`, запуск — в `main()` внутри `on_startup`). Каждый job обёрнут в `_guard`: фоновая ошибка логируется и НЕ роняет планировщик; `coalesce`/`max_instances=1`. Job'ы живут в главном loop aiohttp → работают с `database.session()` (NullPool) и шлют владелице только через `dispatcher.submit_notify` (loop воркера).

- `reminder.py::run_reminders` — интервал `reminder_min` (по умолчанию 60 мин): заказы `REMINDER_STATUSES` (approved) с `last_activity_at` старше `N_DAYS_REMINDER` → владелице напоминание с кнопками «🗑 Удалить»/«✉️ Написать покупателю» (+ ссылка на профиль покупателя). Чистые `build_reminder_text`/`build_reminder_buttons` (payload `job_del`/`job_msg`). Обработчики нажатий — в `bot/owner_handlers.py` (`job_del`→`cancelled` через `change_status`; `job_msg`→показать контакты покупателя, только владелице).
- `cleanup.py::run_cleanup` — интервал `cleanup_min` (720 мин): удаляет только финальные (`completed`/`cancelled`) заказы старше `RETENTION_DAYS`; незавершённые не трогает. ORM-каскад вычищает items→checklist и history.
- `watchdog.py::check_webhooks` — интервал `watchdog_min` (15 мин): для включённых платформ `get_me` + идемпотентный `register_webhook(WEBHOOK_URL, WEBHOOK_SECRET)` (MAX снимает подписку после серии неудач). Адаптеры инъектируются — тесты без сети.

Параметры (`N_DAYS_REMINDER`, `RETENTION_DAYS`, `TIMEZONE`) — из `config`; `reminder_min/cleanup_min/watchdog_min` — аргументы `setup_jobs`.

---

## 10. Отказоустойчивость (перенос из референса) 🔵

- Вебхук отвечает 200 мгновенно, апдейт — в очередь пула воркеров (`worker.py`).
- `DBUnavailable` cooldown 15 с: БД легла → одна плашка вместо «телепорта» экранов.
- Redis→память для FSM/rate-limit/attempts.
- rate-limiter (учёт лимитов MAX: ≤2 сообщ./сек в один чат, 30 rps на API).
- TLS НУЦ + `TLS_MAX_VERSION=1.2` для MAX с ноутбука (на Amvera не нужен).

---

## 11. Деплой 🔵

Amvera: контейнер (python/pip 3.12, run `main.py`, containerPort 80), HTTPS из коробки. Postgres-аддон CNPG — **полный DSN** (не голое имя хоста). Env-переменные — в панели Amvera. `.env` не коммитится.

---

## 12. Тестирование и качество 🟡

pytest: статус-машина, корзина, адаптеры/вебхуки на моках, initData, заказы/checkout/таймлайн, репозитории медиа, медиа-валидация/прокси/upload, чанковая загрузка, варианты/фасовки, отчёты по остаткам, заголовочное фото, i18n (бэкенд + единый словарь интерфейса), страж кодировки и сборки чанков админки; интеграционные (корзина→заказ, идемпотентность, статус-машина, пагинация каталога) — против реальной Postgres в CI (service `postgres:16`, `TEST_DATABASE_URL`), без БД скипаются. CI GitHub Actions: `pytest` + `tools/check_names.py`; отдельный job `build-miniapp` — `tsc --noEmit`, `vite build`, коммит `dist/`. Текущий прогон: 387 unit + 28 integration-skip.

---

## 13. Журнал архитектурных решений (ADR-подобный)

| Дата | Решение | Почему |
|---|---|---|
| 2026-12-04 | Postgres вместо SQLite | эфемерная ФС Amvera теряет файл; нужен pg_trgm/транзакции |
| 2026-12-04 | Слой адаптеров поверх TG/MAX | в референсе MAX во всех хендлерах — не переиспользуется |
| 2026-12-04 | SQLAlchemy+Alembic вместо сырого SQL/ALTER-on-start | статус-машина и оплаты требуют транзакций и честных миграций |
| 2026-12-04 | Прямой контакт вместо чата-через-бота | требование владельца; референс тоже отказался от relay |
| 2026-12-04 | Промо: ручное; TG — пересылка (кнопки сохраняются), MAX — пост ботом в список | MAX сбрасывает кнопки при пересылке |
| 2026-12-04 | Медиа в мессенджерах, фото через серверный прокси | требование «не в нашей базе»; ссылки MAX протухают |
| 2026-12-04 | Каркас в `shop/kit/` (worker/fsm/rate-limit/initData/TLS) скопирован из референса, а не переписан | модули не зависят от домена, проверены боями; переписывание = риск регрессий |
| 2026-12-04 | Корневая `main.py` — тонкий бутстрап sys.path → `shop.main` | Amvera запускает scriptName из корня; PYTHONPATH в панели не настраивается |
| 2026-12-04 | Перенос файлов — только побайтово/Python-скриптом | PowerShell 5.1 при Set-Content портит UTF-8 кириллицы (обнаружено на Этапе 0) |
| 2026-12-04 | Alembic 0001_init строит схему из метаданных (create_all) | до первого продакшн-запуска честнее ручного переписывания 17 таблиц; дальше — только инкрементальные ревизии |
| 2026-12-04 | Деньги — Numeric(12,2)+Decimal, никогда float | копейки сходятся при любой последовательности (тест на 0.1+0.2) |
| 2026-12-04 | Доставка v1 без API: варианты+матрица «≈» в настройках, трек-номер в заказе, виджет widget.cdek.ru | публичных тарификаторов-API нет ни у кого — все за OAuth договорного клиента (docs/DELIVERY.md) |
| 2026-12-04 | Дизайн-контракт: ОДНА дизайн-система на оба мини-аппа, токены наследуются из темы хоста (TG themeParams / max-front-app), системный шрифт вместо Google Fonts, Phosphor без эмодзи | магазин в webview должен выглядеть родным экраном мессенджера; два UI-кита/палитры = путаница и вес; плагин ui-ux-pro-max советовал разные палитры — это ошибка принятия за два продукта (docs/DESIGN.md) |
| 2026-12-04 | Cooldown БД: сессию роняем на DBUnavailable по транзитным ошибкам, включая «сырой» OSError/ConnectionRefusedError от asyncpg (а не только обёртки SQLAlchemy); rollback защищён try/except | при отказе соединения asyncpg бросает OSError ДО обёртки SQLAlchemy — без этого cooldown не включался, а мёртвый rollback затмевал истинную ошибку (поймано тестом) |
| 2026-12-04 | Интеграционные тесты слоя данных против реальной Postgres в CI (service-контейнер postgres:16, TEST_DATABASE_URL); без БД скипаются | корзина→заказ, снапшоты цен, идемпотентность сабмита, статус-машина на реальных строках — то, что на моках не проверить; не хотим ловить это прогоном на проде |
| 2026-12-04 | HTTP-слой /api/* поверх сервисов; роль и платформа — перебором HMAC-подписи initData по включённым токенам (алгоритм TG==MAX), без отдельного заголовка платформы | фронт шлёт только X-Init-Data; перебор по 1–2 токенам дёшев и исключает подстановку чужой роли/платформы |
| 2026-12-04 | БД-движок на `NullPool` (соединение открывается в текущем loop и закрывается по окончании операции) | бот-хендлеры исполняются в пуле потоков `UpdateWorkers` (у каждого свой event loop), а мини-апп — в главном; asyncpg-соединение привязано к loop создания, обычный пул передавал бы его между loop'ами → скрытые зависания; при нашем трафике цена нового TCP-хендшейка незначима |
| 2026-12-04 | `Dispatcher.submit_notify(platform, fn)` — односторонняя отправка в loop воркера; `notify_owner` из HTTP-checkout планирует `fn(api)` в очередь платформы | адаптер (aiohttp-сессия) привязан к loop воркера; слать владелице прямо из HTTP-мейн-лупа нельзя; очередь даёт и бэкпрессер; сбой уведомления логируется и НЕ ломает покупку |
| 2026-12-04 | Бот-слой (`src/shop/bot`): чистые builders текста/кнопок отделены от отправки; роль — только по `upd.is_owner` | builders тестируются без сети/БД; кнопка «Одобрить» не двигает статус чужой рукой; payload кнопок компактный (ключи `a`/`n`) чтобы TG `callback_data` ≤ 64 байт |
| 2026-12-04 | contact_shared правим на объекте, загруженном В ТЕКУЩЕЙ сессии (session.get), а не на detached account из другой сессии | мутация detached-объекта молча не попадала в БД; интеграционный тест перечитыванием это вскрыл (поймано CI) |
| 2026-12-04 | Номер заказа содержит «#», поэтому в URL он всегда кодируется (encodeURIComponent на фронте, quote в тестах) | сырой «#» обрезает путь до якоря → 404; фронт уже кодировал, тесты нет — рассинхрон поймал CI |
| 2026-12-04 | Клиенты медиа-прокси ленивы (`LazyTGDownload`/ленивый `MaxAPI` в `on_startup`), а не создаются в `create_app` | конструктор aiogram `Bot` валидирует токен: в тестах (test-token) и на стенде без TG он фиктивный → падение на старте приложения недопустимо; при первом запросе медиа клиент поднимается в главном loop |
| 2026-12-04 | `MediaDeps` хранится в `app` под `AppKey`, а `_deps_from_app` ищет его по типу (не по строковому ключу) | aiohttp `Application.get("строка")` бросает `TypeError` рядом с AppKey-ключами; поиск по `isinstance` устойчив к обоим способам доступа |
| 2026-12-04 | Фоновые job'ы (APScheduler) стартуют в `main()` через `on_startup`, а НЕ в `create_app`; очистка — `on_shutdown.insert(0)` (планировщик гасится раньше диспетчера/БД) | `create_app` вызывается тестами с `TestClient` — запуск watchdog в `create_app` дёргал бы сеть из тестов; порядок shutdown гарантирует, что job не обратится к уже остановленным воркерам/движку |
| 2026-12-04 | `dispatcher.stop()` синхронный (джойнит потоки `UpdateWorkers`) — в `on_shutdown` вызывается без `await` | ранний `await dispatcher.stop()` давал `TypeError: NoneType can't be used in 'await'` (stop ничего не возвращает) — сломал 7 webhook-тестов, поймано локальным прогоном |
| 2026-12-04 | Промо-роуты регистрируются отдельным `setup_promo_routes(app)` в `create_app`, `handlers.py` не тронут; промо-CRUD в `promo_repo`, сборка/отправка в `services.promo` | изоляция Этапа 8 от основного API-слоя (тонкий слой, бизнес-логика вне handlers); unit-тесты промо собирают свой `web.Application` и не зависят от подключения в main |
| 2026-12-04 | Атрибуция промо: `start_param` читается из подписанного initData на сервере (`_verify_init_data` возвращает 5-й элемент, `Authed.start_param`), резолвится `resolve_promo_source_from_db` в `Order.source`; фронт его НЕ шлёт | deep-link-код не должен приходить недоверенным из тела запроса (его можно подделать); в initData `start_param` входит в HMAC — фальшь отсекается подписью; резолв только АКТИВНОГО промо не даёт «приписать» заказ мёртвой рассылке из кэша клиента |
| 2026-12-04 | Локализация — свой лёгкий механизм `kit/i18n.py` (плоский JSON `i18n/<locale>.json` + `str.format`), а не gettext/babel; `STATUS_LABELS` удалён, лейблы статусов резолвятся в момент вызова (`status_label()`); локаль из env (`config.LOCALE`→`set_locale` в `create_app`) | gettext тащит компиляцию .po и лишние зависимости при одном языке; формат-плейсхолдеры дают «переключил локаль — тексты поменялись, код не тронут» (DoD Этапа 10); отсутствие ключа → сам ключ, не падение; `en.json` — задел, наборы ключей сверяются тестом |
| 2026-12-05 | Видео-лимит 20→50 МБ (`MAX_VIDEO_BYTES`); потолок multipart-тела `client_max_size=MAX_REQUEST_BODY_BYTES` в `create_app` | Раньше 20 МБ обосновывали «узким горлом getFile TG ≤20 МБ» — это была ошибка оценки: `getFile` режет только скачивание байт, а видео в мини-аппе НЕ идёт через getFile (сейчас оно отдаётся потоком байтов с нашего сервера), поэтому к видео тот лимит неприменим. Реальный потолок — приём `send_video` Bot API = 50 МБ (MAX тоже ≤50). Без явного `client_max_size` aiohttp обрезал бы тело на 1 МиБ раньше валидатора |
| 2026-12-05 | Фото в чате: байты транзитом в мессенджер, в `order_messages` — только `photo_tg_file_id`/`photo_max_token`; отдача `GET /api/chat/photo/{id}` по HMAC-подписи `id+платформа`, а не по initData | Решили «максимум мини-аппа»: фото шлётся из чата мини-аппа, а не через бота. Хранить байты нельзя (требование «медиа не в нашей базе»). Но id сообщений — последовательные BigInteger, а `<img>` не шлёт X-Init-Data: открытая отдача по id дала бы перебор чужих фото. Подпись (kit/signed_url) привязывает ссылку к id+платформе — без секрета не подделать и не подобрать; логика выгрузки переиспользует plan_source/fetch_tg/fetch_max |
| 2026-12-11 | MAX-видео отдаём **потоком** с нашего сервера (StreamResponse + Range), а не 302 на CDN | CDN MAX (`maxvd*.okcdn.ru`) отдаёт файл только небраузерным клиентам: тот же URL без UA → 200 `video/mp4`, с браузерным UA → 400 (тело `10`), с `Origin` → 400 (тело `16`). 302 в вебвью не проигрывается в принципе. Поток отдаёт первые байты сразу — плеер стартует без ожидания полной загрузки; Range поддержан (проверено: `readyState=3`, перемотка работает) |
| 2026-12-11 | Постеры видео отдельной строкой-фото (`is_poster`, `poster_for_id`) | Без первого кадра в списках был чёрный прямоугольник и мелькал интерфейс плеера. Мессенджер сам делает кадр (Telegram thumbnail, MAX `thumbnail` из `/videos`) — храним как обычное фото, но в галерею не пускаем; старым видео постеры досоздаёт фоновая задача при старте |
| 2026-12-11 | Каталог — порциями по 12 (offset/limit), поиск и раздел на сервере; кэши каталога 45 с и заказов 15 с | Грузить весь каталог одним ответом на телефоне дорого: ждали все карточки и все медиа. Порции + IntersectionObserver дают быстрый первый экран. Серверный поиск нужен, чтобы находить товар, который ещё не загружен. Кэш сбрасывается на любую запись (middleware), поэтому данные не устаревают после сохранения |
| 2026-12-11 | Тексты мини-аппа — в общий словарь `src/shop/i18n/ru.json` (ключи `app.*`), доступ через `lib/i18n.ts` | Раньше словарь был только у бэкенда, а интерфейс держал текст в TSX: правка формулировки требовала правок кода, а PowerShell-правка файлов однажды превратила кириллицу в кракозябры. Один файл + тесты (нет кириллицы в коде, все ключи существуют, нет кракозябр в исходниках и бандле) закрывают оба класса ошибок |
| 2026-12-11 | Загрузка медиа: ≤8 МБ одним запросом, больше — кусками по 2 МБ в память процесса | Входной прокси Амверы режет тело на 8–12 МБ (проверено: 8 проходит, 12 → 413). Диск не используем (эфемерная ФС), поэтому собираем куски в RAM и отдаём в мессенджер одним файлом |
| 2026-12-11 | Ленивые чанки админки + `ChunkGuard` (автоперезагрузка при ошибке загрузки чанка) | Ленивые экраны уменьшают первый бандл (~490 КБ → 140 КБ gzip), но после деплоя браузер может помнить старый чанк, который импортирует уже удалённый entry: админка открывалась в пустой экран. `ChunkGuard` ловит такую ошибку, один раз перезагружает страницу с обходом кэша и показывает понятное сообщение, если не помогло |
| 2026-12-14 | Удаление заказа (`DELETE /api/owner/orders/{number}`) на любой стадии + каскады БД; создание товара сразу открывает его редактор | Удаление нужно владелице для ошибочных заказов; `order_items`, история, чек-лист и чат удаляются каскадами, статистика считается запросами по `orders` и пересчитывается сама. Создание товара вело только к закрытию окна — медиа и фасовки приходилось добавлять после повторного поиска товара; теперь после «Создать» открывается полный редактор, где доступно всё то же, что и при редактировании |

---

### Как обновлять этот файл
При добавлении таблицы — строку в §4. Нового эндпоинта — в §8. Нового фона — в §9. Смены подхода — запись в §13 с датой и причиной. Менять «Последнее обновление» в шапке.
