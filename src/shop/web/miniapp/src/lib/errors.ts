import { ApiRequestError } from "./api";
import { t } from "./i18n";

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
        title: t("app.api.45"),
        message:
          t("app.errors.54"),
        fatal: true,
      };
    }
    return { title: t("app.errors.55"), message: err.message, fatal: false };
  }
  return {
    title: t("app.errors.56"),
    message: t("app.errors.57"),
    fatal: false,
  };
}
