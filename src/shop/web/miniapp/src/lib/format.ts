/* Display-only helpers. Money values arrive from the backend as decimal strings
   ("450.00"). We format them for humans WITHOUT float arithmetic, so no rounding
   drift can leak into what the buyer sees. Totals always come from the backend. */

import { t } from "./i18n";

const NBSP = "\u00A0";

/** Format a decimal string like "450.00" or "12990.50" for display as "450 ₽".
 *  Purely string-based (no Number coercion of the whole value). */
export function formatMoney(value: string | null | undefined): string {
  if (!value) return `0${NBSP}₽`;
  const negative = value.trim().startsWith("-");
  const cleaned = value.trim().replace(/^-/, "");
  const [intRaw, fracRaw] = cleaned.split(".");
  const intPart = (intRaw || "0").replace(/\D/g, "");
  const frac = (fracRaw ?? "").replace(/\D/g, "").slice(0, 2);

  // Thousands separators (thin spaces) on the integer part.
  let grouped = "";
  for (let i = 0; i < intPart.length; i++) {
    const fromEnd = intPart.length - i;
    grouped += intPart[i];
    if (fromEnd > 1 && fromEnd % 3 === 1) grouped += NBSP;
  }
  if (grouped === "") grouped = "0";

  const showFrac = frac !== "" && frac !== "00";
  const body = showFrac ? `${grouped}${NBSP}${frac.padEnd(2, "0")}` : grouped;
  return `${negative ? "-" : ""}${body}${NBSP}₽`;
}

/** Format price keeping both decimals always (owner tables). */
export function formatMoneyExact(value: string | null | undefined): string {
  if (!value) return `0.00${NBSP}₽`;
  const [intRaw, fracRaw] = value.trim().replace(/^-/, "").split(".");
  const frac = (fracRaw ?? "").padEnd(2, "0").slice(0, 2);
  return `${intRaw || "0"}.${frac}${NBSP}₽`;
}

const dtfFull = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric",
  month: "long",
  hour: "2-digit",
  minute: "2-digit",
});
const dtfShort = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return dtfFull.format(date);
}

export function formatDateTimeShort(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return dtfShort.format(date);
}

/** Relative "N мин/ч/дн назад" for activity timestamps. */
export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const diff = Date.now() - date.getTime();
  const min = Math.floor(diff / 60000);
  if (min < 1) return t("app.format.58");
  if (min < 60) return t("app.format.59", { "0": min });
  const hours = Math.floor(min / 60);
  if (hours < 24) return t("app.format.60", { "0": hours });
  const days = Math.floor(hours / 24);
  return t("app.format.61", { "0": days });
}

/** Номер заказа для вывода: без ведущего «#» (в БД хранится как «#2026-000001»,
 *  но покупателю/владелице показываем «2026-000001»). */
export function orderNo(number: string | null | undefined): string {
  if (!number) return "";
  return number.startsWith("#") ? number.slice(1) : number;
}

/** RFC4122 uuid with a safe fallback for older WebViews. */export function uuid(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  // Fallback: manual v4-ish. Not used for security, only as an idempotency key.
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (ch) => {
    const r = (Math.random() * 16) | 0;
    const v = ch === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}
