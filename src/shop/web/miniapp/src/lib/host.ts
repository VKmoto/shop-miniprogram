/* Host adapter: the SAME React code runs inside Telegram Mini Apps and MAX Front
   Apps. We detect the host at init:
     - window.Telegram?.WebApp present  -> Telegram
     - window.WebApp present (MAX bridge)-> MAX
     - otherwise                          -> dev fallback (?initData= / VITE_MOCK)
   Telegram theme/back-button/haptics go through @telegram-apps/sdk when available;
   we also keep the classic `window.Telegram.WebApp` / `window.WebApp` fallbacks so
   the app never hard-crashes if a SDK primitive is missing in a given host. */

// Imported as an untyped namespace: the SDK surface differs across versions and we
// access it defensively (skipsLibCheck + `any` keeps the build green).
import * as tgRaw from "@telegram-apps/sdk";
import { maxInitDataFromHash } from "./maxLaunch";

const tg = tgRaw as any;

// ВАЖНО: MAX (в т.ч. Teens на iOS) передаёт данные запуска во фрагменте
// URL: #WebAppData=...&WebAppPlatform=...&WebAppVersion=... (см.
// dev.max.ru/docs/webapps/validation). Наш роутер при старте ставит
// #/catalog и стирает этот фрагмент, поэтому запоминаем его сразу при
// загрузке модуля, до первой отрисовки.
const launchHashRaw = typeof window !== "undefined" ? window.location.hash : "";

export type HostKind = "telegram" | "max" | "web";

export interface HostInfo {
  kind: HostKind;
  initData: string;
  startParam: string;
}

interface MinimalWebApp {
  initData?: string;
  initDataUnsafe?: { start_param?: string; themeParams?: Record<string, string> };
  platform?: string;
  colorScheme?: "light" | "dark";
  themeParams?: Record<string, string>;
  BackButton?: {
    show(): void;
    hide(): void;
    onClick(cb: () => void): void;
    offClick(cb: () => void): void;
    visible?: boolean;
  };
  HapticFeedback?: {
    impactOccurred(style: string): void;
    notificationOccurred(type: string): void;
    selectionChanged(): void;
  };
  setHeaderColor?(color: string): void;
  setBackgroundColor?(color: string): void;
  openTelegramLink?(url: string): void;
  openLink?(url: string): void;
  ready?(): void;
  expand?(): void;
}

function asWebApp(v: unknown): MinimalWebApp | null {
  return (v as MinimalWebApp) ?? null;
}

function telegramWebApp(): MinimalWebApp | null {
  const w = window as unknown as { Telegram?: { WebApp?: unknown } };
  return asWebApp(w.Telegram?.WebApp);
}

function maxWebApp(): MinimalWebApp | null {
  const w = window as unknown as { WebApp?: unknown };
  // Telegram also uses window.Telegram.WebApp, not window.WebApp, so this is MAX.
  return asWebApp(w.WebApp);
}

function queryInitData(): string {
  const fromHashOrSearch = (s: string) => {
    const m = /[?&]initData=([^&]*)/.exec(s) || /[?&]init_data=([^&]*)/.exec(s);
    return m ? decodeURIComponent(m[1]) : "";
  };
  return fromHashOrSearch(window.location.search) || fromHashOrSearch(window.location.hash);
}

/* Telegram передаёт параметры запуска в ХЕШЕ URL:
     #tgWebAppData=<urlencoded initData>&tgWebAppVersion=…&tgWebAppStartParam=…
   Это независимый от внешних скриптов источник: официальный
   telegram.org/js/telegram-web-app.js в РФ часто недоступен (домен режется),
   и без него window.Telegram.WebApp просто не существует. Поэтому хеш читаем
   как основной путь, а SDK — как дополнение (тема/хаптика/кнопка «назад»). */
