import { useCallback, useEffect, useRef, useState } from "react";
import { ClipboardText, ShieldCheck } from "@phosphor-icons/react";
import { api } from "../lib/api";
import { Button } from "../components/Button";
import { Field } from "../components/Field";

/** Вход в браузерную версию магазина.

   Основной способ — КОД ИЗ БОТА: в MAX-боте есть кнопка «Войти с компьютера»,
   она присылает код и кнопку «Скопировать код». Здесь остаётся вставить код и
   войти. Почему так: страница не может опереться на telegram.org (в РФ он часто
   недоступен), а мессенджер у человека работает.

   Второй способ — Telegram Login Widget: показываем его ниже и только если
   telegram.org вообще загрузился. */
export function LoginScreen({ onLogged }: { onLogged: () => void }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [cfg, setCfg] = useState<{ bot_username: string; ready: boolean } | null>(null);
  const [widgetOk, setWidgetOk] = useState(false);
  const holder = useRef<HTMLDivElement | null>(null);

  const codeOk = /^\d{6}$/.test(code.trim());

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

  // Telegram-виджет: вставляем скрипт и через 6с проверяем, появился ли iframe.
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
    script.setAttribute("data-size", "medium");
    script.setAttribute("data-radius", "12");
    script.setAttribute("data-onauth", "onTelegramAuth(user)");
    box.appendChild(script);
    const timer = window.setTimeout(() => setWidgetOk(!!box.querySelector("iframe")), 6000);
    return () => {
      window.clearTimeout(timer);
      delete w.onTelegramAuth;
    };
  }, [cfg, onLogged]);

  const submit = useCallback(async () => {
    if (!codeOk || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.webAuthCode(code.trim());
      onLogged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Код не подошёл");
      setBusy(false);
    }
  }, [busy, code, codeOk, onLogged]);

  const pasteFromClipboard = useCallback(async () => {
    setNotice(null);
    setError(null);
    try {
      const text = await navigator.clipboard.readText();
      const digits = (text.match(/\d{6}/) ?? [""])[0];
      if (!digits) {
        setNotice("В буфере нет кода — нажмите «Скопировать код» в боте.");
        return;
      }
      setCode(digits);
    } catch {
      setNotice("Браузер не дал доступ к буферу — введите шесть цифр вручную.");
    }
  }, []);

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
      <div style={{ maxWidth: 420, width: "100%", margin: "0 auto" }}>
        <div style={{ textAlign: "center", marginBottom: 20 }}>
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
          <p className="muted" style={{ margin: 0, fontSize: 15, lineHeight: 1.45 }}>
            Войдите по коду из бота — без пароля и почты.
          </p>
        </div>

        <div className="card stack" style={{ padding: 16, gap: 12 }}>
          <Field
            label="Код из бота"
            required
            value={code}
            onChange={(v) => setCode(v.replace(/\D/g, "").slice(0, 6))}
            inputMode="numeric"
            placeholder="Шесть цифр, например 123456"
            hint="Код присылает бот MAX по кнопке «Войти с компьютера»"
            error={code.length > 0 && !codeOk ? "Нужно ровно 6 цифр" : undefined}
          />
          <div className="row" style={{ gap: 8 }}>
            <div style={{ flex: 1 }}>
              <Button
                variant="secondary"
                block
                icon={<ClipboardText size={18} weight="duotone" />}
                onClick={() => void pasteFromClipboard()}
              >
                Вставить
              </Button>
            </div>
            <div style={{ flex: 1 }}>
              <Button
                block
                disabled={!codeOk || busy}
                loading={busy}
                onClick={() => void submit()}
              >
                Войти
              </Button>
            </div>
          </div>
          {notice ? (
            <div className="muted" style={{ fontSize: 13 }}>
              {notice}
            </div>
          ) : null}
          {error ? (
            <div role="alert" style={{ color: "var(--danger)", fontSize: 14 }}>
              {error}
            </div>
          ) : null}
        </div>

        <div className="muted" style={{ fontSize: 13, lineHeight: 1.5, marginTop: 14 }}>
          1. Откройте бота в MAX и нажмите «Войти с компьютера».<br />
          2. В полученном сообщении нажмите «Скопировать код».<br />
          3. Вернитесь сюда, нажмите «Вставить» и «Войти».
        </div>

        {cfg?.ready ? (
          <div style={{ marginTop: 22 }}>
            <div className="muted" style={{ fontSize: 13, textAlign: "center", marginBottom: 8 }}>
              Или войдите через Telegram
            </div>
            <div
              ref={holder}
              style={{ display: "flex", justifyContent: "center", minHeight: widgetOk ? 0 : 8 }}
            />
            {!widgetOk ? (
              <div className="muted" style={{ fontSize: 12, textAlign: "center", marginTop: 6 }}>
                Кнопка Telegram не загрузилась (telegram.org недоступен) — используйте код из бота.
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
