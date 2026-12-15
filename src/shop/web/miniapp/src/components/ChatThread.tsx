/* Чат заказа внутри мини-аппа (Этап «чат»). Один компонент на обе стороны:
   `me` решает, чьи сообщения прижимаются вправо. Обновление — polling (в webview
   WebSocket ненадёжен), отправка — POST. Реализованы все 4 состояния (DESIGN.md §4):
   loading (скелетон) / empty / error+retry / content. Никаких эмодзи-иконок. */

import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import {
  ChatCenteredDots,
  ImageSquare,
  PaperPlaneRight,
  Receipt,
  Trash,
} from "@phosphor-icons/react";
import { api, ApiRequestError } from "../lib/api";
import { formatDateTimeShort } from "../lib/format";
import { hapticNotify } from "../lib/host";
import { Button } from "./Button";
import { ErrorState } from "./ErrorState";
import { SkeletonText } from "./Skeleton";
import type { ChatMessage } from "../lib/types";
import { t } from "../lib/i18n";

interface ChatThreadProps {
  /** Полный номер заказа (как в БД, может начинаться с «#»). */
  number: string;
  /** Кто «я»: покупатель или владелица — задаёт выравнивание пузырей и кнопку оплаты. */
  me: "buyer" | "owner";
  /** Развернуть на всю высоту экрана (экран чата). По умолчанию — блок в ленте. */
  fill?: boolean;
}

/** Интервал опроса новых сообщений, мс. */
const POLL_MS = 5000;
/** Как часто максимум автоматически прокручивать к свежему сообщению (мс).
    Владелица попросила не дёргать экран: раз в три минуты достаточно. */
const AUTOSCROLL_MS = 3 * 60 * 1000;

