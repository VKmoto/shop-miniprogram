import { useEffect, useRef, useState } from "react";
import { TelegramLogo, ShieldCheck } from "@phosphor-icons/react";
import { api } from "../lib/api";
import { Button } from "../components/Button";

/** Вход в браузерную версию магазина через Telegram Login Widget.

   Внутри мессенджеров приложение авторизуется само (подписанные данные запуска).
   В обычном браузере таких данных нет, поэтому человек входит кнопкой Telegram:
   виджет присылает подписанный профиль, наш сервер проверяет подпись и ставит
   cookie-сеанс (см. shop/kit/web_auth.py). После входа — обычный магазин.

   Если виджет не появился (бывает, когда telegram.org недоступен из сети),
   показываем это прямо, а не пустой экран. */
export function LoginScreen({ onLogged }: { onLogged: () => void }) {
  const holder = useRef<HTMLDivElement | null>(null);
  const [cfg, setCfg] = useState<{ bot_username: string; ready: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [widgetMissing, setWidgetMissing] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .webConfig()
      .then((c) => alive && setCfg(c))
      .catch(() => alive && setCfg({ bot_username: "", ready: false }));
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (!cfg?.ready || !holder.current) return;
    const w = window as unknown as Record<string, unknown>;
    w.onTelegramAuth = (user: Record<string, unknown>) => {
      setBusy(true);
      setError(null);
      api
        .webAuth(user)
        .then(() => onLogged())
        .catch((e: unknown) => {
          setError(e instanceof Error ? e.message : "Не удалось войти");
          setBusy(false);
        });
    };
    const box = holder.current;
    box.innerHTML = "";
    const script = document.createElement("script");
    script.src = "https://telegram.org/js/telegram-widget.js?22";
    script.async = true;
    script.setAttribute("data-telegram-login", cfg.bot_username);
    script.setAttribute("data-size", "large");
    script.setAttribute("data-radius", "12");
    script.setAttribute("data-request-access", "write");
    script.setAttribute("data-onauth", "onTelegramAuth(user)");
    box.appendChild(script);

    // Если скрипт не загрузился за 6 секунд (домен telegram.org недоступен),
    // показываем подсказку вместо пустого места.
    const timer = window.setTimeout(() => {
      if (!box.querySelector("iframe")) setWidgetMissing(true);
    }, 6000);
    return () => {
      window.clearTimeout(timer);
      delete w.onTelegramAuth;
    };
  }, [cfg, onLogged]);

  return (
    <div
      style={{
        minHeight: "100dvh",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        padding: "32px 24px calc(32px + var(--safe-bottom))",
        background: "var(--bg)",
        color: "var(--text)",
      }}
    >
      <div style={{ maxWidth: 420, width: "100%", margin: "0 auto", textAlign: "center" }}>
        <div
          style={{
            width: 64,
            height: 64,
            margin: "0 auto 16px",
            borderRadius: 20,
            background: "var(--brand-leaf)",
            color: "#fff",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <ShieldCheck size={34} weight="duotone" />
        </div>
        <h1 style={{ fontSize: 24, fontWeight: 800, margin: "0 0 8px" }}>Магазин RawFerma</h1>
        <p className="muted" style={{ margin: "0 0 24px", fontSize: 15, lineHeight: 1.45 }}>
          Войдите через Telegram — так мы узнаем, кто вы, и покажем ваши заказы.
          Никаких паролей и почты.
        </p>

        {cfg === null ? <div className="muted">Загружаем…</div> : null}

        {cfg && !cfg.ready ? (
          <div className="card" style={{ padding: 16, textAlign: "left", fontSize: 14 }}>
            Вход через браузер пока не настроен: не удалось получить имя бота.
            Откройте магазин из Telegram или MAX — там вход происходит сам.
          </div>
        ) : null}

        {cfg?.ready ? <div ref={holder} style={{ display: "flex", justifyContent: "center" }} /> : null}

        {busy ? <div className="muted" style={{ marginTop: 12 }}>Проверяем вход…</div> : null}

        {error ? (
          <div role="alert" style={{ color: "var(--danger)", fontSize: 14, marginTop: 12 }}>
            {error}
          </div>
        ) : null}

        {widgetMissing && !busy ? (
          <div className="card stack" style={{ padding: 16, gap: 10, marginTop: 16, textAlign: "left" }}>
            <div className="row" style={{ gap: 8 }}>
              <TelegramLogo size={20} weight="duotone" color="var(--brand-leaf)" />
              <b>Кнопка входа не загрузилась</b>
            </div>
            <div className="muted" style={{ fontSize: 14, lineHeight: 1.45 }}>
              Обычно это значит, что сайт telegram.org недоступен из вашей сети.
              Откройте магазин из самого Telegram или MAX — там вход происходит
              автоматически, без кнопки.
            </div>
            <Button
              variant="secondary"
              onClick={() => window.location.reload()}
            >
              Попробовать снова
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
