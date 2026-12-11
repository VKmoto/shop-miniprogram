/**
 * Менеджер видео: играет ОДИН ролик — последний запрошенный.
 *
 * Пользователь свайпнул к новому видео: интересен именно он, а предыдущий
 * крутится «просто так» и занимает декодер и канал. Поэтому при активации
 * нового все остальные ставятся на паузу, но остаются загруженными (до двух
 * «тёплых»): возврат к ним продолжается с сохранённой позиции.
 *
 * Вытеснение (больше двух тёплых) — LRU: освобождаем самый давний, помня его
 * currentTime; если он снова понадобится, `wanted` вернёт его в работу.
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
/** Что пользователь хочет видеть: даже если вытеснено — вернём при слоте. */
const wanted = new Map<string, { el: HTMLVideoElement; url: string }>();
let pumping = false;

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

function remember(id: string): void {
  const entry = entries.get(id);
  if (!entry) return;
  const t = entry.el.currentTime;
  if (Number.isFinite(t) && t > 0) entry.time = t;
}

function startPlayback(id: string, entry: Entry): void {
  const el = entry.el;
  const changed = el.getAttribute("src") !== entry.url;
  if (changed) {
    el.src = entry.url;
    // preload="none" сам по себе не грузит: стартуем явно. Без play()/load()
    // браузер ждёт метаданных, которых не будет — видео «стоит» на постере.
    el.load();
  }
  const resume = entry.time;
  const seek = () => {
    if (resume > 0 && Number.isFinite(el.duration) && resume < el.duration - 0.2) {
      try {
        el.currentTime = resume;
      } catch {
        /* некоторые браузеры не дают выставить время до загрузки */
      }
    }
  };
  if (resume > 0) {
    if (el.readyState >= 1) seek();
    else el.addEventListener("loadedmetadata", seek, { once: true });
  }
  const played = el.play();
  if (played && typeof played.catch === "function") {
    played.catch(() => {
      // Автоплей запрещён (нет звука? не хватает жеста?) — оставляем кадр и
      // попробуем ещё раз при следующей активации.
    });
  }
}

/** Вытеснить лишние активные, сохранив их в `wanted` (вернутся позже). */
function enforceLimit(keepId: string): void {
  let guard = 0;
  while (entries.size > MAX_ACTIVE_VIDEOS && guard++ < 10) {
    const active: ActiveVideo[] = [...entries.entries()].map(([id, e]) => ({
      id,
      lastUsed: e.lastUsed,
    }));
    const victim = chooseEviction(active, keepId);
    if (!victim) break;
    const entry = entries.get(victim);
    if (!entry) break;
    remember(victim);
    detach(entry.el);
    entries.delete(victim);
  }
}

/** Вернуть в работу то, что хотят видеть, если есть свободный слот. */
function pump(): void {
  if (pumping) return;
  pumping = true;
  try {
    for (const [id, w] of wanted) {
      if (entries.size >= MAX_ACTIVE_VIDEOS) break;
      if (entries.has(id)) continue;
      attach(id, w.el, w.url);
    }
  } finally {
    pumping = false;
  }
}

/** Пауза всех, кроме одного: играть должен только последний запрошенный.
 *
 * Пользователь свайпнул к новому видео — интересен именно он, а старый ролик
 * крутится «просто так» и занимает декодер. Поэтому играет один, остальные
 * остаются загруженными (тёплыми) и мгновенно продолжаются при возврате.
 */
function pauseOthers(keepId: string): void {
  for (const [id, entry] of entries) {
    if (id === keepId) continue;
    if (!entry.el.paused) {
      try {
        entry.el.pause();
      } catch {
        /* элемент мог быть удалён */
      }
    }
  }
}

function attach(id: string, el: HTMLVideoElement, url: string): void {
  let entry = entries.get(id);
  const previousTime = entry?.time ?? 0;
  if (entry && entry.el !== el) {
    detach(entry.el);
    entries.delete(id);
    entry = undefined;
  }
  if (!entry) {
    entry = { el, url, time: previousTime, lastUsed: now() };
    entries.set(id, entry);
  }
  entry.lastUsed = now();
  enforceLimit(id);
  startPlayback(id, entry);
  pauseOthers(id);
}

/** Сделать ролик активным: загрузить источник, продолжить с сохранённой позиции. */
export function activateVideo(id: string, el: HTMLVideoElement, url: string): void {
  wanted.set(id, { el, url });
  attach(id, el, url);
}

/** Остановить конкретный ролик, запомнив позицию (пользователь вернётся). */
export function deactivateVideo(id: string): void {
  wanted.delete(id);
  const entry = entries.get(id);
  if (!entry) return;
  remember(id);
  detach(entry.el);
  entries.delete(id);
  pump();
}

/** Полное освобождение: смена экрана, уход в фон, размонтирование. */
export function releaseAllVideos(): void {
  wanted.clear();
  for (const id of [...entries.keys()]) {
    const entry = entries.get(id);
    if (!entry) continue;
    detach(entry.el);
    entries.delete(id);
  }
}

/** Элемент исчез из DOM — забываем его и отпускаем поток. */
export function unregisterVideo(id: string): void {
  wanted.delete(id);
  const entry = entries.get(id);
  if (!entry) return;
  detach(entry.el);
  entries.delete(id);
  pump();
}

export function activeVideoCount(): number {
  return entries.size;
}

export { MAX_ACTIVE_VIDEOS };