export function ChatThread({ number, me, fill = false }: ChatThreadProps) {
  const [messages, setMessages] = useState<ChatMessage[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  // Прокручиваем ТОЛЬКО список сообщений. scrollIntoView() здесь нельзя:
  // он двигает и саму страницу, из-за чего экран заказа «залипал» — после
  // ручной прокрутки его возвращало назад (опрос раз в 5 секунд дёргал эффект).
  const listRef = useRef<HTMLDivElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const seq = useRef(0);

  const load = useCallback(
    async (opts: { silent?: boolean } = {}) => {
      if (!opts.silent) {
        setLoading(true);
        setError(null);
      }
      const my = ++seq.current;
      try {
        const res = await api.orderMessages(number);
        if (my === seq.current) {
          setMessages(res.messages);
          setError(null);
        }
      } catch (e) {
        if (my === seq.current && !opts.silent) {
          setError(
            e instanceof ApiRequestError && e.message
              ? e.message
              : t("app.chat_thread.11"),
          );
        }
      } finally {
        if (my === seq.current) setLoading(false);
      }
    },
    [number],
  );

  // Первичная загрузка + опрос, пока экран виден.
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load({ silent: true });
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  // Прокрутка к последнему сообщению — только когда это уместно.
  // Раньше эффект дёргался на каждый опрос (раз в 5 с) и «тянул» экран вниз,
  // даже если человек читал историю выше. Теперь:
  //  • при первом открытии чата — сразу вниз (надо видеть свежее);
  //  • дальше — только если пользователь и так стоит у нижнего края;
  //  • плюс не чаще, чем раз в AUTOSCROLL_MS, чтобы не дёргать во время чтения.
  const nearBottom = useRef(true);
  const lastAutoScroll = useRef(0);
  const opened = useRef(false);

  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const onScroll = () => {
      nearBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const now = Date.now();
    const first = !opened.current && !loading;
    if (first) opened.current = true;
    if (!first) {
      // не первый показ: уважаем чтение истории и ограничиваем частоту
      if (!nearBottom.current) return;
      if (now - lastAutoScroll.current < AUTOSCROLL_MS) return;
    }
    lastAutoScroll.current = now;
    el.scrollTop = el.scrollHeight;
    nearBottom.current = true;
  }, [messages, loading]);

  const append = useCallback((m: ChatMessage) => {
    setMessages((prev) => {
      if (!prev) return [m];
      if (prev.some((x) => x.id === m.id)) return prev;
      return [...prev, m];
    });
    // Своё отправленное сообщение показываем сразу — здесь прокрутка уместна
    // всегда (человек только что написал и ждёт видеть свой пузырь).
    const el = listRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
      nearBottom.current = true;
      lastAutoScroll.current = Date.now();
    }
  }, []);

  const send = useCallback(async () => {
    const text = draft.trim();
    if (!text || busy) return;
    setBusy(true);
    try {
      const m = await api.orderSendMessage(number, text);
      append(m);
      setDraft("");
      hapticNotify("success");
    } catch (e) {
      hapticNotify("error");
      if (e instanceof ApiRequestError && e.message) alert(e.message);
    } finally {
      setBusy(false);
    }
  }, [append, busy, draft, number]);

  const removeMessage = useCallback(
    async (id: string) => {
      if (busy) return;
      if (!window.confirm(t("app.chat_thread.delete_confirm"))) return;
      setBusy(true);
      try {
        await api.orderDeleteMessage(number, id);
        setMessages((prev) => (prev ? prev.filter((m) => m.id !== id) : prev));
        hapticNotify("success");
      } catch (e) {
        hapticNotify("error");
        if (e instanceof ApiRequestError && e.message) alert(e.message);
      } finally {
        setBusy(false);
      }
    },
    [busy, number],
  );

  const sendPayment = useCallback(async () => {
    if (busy) return;
    setBusy(true);
    try {
      const m = await api.ownerSendPaymentDetails(number);
      append(m);
      hapticNotify("success");
    } catch (e) {
      hapticNotify("error");
      if (e instanceof ApiRequestError && e.message) alert(e.message);
    } finally {
      setBusy(false);
    }
  }, [append, busy, number]);

  const sendPhoto = useCallback(
    async (file: File) => {
      if (busy) return;
      setBusy(true);
      try {
        const m = await api.orderSendPhoto(number, file);
        append(m);
        hapticNotify("success");
      } catch (e) {
        hapticNotify("error");
        if (e instanceof ApiRequestError && e.message) alert(e.message);
      } finally {
        setBusy(false);
        if (fileRef.current) fileRef.current.value = "";
      }
    },
    [append, busy, number],
  );

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter — отправить, Shift+Enter — перенос строки (удобно на десктопе).
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void send();
    }
  };

  let body: ReactNode;
  if (loading) {
    body = (
      <div style={{ padding: 16 }}>
        <SkeletonText lines={4} />
      </div>
    );
  } else if (error) {
    body = (
      <ErrorState message={error} onRetry={() => void load()} />
    );
  } else if (!messages || messages.length === 0) {
    body = (
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 8,
          padding: "36px 24px",
          textAlign: "center",
          color: "var(--text-muted)",
        }}
      >
        <ChatCenteredDots size={36} weight="duotone" color="var(--primary)" />
        <div style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>
          {t("app.chat_thread.12")}
        </div>
        <div style={{ fontSize: 13, maxWidth: 260 }}>
          {t("app.chat_thread.13")}
        </div>
      </div>
    );
  } else {
    body = (
      <div
        role="log"
        aria-live="polite"
        style={{
          display: "flex",
          flexDirection: "column",
          gap: 8,
          padding: 16,
        }}
      >
        {messages.map((m) =>
          m.is_system ? (
            <SystemBubble key={m.id} text={m.text} createdAt={m.created_at} />
          ) : (
            <Bubble
              key={m.id}
              text={m.text}
              photoUrl={m.photo_url}
              mine={m.author === me}
              createdAt={m.created_at}
              onDelete={m.author === me ? () => void removeMessage(m.id) : undefined}
            />
          ),
        )}
      </div>
    );
  }

  return (
    <div
      className="card"
      style={{
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
        ...(fill ? { flex: 1, minHeight: 0 } : {}),
      }}
    >
      {/* Один прокручиваемый контейнер на весь чат: вложенные скроллы и
          overscroll-behavior: contain раньше мешали листать экран — жест
          «залипал» на чате и страница не двигалась. */}
      <div
        ref={listRef}
        style={
          fill
            ? { flex: 1, minHeight: 0, overflowY: "auto" }
            : { minHeight: 120, maxHeight: "46vh", overflowY: "auto" }
        }
      >
        {body}
      </div>

      {/* Поле ввода */}
      <div
        style={{
          borderTop: "1px solid var(--border)",
          padding: "10px 12px",
          display: "flex",
          flexDirection: "column",
          gap: 8,
          background: "var(--surface)",
        }}
      >
        {me === "owner" ? (
          <Button
            variant="secondary"
            size="sm"
            icon={<Receipt size={16} weight="duotone" />}
            disabled={busy}
            onClick={() => void sendPayment()}
            style={{ alignSelf: "flex-start" }}
          >
            {t("app.chat_thread.14")}
          </Button>
        ) : null}
        <div style={{ display: "flex", alignItems: "flex-end", gap: 8 }}>
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            aria-label={t("app.chat_thread.15")}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void sendPhoto(f);
            }}
            style={{ display: "none" }}
          />
          <button
            type="button"
            aria-label={t("app.chat_thread.15")}
            disabled={busy}
            onClick={() => fileRef.current?.click()}
            className="pressable"
            style={{
              width: 48,
              height: 48,
              flexShrink: 0,
              border: 0,
              borderRadius: "var(--radius-sm)",
              background: "var(--surface-2)",
              color: "var(--text-muted)",
              cursor: busy ? "default" : "pointer",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              touchAction: "manipulation",
            }}
          >
            <ImageSquare size={20} weight="duotone" />
          </button>
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKey}
            placeholder={t("app.chat_thread.16")}
            rows={1}
            maxLength={4000}
            aria-label={t("app.chat_thread.17")}
            style={{
              flex: 1,
              minHeight: 48,
              maxHeight: 120,
              padding: "12px 14px",
              fontSize: 16,
              borderRadius: "var(--radius-sm)",
              border: "1px solid var(--border)",
              background: "var(--bg)",
              color: "var(--text)",
              resize: "none",
              lineHeight: 1.4,
            }}
          />
          <button
            type="button"
            aria-label={t("app.chat_thread.18")}
            disabled={busy || draft.trim().length === 0}
            onClick={() => void send()}
            className="pressable"
            style={{
              width: 48,
              height: 48,
              flexShrink: 0,
              border: 0,
              borderRadius: "var(--radius-sm)",
              background:
                busy || draft.trim().length === 0 ? "var(--surface-2)" : "var(--primary)",
              color:
                busy || draft.trim().length === 0 ? "var(--text-muted)" : "var(--primary-contrast)",
              cursor: busy || draft.trim().length === 0 ? "default" : "pointer",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              touchAction: "manipulation",
            }}
          >
            {busy ? (
              <span
                aria-hidden
                style={{
                  width: 20,
                  height: 20,
                  borderRadius: "50%",
                  border: "2px solid var(--text-muted)",
                  borderTopColor: "transparent",
                  display: "inline-block",
                  animation: "spin 0.7s linear infinite",
                }}
              />
            ) : (
              <PaperPlaneRight size={20} weight="fill" />
            )}
          </button>
        </div>
      </div>
    </div>
  );
}

