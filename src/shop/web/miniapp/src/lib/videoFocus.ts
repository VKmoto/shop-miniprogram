/**
 * Один активный видеоплеер на приложение.
 *
 * Зачем: в каталоге на экране может оказаться несколько карточек с видео.
 * Каждое — это отдельный поток байтов через сервер и отдельный декодер. На
 * телефоне это упирается в лимит соединений HTTP/1.1 (6 на хост): пока видео
 * качаются, запрос карточки товара ждёт в очереди — переход «зависает» на
 * десятки секунд. Поэтому играет ровно один ролик: следующий ставит на паузу
 * предыдущий.
 */
const players = new Set<HTMLVideoElement>();

export function registerVideo(el: HTMLVideoElement): void {
  players.add(el);
}

export function requestPlayFocus(el: HTMLVideoElement): void {
  for (const other of players) {
    if (other !== el && !other.paused) other.pause();
  }
}

/** Полностью освободить плеер: пауза + сброс источника (отменяет загрузку). */
export function releaseVideo(el: HTMLVideoElement | null): void {
  if (!el) return;
  try {
    el.pause();
    el.removeAttribute("src");
    el.load();
  } catch {
    /* плеер мог быть уже удалён из DOM */
  }
  players.delete(el);
}
