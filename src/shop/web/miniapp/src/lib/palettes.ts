/* Палитры магазина (docs/FEATURES_BACKLOG.md §2).

   Каждая палитра — набор CSS-переменных для светлой и тёмной темы.
   Применением занимается applyPalette() в lib/palette.ts: она выставляет
   data-palette на <html> ДО первой отрисовки (через публичный API /api/config),
   чтобы не было «мелькания» старого цвета при смене палитры.

   Значения подобраны и проверены по WCAG AA (контраст ≥4.5:1 для текста,
   ≥3:1 для акцентов на поверхностях). Отчёт — docs/palette-contrast-report.txt.

   Названия и подсказки палитр — пользовательский текст, живут в ru.json
   (ключи app.admin_settings_screen.palette_*); здесь только идентификаторы. */

export type PaletteId = "warm" | "lavender" | "rose" | "silver" | "mint";

export interface PaletteTokens {
  bg: string;
  surface: string;
  "surface-2": string;
  text: string;
  "text-muted": string;
  border: string;
  primary: string;
  "primary-contrast": string;
  "brand-leaf": string;
  "status-new-bg": string;
  "status-new-fg": string;
  "status-approved-bg": string;
  "status-approved-fg": string;
  "status-assembling-bg": string;
  "status-assembling-fg": string;
  "status-shipped-bg": string;
  "status-shipped-fg": string;
  "status-completed-bg": string;
  "status-completed-fg": string;
  "status-cancelled-bg": string;
  "status-cancelled-fg": string;
}

export interface Palette {
  id: PaletteId;
  /** Ключ i18n для названия палитры (app.admin_settings_screen.palette_<id>). */
  nameKey: string;
  /** Ключ i18n для подсказки палитры (app.admin_settings_screen.palette_<id>_hint). */
  hintKey: string;
  light: PaletteTokens;
  dark: PaletteTokens;
}

/* Статусные цвета (плашки заказов) одинаковы во всех палитрах — это семантика,
   а не бренд. Берём из tokens.css (тёплая палитра по умолчанию). */
const STATUS_LIGHT = {
  "status-new-bg": "#fef3c7", "status-new-fg": "#92400e",
  "status-approved-bg": "#dbeafe", "status-approved-fg": "#1e40af",
  "status-assembling-bg": "#ede9fe", "status-assembling-fg": "#5b21b6",
  "status-shipped-bg": "#cffafe", "status-shipped-fg": "#155e75",
  "status-completed-bg": "#dcfce7", "status-completed-fg": "#166534",
  "status-cancelled-bg": "#fee2e2", "status-cancelled-fg": "#991b1b",
};
const STATUS_DARK = {
  "status-new-bg": "#3d2f10", "status-new-fg": "#fcd34d",
  "status-approved-bg": "#172554", "status-approved-fg": "#93c5fd",
  "status-assembling-bg": "#2e1065", "status-assembling-fg": "#c4b5fd",
  "status-shipped-bg": "#083344", "status-shipped-fg": "#67e8f9",
  "status-completed-bg": "#052e16", "status-completed-fg": "#86efac",
  "status-cancelled-bg": "#450a0a", "status-cancelled-fg": "#fca5a5",
};

export const PALETTES: Palette[] = [
  {
    id: "warm",
    nameKey: "app.admin_settings_screen.palette_warm",
    hintKey: "app.admin_settings_screen.palette_warm_hint",
    light: {
      bg: "#faf7f2", surface: "#ffffff", "surface-2": "#f1ebe0",
      text: "#2a2119", "text-muted": "#6e6255", border: "#e7decf",
      primary: "#b45309", "primary-contrast": "#ffffff", "brand-leaf": "#3f6212",
      ...STATUS_LIGHT,
    },
    dark: {
      bg: "#191510", surface: "#221d17", "surface-2": "#2c261e",
      text: "#f3ece0", "text-muted": "#a99c8b", border: "#3a3227",
      primary: "#b45309", "primary-contrast": "#ffffff", "brand-leaf": "#3f6212",
      ...STATUS_DARK,
    },
  },
  {
    id: "lavender",
    nameKey: "app.admin_settings_screen.palette_lavender",
    hintKey: "app.admin_settings_screen.palette_lavender_hint",
    light: {
      bg: "#faf5ff", surface: "#ffffff", "surface-2": "#f3e8ff",
      text: "#3b0764", "text-muted": "#7c6a94", border: "#ead9f7",
      primary: "#7c3aed", "primary-contrast": "#ffffff", "brand-leaf": "#6d28d9",
      ...STATUS_LIGHT,
    },
    dark: {
      bg: "#1a1025", surface: "#241633", "surface-2": "#2e1d42",
      text: "#ede9fe", "text-muted": "#b3a4cf", border: "#3f2d55",
      primary: "#a78bfa", "primary-contrast": "#1a1025", "brand-leaf": "#8b5cf6",
      ...STATUS_DARK,
    },
  },
  {
    id: "rose",
    nameKey: "app.admin_settings_screen.palette_rose",
    hintKey: "app.admin_settings_screen.palette_rose_hint",
    light: {
      bg: "#fdf2f8", surface: "#ffffff", "surface-2": "#fce7f3",
      text: "#831843", "text-muted": "#9d174d", border: "#fbcfe8",
      primary: "#db2777", "primary-contrast": "#ffffff", "brand-leaf": "#be185d",
      ...STATUS_LIGHT,
    },
    dark: {
      bg: "#34091e", surface: "#431029", "surface-2": "#521733",
      text: "#fce7f3", "text-muted": "#e7a6c5", border: "#63203f",
      primary: "#f472b6", "primary-contrast": "#4a0d2b", "brand-leaf": "#ec4899",
      ...STATUS_DARK,
    },
  },
  {
    id: "silver",
    nameKey: "app.admin_settings_screen.palette_silver",
    hintKey: "app.admin_settings_screen.palette_silver_hint",
    light: {
      bg: "#fafafa", surface: "#ffffff", "surface-2": "#f4f4f5",
      text: "#09090b", "text-muted": "#52525b", border: "#e4e4e7",
      primary: "#18181b", "primary-contrast": "#ffffff", "brand-leaf": "#3f3f46",
      ...STATUS_LIGHT,
    },
    dark: {
      bg: "#000000", surface: "#0c0c0c", "surface-2": "#181818",
      text: "#fafafa", "text-muted": "#a1a1aa", border: "#27272a",
      primary: "#e4e4e7", "primary-contrast": "#09090b", "brand-leaf": "#e4e4e7",
      ...STATUS_DARK,
    },
  },
  {
    id: "mint",
    nameKey: "app.admin_settings_screen.palette_mint",
    hintKey: "app.admin_settings_screen.palette_mint_hint",
    light: {
      bg: "#f0fdfa", surface: "#ffffff", "surface-2": "#ccfbf1",
      text: "#134e4a", "text-muted": "#3f7268", border: "#99f6e4",
      primary: "#0f766e", "primary-contrast": "#ffffff", "brand-leaf": "#0d9488",
      ...STATUS_LIGHT,
    },
    dark: {
      bg: "#042f2e", surface: "#134e4a", "surface-2": "#115e59",
      text: "#ccfbf1", "text-muted": "#8fd6cb", border: "#1d6b62",
      primary: "#2dd4bf", "primary-contrast": "#042f2e", "brand-leaf": "#2dd4bf",
      ...STATUS_DARK,
    },
  },
];

export const DEFAULT_PALETTE: PaletteId = "warm";

export function getPalette(id: string): Palette {
  return PALETTES.find((p) => p.id === id) ?? PALETTES[0];
}