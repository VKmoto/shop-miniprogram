/* Применение палитры магазина (docs/FEATURES_BACKLOG.md §2).

   Палитра хранится в настройках магазина (tenant DB) и приходит в HTML как
   <html data-palette="..."> — сервер встраивает её ДО первой отрисовки
   (static_app.py), поэтому «мелькания» старого цвета нет.

   applyPalette() читает data-palette и выставляет CSS-переменные из
   lib/palettes.ts. Вызывается в bootstrap() до createRoot(). */

import { getPalette, type PaletteId } from "./palettes";

const VALID_IDS: PaletteId[] = ["warm", "lavender", "rose", "silver", "mint"];

function readPaletteId(): PaletteId {
  const attr = document.documentElement.getAttribute("data-palette");
  if (attr && VALID_IDS.includes(attr as PaletteId)) return attr as PaletteId;
  return "warm";
}

/** Выставляет CSS-переменные выбранной палитры на <html>.
    data-theme (light/dark) выставляет applyHostTheme() — он работает ДО нас. */
export function applyPalette(): void {
  const id = readPaletteId();
  const palette = getPalette(id);
  const root = document.documentElement;

  // Какая тема сейчас активна: data-theme ставит host.ts; если нет — системная.
  const themeAttr = root.getAttribute("data-theme");
  const systemDark =
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  const dark = themeAttr === "dark" || (themeAttr !== "light" && systemDark);

  const tokens = dark ? palette.dark : palette.light;
  for (const [key, value] of Object.entries(tokens)) {
    root.style.setProperty(`--${key}`, value);
  }
  root.setAttribute("data-palette", id);
}

/** Переключает палитру на лету (после сохранения в настройках) без перезагрузки. */
export function setPaletteLive(id: PaletteId): void {
  document.documentElement.setAttribute("data-palette", id);
  applyPalette();
}