function hashLaunch(): URLSearchParams | null {
  const raw = launchHashRaw.replace(/^#/, "");
  if (!raw) return null;
  try {
    return new URLSearchParams(raw);
  } catch {
    return null;
  }
}

/** MAX: данные запуска во фрагменте #WebAppData=… (Teens, веб-запуск). */
function webAppHashInitData(): string {
  return maxInitDataFromHash(launchHashRaw);
}

function hashInitData(): string {
  const launch = hashLaunch();
  const fromHash = launch?.get("tgWebAppData") ?? "";
  if (fromHash) return fromHash;
  // Перезагрузка страницы часто теряет хеш (Telegram не всегда повторяет
  // параметры), но сессия жива — этого достаточно, данные уже подписаны и
  // проверяются сервером по auth_date (устаревшие отвергаются).
  try {
    return window.sessionStorage.getItem("shop.tgInitData") ?? "";
  } catch {
    return "";
  }
}

function rememberInitData(raw: string): void {
  try {
    if (raw) window.sessionStorage.setItem("shop.tgInitData", raw);
  } catch {
    /* приватный режим вебвью может запрещать хранилище — не критично */
  }
}

/* start_param лежит внутри самой initData (поле start_param, urlencoded). */
function startParamFromInitData(raw: string): string {
  const m = /(?:^|&)start_param=([^&]*)/.exec(raw);
  return m ? decodeURIComponent(m[1]) : "";
}

/* Fallback для deep-link: если хост не передал start_param через SDK (демо,
   прямая ссылка, капризный webview), читаем startapp/start_param из query или хеша.
   Кнопка бота ведёт на /app?startapp=chat-<номер> (SPEC §6.6). */
function queryStartParam(): string {
  const fromHashOrSearch = (s: string) => {
    const m = /[?&](?:startapp|start_param)=([^&]*)/.exec(s);
    return m ? decodeURIComponent(m[1]) : "";
  };
  return fromHashOrSearch(window.location.search) || fromHashOrSearch(window.location.hash);
}

let cached: HostInfo | null = null;

/** Detect host and read initData once; memoized. */
export function detectHost(): HostInfo {
  if (cached) return cached;
  const tgApp = telegramWebApp();
  const maxApp = maxWebApp();
  const hashInit = hashInitData();

  let kind: HostKind = "web";
  let initData = "";
  let startParam = "";

  // ВАЖНО: наличие window.Telegram.WebApp ещё не значит «мы внутри Telegram».
  // Скрипт telegram-web-app.js подключён в index.html и на обычной странице тоже
  // создаёт объект — но с пустым initData. Признак настоящего запуска мини-аппа —
  // непустые подписанные данные (в объекте или в хеше URL).
  const tgInit = tgApp?.initData ?? "";
  const maxInit = maxApp?.initData ?? "";

  if (tgInit) {
    kind = "telegram";
    initData = tgInit;
    startParam = tgApp?.initDataUnsafe?.start_param ?? "";
  } else if (hashInit) {
    // SDK не загрузился (нет сети до telegram.org / старый клиент), но Telegram
    // всё равно положил подписанные данные запуска в хеш — этого достаточно.
    kind = "telegram";
    initData = hashInit;
  } else if (maxInit) {
    kind = "max";
    initData = maxInit;
    startParam = maxApp?.initDataUnsafe?.start_param ?? "";
  } else if (webAppHashInitData()) {
    // MAX/Teens на iOS: window.WebApp может отсутствовать, а данные запуска
    // приходят во фрагменте #WebAppData. Без этой ветки приложение считало
    // запуск «браузерным» и просило код входа.
    kind = "max";
    initData = webAppHashInitData();
    startParam = maxApp?.initDataUnsafe?.start_param ?? "";
  }
  // иначе — обычный браузер (вход через Telegram Login Widget, см. LoginScreen)

  if (!startParam && initData) startParam = startParamFromInitData(initData);
  if (!startParam) startParam = hashLaunch()?.get("tgWebAppStartParam") ?? "";
  if (!initData && hashInit) initData = hashInit; // SDK есть, но данных не дал
  if (!initData) initData = queryInitData();
  if (!initData) initData = webAppHashInitData();
  if (!initData && import.meta.env.VITE_MOCK_INIT_DATA) {
    initData = import.meta.env.VITE_MOCK_INIT_DATA;
  }
  if (!startParam) startParam = queryStartParam();

  // сохраняем подписанные данные запуска, чтобы они пережили перезагрузку
  if (kind === "telegram") rememberInitData(initData);

  cached = { kind, initData, startParam };
  return cached;
}


/**
 * Мост MAX (в т.ч. Teens на iOS) может выставить window.WebApp.initData не
 * мгновенно. Если на старте данных ещё нет, ждём до 1.2 с и перепроверяем,
 * чтобы вместо экрана входа открылся магазин.
 */
export async function ensureHostInitData(timeoutMs = 1200): Promise<HostInfo> {
  const first = detectHost();
  if (first.initData || first.kind !== "web") return first;
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 100));
    const app = maxWebApp();
    const live = app?.initData ?? "";
    if (live) {
      cached = {
        kind: "max",
        initData: live,
        startParam: app?.initDataUnsafe?.start_param ?? startParamFromInitData(live),
      };
      return cached;
    }
    const hashInit = maxInitDataFromHash(
      typeof window !== "undefined" ? window.location.hash : "",
    );
    if (hashInit) {
      cached = { kind: "max", initData: hashInit, startParam: startParamFromInitData(hashInit) };
      return cached;
    }
  }
  return first;
}

