# Shop mini-app (Telegram / MAX)

Одностраничное мини-приложение здорового магазина (мёд, травы, пастила, шоколад) для
Telegram Mini Apps и MAX Front Apps. Стек: Vite 8 · React 19 · TypeScript · Tailwind 4 ·
`@telegram-apps/sdk` · Phosphor icons · TanStack Virtual.

## Команды

```bash
npm run dev        # dev-сервер (proxy /api и /media → http://localhost:8123)
npm run build      # прод-сборка в dist/ (base './')
npm run preview    # предпросмотр сборки
npm run typecheck  # tsc --noEmit
```

## Мок-сервер (без бэкенда)

Запуск с моками (MSW) — `VITE_MOCK=1`:

```bash
VITE_MOCK=1 npm run dev
```

Открывает моки из `src/mocks/handlers.ts` с образцами товаров (Мёд гречишный,
Травяной чай, Пастила яблочная, Шоколад горький). Формат ответов совпадает с REST-контрактом.

- `?role=buyer` — переключает `/api/me` в роль покупателя (по умолчанию владелец,
  чтобы сразу были доступны админ-экраны).
- Медиа-заглушки отдаются по `/media/:id?emoji=…`.

MSW требует сервис-воркер-файл `public/mockServiceWorker.js`. Сгенерируйте его один раз
после `npm install`:

```bash
npx msw init public --save
```

## Хост (Telegram / MAX)

Адаптер `src/lib/host.ts` определяет окружение при старте:
`window.Telegram?.WebApp` → Telegram, иначе `window.WebApp` (MAX Bridge) → MAX,
иначе — dev-fallback. `initData` читается из SDK, иначе из `?initData=`/`?init_data=`
или env `VITE_MOCK_INIT_DATA`, и отправляется заголовком `X-Init-Data` на каждый запрос.
При 401 экран показывает «Нужно открыть из мессенджера». Тема берётся из параметров
хоста (`bg/text/primary-contrast`), поверхности выводятся смешением bg↔text; `--primary`
(мёд) остаётся константой.

## Структура

- `src/lib/` — `api.ts` (типизированный клиент + `X-Init-Data`), `host.ts` (адаптер),
  `types.ts` (контракт), `format.ts` (деньги из строки-децимала, без float), `errors.ts`.
- `src/state/` — `session.tsx` (`/api/me`, роль), `cart.tsx` (источник истины — бэкенд).
- `src/hooks/` — `useApi` (4 состояния), `useDebounce`.
- `src/components/` — Button, ProductCard, OrderStatusPill, Stepper, ListRow, Skeleton,
  EmptyState, ErrorState, ScreenState, Modal, BottomSheet, Field, TopBar, BottomNav.
- `src/screens/buyer/` и `src/screens/owner/` — экраны по маршрутам из контракта.
- `src/mocks/` — MSW-обработчики + данные (гейт `VITE_MOCK=1` в `main.tsx`).

## Деньги

Цена приходит строкой-децималом (`"450.00"`), итог тоже с бэкенда. Фронтенд не делает
float-арифметики: форматирование строковое, для построчных сумм в корзине — BigInt-копейки
только для отображения (авторитетный итог — `cart.total` бэкенда).

## Идемпотентность

`attempt_id` (uuid) генерируется один раз на экран оформления и переиспользуется при
повторе, чтобы не создать дубль заказа.
