import { ApiRequestError } from "./api";

export interface FriendlyError {
  title: string;
  message: string;
  /** 401 => must open from messenger; no retry can help. */
  fatal: boolean;
}

export function describeError(err: unknown): FriendlyError {
  if (err instanceof ApiRequestError) {
    if (err.status === 401) {
      return {
        title: "Нужно открыть из мессенджера",
        message:
          "Приложение работает внутри Telegram или MAX. Откройте его через кнопку бота.",
        fatal: true,
      };
    }
    return { title: "Ошибка", message: err.message, fatal: false };
  }
  return {
    title: "Нет связи",
    message: "Похоже, пропал интернет. Проверьте соединение и попробуйте снова.",
    fatal: false,
  };
}
