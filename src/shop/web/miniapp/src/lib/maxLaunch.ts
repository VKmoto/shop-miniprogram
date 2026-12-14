/** Разбор данных запуска MAX из фрагмента URL (#WebAppData=…).
 *
 * Вынесено отдельно от host.ts: там импортируется Telegram SDK, который в
 * Node-тесте недоступен. Логика максимально простая и проверяется тестом
 * (tools/host_hash.test.mjs).
 */
export function maxInitDataFromHash(rawHash: string): string {
  const raw = (rawHash || "").replace(/^#/, "");
  if (!raw) return "";
  try {
    return new URLSearchParams(raw).get("WebAppData") ?? "";
  } catch {
    return "";
  }
}
