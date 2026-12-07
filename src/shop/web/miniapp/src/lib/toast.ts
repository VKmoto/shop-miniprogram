/* Всплывающие подтверждения («тосты») — один канал на всё приложение.

   Зачем: после сохранения товара экран меняется (переходим в список), и
   сообщение «Товар сохранён» должно догнать человека уже на новом экране.
   alert() для этого не годится: он блокирует и выглядит как ошибка. */

type Listener = (text: string | null) => void;

let current: string | null = null;
let timer: number | null = null;
const listeners = new Set<Listener>();

function emit(): void {
  for (const listener of listeners) listener(current);
}

/** Показать короткое сообщение. Повторный вызов заменяет предыдущее. */
export function showToast(text: string, ms = 2600): void {
  current = text;
  emit();
  if (timer !== null) window.clearTimeout(timer);
  timer = window.setTimeout(() => {
    current = null;
    timer = null;
    emit();
  }, ms);
}

/** Подписка на текущее сообщение. Возвращает функцию отписки. */
export function subscribeToast(listener: Listener): () => void {
  listeners.add(listener);
  listener(current);
  return () => {
    listeners.delete(listener);
  };
}