/** Called by the API client for the X-Init-Data header on every request. */
export function getInitData(): string {
  return detectHost().initData;
}

/* ---------------- Theme ----------------
   Read host theme params and override bg / text / primary-contrast. Surface /
   surface-2 / border / text-muted are DERIVED by blending bg with text (DESIGN.md §2).
   --primary (honey) stays a brand constant. */

function hexToRgb(hex: string): [number, number, number] | null {
  let h = hex.trim().replace(/^#/, "");
  if (h.length === 3)
    h = h
      .split("")
      .map((c) => c + c)
      .join("");
  if (h.length !== 6 || /[^0-9a-fA-F]/.test(h)) return null;
  return [
    parseInt(h.slice(0, 2), 16),
    parseInt(h.slice(2, 4), 16),
    parseInt(h.slice(4, 6), 16),
  ];
}

function mix(a: [number, number, number], b: [number, number, number], t: number): string {
  const c = a.map((v, i) => Math.round(v + (b[i] - v) * t));
  return `#${c.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

function luminance([r, g, b]: [number, number, number]): number {
  const a = [r, g, b].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * a[0] + 0.7152 * a[1] + 0.0722 * a[2];
}

function readThemeParams(): Record<string, string> {
  const host = detectHost();
  if (host.kind === "telegram") {
    try {
      const sdk = tg.themeParams;
      const fromSdk = sdk?.state ?? (typeof sdk === "object" ? sdk : undefined);
      if (fromSdk && typeof fromSdk === "object") return fromSdk as Record<string, string>;
    } catch {
      /* fall through */
    }
    return telegramWebApp()?.themeParams ?? telegramWebApp()?.initDataUnsafe?.themeParams ?? {};
  }
  if (host.kind === "max") {
    return maxWebApp()?.themeParams ?? maxWebApp()?.initDataUnsafe?.themeParams ?? {};
  }
  return {};
}

export function applyHostTheme(): void {
  const host = detectHost();
  const root = document.documentElement;
  const params = readThemeParams();

  const bgColor = params.bg_color;
  const textColor = params.text_color;

  // Explicit light/dark signal.
  const scheme =
    (host.kind === "telegram" && telegramWebApp()?.colorScheme) ||
    (host.kind === "max" && maxWebApp()?.colorScheme) ||
    undefined;

  if (bgColor && textColor) {
    const bg = hexToRgb(bgColor);
    const text = hexToRgb(textColor);
    if (bg && text) {
      root.setAttribute("data-theme-override", scheme ?? "custom");
      root.style.setProperty("--bg", bgColor);
      root.style.setProperty("--text", textColor);
      root.style.setProperty(
        "--primary-contrast",
        luminance(bg) > 0.5 ? "#2A2119" : "#FFFFFF",
      );
      // Derive surfaces by blending bg toward text (DESIGN.md §2 algorithm).
      root.style.setProperty("--surface", mix(bg, [255, 255, 255], luminance(bg) > 0.5 ? 0.9 : 0.06));
      root.style.setProperty("--surface-2", mix(bg, text, 0.06));
      root.style.setProperty("--border", mix(bg, text, 0.14));
      root.style.setProperty("--text-muted", mix(bg, text, 0.45));

      if (host.kind === "telegram") {
        telegramWebApp()?.setBackgroundColor?.(bgColor);
        telegramWebApp()?.setHeaderColor?.(bgColor);
      }
      return;
    }
  }

  // No explicit params: let CSS media query drive it, but sync the messenger chrome.
  if (scheme) {
    root.setAttribute("data-theme", scheme);
    if (host.kind === "telegram") {
      telegramWebApp()?.setHeaderColor?.(scheme === "dark" ? "#191510" : "#FAF7F2");
    }
  }
}

/* ---------------- Back button ---------------- */
export interface BackButton {
  show(): void;
  hide(): void;
  onClick(cb: () => void): () => void;
}

export function getBackButton(): BackButton {
  const host = detectHost();
  const nofix = () => () => {};
  // Вызовы SDK/хоста оборачиваем В МОМЕНТ ВЫЗОВА, а не при создании объекта:
  // @telegram-apps/sdk бросает FunctionNotAvailableError («can't be called
  // outside Mini Apps»), если функция недоступна в текущем клиенте. Без этого
  // падал рендер всего приложения (пустой экран вместо интерфейса).
  const safe = (fn: () => void) => () => {
    try {
      fn();
    } catch {
      /* хост без поддержки кнопки «назад» — молча живём дальше */
    }
  };

  if (host.kind === "telegram") {
    // Prefer SDK, fall back to classic object.
    try {
      if (tg.backButton) {
        const sdkButton = tg.backButton;
        return {
          show: safe(() => sdkButton.show?.(false)),
          hide: safe(() => sdkButton.hide?.()),
          onClick: (cb: () => void) => {
            try {
              sdkButton.on?.("click", cb);
              return () => {
                try {
                  sdkButton.off?.("click", cb);
                } catch {
                  /* уже отписались */
                }
              };
            } catch {
              return () => {};
            }
          },
        };
      }
    } catch {
      /* fall through */
    }
    const app = telegramWebApp();
    if (app?.BackButton) {
      const legacy = app.BackButton;
      return {
        show: safe(() => legacy.show()),
        hide: safe(() => legacy.hide()),
        onClick: (cb: () => void) => {
          try {
            legacy.onClick(cb);
            return () => {
              try {
                legacy.offClick(cb);
              } catch {
                /* уже отписались */
              }
            };
          } catch {
            return () => {};
          }
        },
      };
    }
  } else if (host.kind === "max") {
    const app = maxWebApp();
    if (app?.BackButton) {
      const legacy = app.BackButton;
      return {
        show: safe(() => legacy.show()),
        hide: safe(() => legacy.hide()),
        onClick: (cb: () => void) => {
          try {
            legacy.onClick(cb);
            return () => {
              try {
                legacy.offClick(cb);
              } catch {
                /* уже отписались */
              }
            };
          } catch {
            return () => {};
          }
        },
      };
    }
  }
  return { show: nofix, hide: nofix, onClick: nofix };
}

/* ---------------- Haptics ---------------- */
export type HapticStyle = "light" | "medium" | "heavy" | "rigid" | "soft";

export function hapticImpact(style: HapticStyle = "light"): void {
  const host = detectHost();
  if (host.kind === "telegram") {
    try {
      if (tg.impactFeedback) {
        tg.impactFeedback(style);
        return;
      }
    } catch {
      /* fall through */
    }
    telegramWebApp()?.HapticFeedback?.impactOccurred(style);
  } else if (host.kind === "max") {
    maxWebApp()?.HapticFeedback?.impactOccurred(style);
  }
}

export function hapticNotify(type: "success" | "error" | "warning"): void {
  const host = detectHost();
  if (host.kind === "telegram") {
    try {
      if (tg.notificationFeedback) {
        tg.notificationFeedback(type);
        return;
      }
    } catch {
      /* fall through */
    }
    telegramWebApp()?.HapticFeedback?.notificationOccurred(type);
  } else if (host.kind === "max") {
    maxWebApp()?.HapticFeedback?.notificationOccurred(type);
  }
}

/* ---------------- External links ---------------- */
export function openExternal(url: string): void {
  const host = detectHost();
  const absolute = /^https?:\/\//i.test(url)
    ? url
    : new URL(url, window.location.origin).toString();
  if (host.kind === "telegram") {
    if (url.startsWith("https://t.me/")) {
      telegramWebApp()?.openTelegramLink?.(absolute);
      return;
    }
    telegramWebApp()?.openLink?.(absolute);
    window.open(absolute, "_blank");
  } else if (host.kind === "max") {
    maxWebApp()?.openLink?.(absolute);
    window.open(absolute, "_blank");
  } else {
    window.open(absolute, "_blank");
  }
}

/** Signal readiness to the host so the webview chrome appears. */
export function markReady(): void {
  const host = detectHost();
  try {
    if (host.kind === "telegram") {
      const app = telegramWebApp();
      app?.ready?.();
      app?.expand?.();
    } else if (host.kind === "max") {
      maxWebApp()?.ready?.();
      maxWebApp()?.expand?.();
    }
  } catch {
    /* хост без ready/expand — приложение от этого не ломается */
  }
}
