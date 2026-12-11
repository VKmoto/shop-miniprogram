/**
 * Политика видеоплееров: сколько видео держим «живыми» и кого вытеснять.
 *
 * Вынесено отдельно от DOM, чтобы политику можно было проверить тестом
 * (tools/video_policy.test.mjs) без браузера.
 */

export interface ActiveVideo {
  id: string;
  /** момент последней активации (монотонные мс) */
  lastUsed: number;
}

/** Сколько роликов одновременно могут грузиться (телефон + канал). */
export const MAX_ACTIVE_VIDEOS = 2;

/**
 * Кого вытеснить при появлении нового активного видео.
 *
 * Правило LRU: убираем тот, что дольше всех не использовался. Если активных
 * меньше лимита — никого. `keepId` никогда не вытесняется (это новый ролик).
 */
export function chooseEviction(
  active: readonly ActiveVideo[],
  keepId: string,
  maxActive: number = MAX_ACTIVE_VIDEOS,
): string | null {
  const others = active.filter((v) => v.id !== keepId);
  if (others.length < maxActive) return null;
  // oldest lastUsed — самый «давний»; стабильно при равных значениях
  return others.reduce((oldest, cur) =>
    cur.lastUsed < oldest.lastUsed ? cur : oldest,
  ).id;
}
