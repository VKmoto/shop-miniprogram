/**
 * Менеджер видео: не больше MAX_ACTIVE_VIDEOS одновременно.
 *
 * Зачем: каждое играющее видео — это поток байтов через наш сервер и декодер
 * в телефоне. Когда их больше двух, канал делится, и всё начинает «дёргаться».
 * Поэтому активные ролики ограничены, а вытесненный не выбрасывается насовсем:
 * запоминаем позицию (currentTime) и возвращаемся к ней при повторном показе.
 */
import { MAX_ACTIVE_VIDEOS, chooseEviction, type ActiveVideo } from "./videoPolicy";

interface Entry {
  el: HTMLVideoElement;
  url: string;
  /** позиция, на которой остановились (для «продолжить с места») */
  time: number;
  lastUsed: number;
}

const entries = new Map<string, Entry>();

function now(): number {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

/** Освободить элемент: пауза + снятие источника (браузер закрывает поток). */
function detach(el: HTMLVideoElement): void {
  try {
    el.pause();
    el.removeAttribute("src");
    el.load();
  } catch {
    /* элемент мог быть уже удалён из DOM */
  }
}

/** Записать текущую позицию, чтобы вернуться к ней. */
function remember(id: string): void {
  const entry = entries.get(id);
  if (!entry) return;
  const t = entry.el.currentTime;
  if (Number.isFinite(t) && t > 0) entry.time = t;
}

/** Сделать ролик активным: загрузить источник, продолжить с сохранённой позиции. */
export function activateVideo(id: string, el: HTMLVideoElement, url: string): void {
  let entry = entries.get(id);
  if (entry && entry.el !== el) {
    detach(entry.el);
    entries.delete(id);
    entry = undefined;
  }
  if (!entry) {
    entry = { el, url, time: 0, lastUsed: now() };
    entries.set(id, entry);
  }
  entry.lastUsed = now();

  // кого вытеснить, если активных стало больше лимита
  const active: ActiveVideo[] = [...entries.entries()].map(([eid, e]) => ({
    id: eid,
    lastUsed: e.lastUsed,
  }));
  const victim = chooseEviction(active, id);
  if (victim) deactivateVideo(victim);

  if (el.getAttribute("src") !== url) el.src = url;
  const resume = entry.time;
  const start = () => {
    if (resume > 0 && Number.isFinite(el.duration) && resume < el.duration - 0.2) {
      try {
        el.currentTime = resume;
      } catch {
        /* некоторые браузеры не дают выставить время до загрузки */
      }
    }
    const played = el.play();
    if (played && typeof played.catch === "function") played.catch(() => undefined);
  };
  if (el.readyState >= 1) start();
  else el.addEventListener("loadedmetadata", start, { once: true });
}

/** Остановить конкретный ролик, запомнив позицию (пользователь вернётся). */
export function deactivateVideo(id: string): void {
  const entry = entries.get(id);
  if (!entry) return;
  remember(id);
  detach(entry.el);
  entries.delete(id);
}

/** Полное освобождение: смена экрана, уход в фон, размонтирование. */
export function releaseAllVideos(): void {
  for (const id of [...entries.keys()]) deactivateVideo(id);
}

/** Элемент исчез из DOM — забываем его позицию и отпускаем поток. */
export function unregisterVideo(id: string): void {
  const entry = entries.get(id);
  if (!entry) return;
  detach(entry.el);
  entries.delete(id);
}

export function activeVideoCount(): number {
  return entries.size;
}

export { MAX_ACTIVE_VIDEOS };
