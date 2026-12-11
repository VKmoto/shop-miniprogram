/** Замеры скорости на клиенте: тап → готовый экран.
 *
 * Зачем: жалобы «иногда 14 секунд» нельзя проверить по серверным логам — сервер
 * отвечает мгновенно. Здесь мы засекаем момент тапа и отправляем фактическое
 * время до отрисовки, вместе с числом играющих видео и типом сети.
 */
import { api } from "./api";

const TAP_KEY = "perf:tap";
const TAP_VIDEOS = "perf:tap_videos";

function playingVideos(): number {
  try {
    return [...document.querySelectorAll("video")].filter((v) => !v.paused).length;
  } catch {
    return 0;
  }
}

function connectionType(): string {
  const nav = navigator as Navigator & { connection?: { effectiveType?: string } };
  return nav.connection?.effectiveType ?? "unknown";
}

export function markTap(id: string): void {
  try {
    sessionStorage.setItem(TAP_KEY, `${id}|${performance.now()}`);
    sessionStorage.setItem(TAP_VIDEOS, String(playingVideos()));
  } catch {
    /* приватный режим — просто не измеряем */
  }
}

export function reportScreenOpen(id: string, event = "product_open"): void {
  let raw: string | null = null;
  try {
    raw = sessionStorage.getItem(TAP_KEY);
    sessionStorage.removeItem(TAP_KEY);
  } catch {
    return;
  }
  if (!raw) return;
  const [tapId, started] = raw.split("|");
  if (tapId !== id) return;
  const ms = Math.round(performance.now() - Number(started || 0));
  if (!Number.isFinite(ms) || ms <= 0) return;
  let videos = 0;
  try {
    videos = Number(sessionStorage.getItem(TAP_VIDEOS) || 0);
    sessionStorage.removeItem(TAP_VIDEOS);
  } catch {
    /* ignore */
  }
  void api
    .perf(event, ms, { videos, connection: connectionType() })
    .catch(() => undefined);
}