function Bubble({ text, photoUrl, mine, createdAt, onDelete }: {
  text: string; photoUrl?: string; mine: boolean; createdAt: string; onDelete?: () => void;
}) {
  return (
    <div style={{ display: "flex", justifyContent: mine ? "flex-end" : "flex-start" }}>
      <div
        style={{
          maxWidth: "78%",
          padding: "10px 12px",
          borderRadius: "var(--radius-2)",
          borderTopRightRadius: mine ? 4 : "var(--radius-2)",
          borderTopLeftRadius: mine ? "var(--radius-2)" : 4,
          background: mine ? "var(--primary)" : "var(--surface-2)",
          color: mine ? "var(--primary-contrast)" : "var(--text)",
          border: mine ? "none" : "1px solid var(--border)",
          fontSize: 15,
          lineHeight: 1.4,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}
      >
        {photoUrl ? (
          <img
            src={photoUrl}
            alt={text || t("app.chat_thread.19")}
            loading="lazy"
            style={{
              display: "block",
              width: "100%",
              maxWidth: 260,
              borderRadius: "var(--radius-1)",
              marginBottom: text ? 6 : 0,
            }}
          />
        ) : null}
        {text}
        <div
          style={{
            marginTop: 4,
            fontSize: 11,
            opacity: 0.7,
            display: "flex",
            alignItems: "center",
            justifyContent: "flex-end",
            gap: 8,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          <span>{formatDateTimeShort(createdAt)}</span>
          {onDelete ? (
            <button
              type="button"
              aria-label={t("app.chat_thread.delete")}
              title={t("app.chat_thread.delete")}
              onClick={onDelete}
              style={{
                border: 0,
                background: "transparent",
                color: "inherit",
                padding: 2,
                display: "inline-flex",
                alignItems: "center",
                cursor: "pointer",
                opacity: 0.85,
              }}
            >
              <Trash size={13} />
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function SystemBubble({ text, createdAt }: { text: string; createdAt: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "center" }}>
      <div
        style={{
          maxWidth: "92%",
          padding: "10px 12px",
          borderRadius: "var(--radius-2)",
          background: "var(--bg)",
          border: "1px dashed var(--border)",
          color: "var(--text)",
          fontSize: 13,
          lineHeight: 1.45,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}
      >
        {text}
        <div
          style={{ marginTop: 4, fontSize: 11, color: "var(--text-muted)", textAlign: "right" }}
        >
          {formatDateTimeShort(createdAt)}
        </div>
      </div>
    </div>
  );
}
