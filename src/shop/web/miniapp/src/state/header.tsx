/* Фото шапки: загруженная владелицей картинка. Встроенного фото по умолчанию
   нет — до загрузки/без настройки шапка остаётся тёмной, без мелькания.

   Одна загрузка на всё приложение: шапка есть на каждом экране, а ходить в
   /api/header-photo из каждого экрана — лишние запросы. */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api } from "../lib/api";
import { useSession } from "./session";

interface HeaderValue {
  /** URL фото с сервера; null — шапка без фото. */
  url: string | null;
  refresh: () => Promise<void>;
}

const HeaderContext = createContext<HeaderValue>({ url: null, refresh: async () => {} });

export function HeaderPhotoProvider({ children }: { children: ReactNode }) {
  const { me } = useSession();
  const [url, setUrl] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await api.headerPhoto();
      setUrl(res.url ?? null);
    } catch {
      // Не критично: если настройка недоступна, остаётся шапка без фото.
      setUrl(null);
    }
  }, []);

  useEffect(() => {
    if (!me) return;
    void refresh();
  }, [me, refresh]);

  const value = useMemo(() => ({ url, refresh }), [url, refresh]);
  return <HeaderContext.Provider value={value}>{children}</HeaderContext.Provider>;
}

export function useHeaderPhoto(): HeaderValue {
  return useContext(HeaderContext);
}
