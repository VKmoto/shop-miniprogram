/**
 * Единый словарь текстов мини-аппа.
 *
 * Все пользовательские строки живут в `src/i18n/ru.json` (плоский словарь
 * `ключ → шаблон`), код обращается только по ключу через `t()`. Никакого текста
 * в компонентах быть не должно — это проверяет tests/test_frontend_i18n.py.
 *
 * Подстановки — `{0}`, `{1}` или `{name}`: t("cart.total", {0: сумма}).
 * Нет ключа — возвращаем сам ключ (видно на проде, но приложение не падает).
 */
import ru from "../../../../i18n/ru.json";

type Dict = Record<string, string>;
type Params = Record<string, string | number>;

const CATALOGS: Record<string, Dict> = { ru: ru as Dict };
let locale = "ru";

export function setLocale(next: string): void {
  if (CATALOGS[next]) locale = next;
}

export function getLocale(): string {
  return locale;
}

function lookup(key: string): string | undefined {
  return CATALOGS[locale]?.[key] ?? CATALOGS.ru?.[key];
}

export function t(key: string, params?: Params): string {
  const template = lookup(key);
  if (template === undefined) return key;
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole,
  );
}

/** Склонение: 1 товар / 2 товара / 5 товаров (русские формы). */
export function plural(count: number, one: string, few: string, many: string): string {
  const n = Math.abs(count) % 100;
  const n1 = n % 10;
  if (n > 10 && n < 20) return many;
  if (n1 > 1 && n1 < 5) return few;
  if (n1 === 1) return one;
  return many;
}
