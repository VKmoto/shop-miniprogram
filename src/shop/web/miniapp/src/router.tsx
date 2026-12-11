/* Tiny hash-based router. No external deps. Routes are matched against
   location.hash (e.g. "#/product/42"). Supports a leading segment match and a
   single trailing param via matchRoute. */

import { releaseAllVideos } from "./lib/videoManager";
import {
  createContext,
  createElement,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

interface RouterValue {
  path: string; // e.g. "/product/42"
  navigate: (to: string, opts?: { replace?: boolean }) => void;
  back: () => void;
}

const RouterContext = createContext<RouterValue | null>(null);

function currentHashPath(): string {
  const hash = window.location.hash.replace(/^#/, "");
  // Telegram кладёт в хеш параметры запуска (#tgWebAppData=…&tgWebAppVersion=…),
  // а не маршрут. Маршруты у нас всегда начинаются со «/», поэтому всё прочее
  // считаем корнем — иначе приложение стартовало бы «в никуда».
  if (!hash || !hash.startsWith("/")) return "/";
  return hash;
}

export function RouterProvider({
  children,
  initialPath = "/",
}: {
  children: ReactNode;
  initialPath?: string;
}) {
  const [path, setPath] = useState<string>(() => {
    const p = currentHashPath();
    if (p === "/" && initialPath !== "/") {
      window.location.hash = `#${initialPath}`;
      return initialPath;
    }
    return p;
  });

  useEffect(() => {
    const onChange = () => setPath(currentHashPath());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const value = useMemo<RouterValue>(
    () => ({
      path,
      navigate: (to, opts) => {
        // Перед сменой экрана не просто ставим видео на паузу, а ОТПУСКАЕМ их:
        // сбрасываем источник, и браузер закрывает поток. Иначе сервер качает
        // файл ещё минутами, и новый экран ждёт в очереди за трафиком.
        try {
          releaseAllVideos();
          document.querySelectorAll("video").forEach((video) => {
            video.pause();
            video.removeAttribute("src");
            video.load();
          });
        } catch {
          /* вне браузера (тесты) — не критично */
        }
        const target = to.startsWith("/") ? to : `/${to}`;
        try {
          sessionStorage.setItem("perf:nav", `${target}|${performance.now()}`);
        } catch {
          /* приватный режим */
        }
        if (opts?.replace) {
          window.location.replace(
            `${window.location.pathname}${window.location.search}#${target}`,
          );
          setPath(target);
        } else {
          window.location.hash = `#${target}`;
        }
      },
      back: () => window.history.back(),
    }),
    [path],
  );

  return createElement(RouterContext.Provider, { value }, children);
}

export function useRouter(): RouterValue {
  const ctx = useContext(RouterContext);
  if (!ctx) throw new Error("useRouter must be used inside RouterProvider");
  return ctx;
}

/** Match "/product/:id" style patterns. Returns params or null. */
export function matchRoute(
  pattern: string,
  path: string,
): Record<string, string> | null {
  const pSeg = pattern.split("/").filter(Boolean);
  const aSeg = path.split("/").filter(Boolean);
  if (pSeg.length !== aSeg.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < pSeg.length; i++) {
    const p = pSeg[i];
    if (p.startsWith(":")) {
      params[p.slice(1)] = decodeURIComponent(aSeg[i]);
    } else if (p !== aSeg[i]) {
      return null;
    }
  }
  return params;
}
