import { useId, useState, type ReactNode } from "react";
import { CaretDown } from "@phosphor-icons/react";
import { t } from "../lib/i18n";

interface SettingsSectionProps {
  /** Заголовок секции (короткий — это строка гармошки). */
  title: string;
  /** Иконка секции; та же семья Phosphor, что и в остальном интерфейсе. */
  icon: ReactNode;
  /** Пояснение под заголовком: видно всегда, даже при свёрнутой секции. */
  hint?: string;
  /** Короткая сводка справа (например «2 варианта»), обновляется на лету. */
  badge?: string;
  /** Открыта по умолчанию: только для секции с полями, которые правят чаще. */
  defaultOpen?: boolean;
  /** Есть несохранённые изменения: показываем янтарную точку у заголовка. */
  dirty?: boolean;
  children: ReactNode;
}

/**
 * Секция настроек в виде гармошки: заголовок с иконкой и стрелкой, под ним —
 * сворачиваемое содержимое.
 *
 * Зачем: раньше экран настроек был простынёй из карточек — владельца утомляло
 * одно длинное полотно. Теперь по умолчанию видно только заголовки разделов,
 * человек раскрывает тот, который хочет править.
 *
 * Открытие анимируется/grid-строками (0fr → 1fr): это не двигает layout
 * соседних секций рывком. При prefers-reduced-motion переход глобально
 * обнуляется в tokens.css — остаётся мгновенное переключение.
 */
export function SettingsSection({
  title,
  icon,
  hint,
  badge,
  defaultOpen = false,
  dirty = false,
  children,
}: SettingsSectionProps) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();

  return (
    <div className="card" style={{ overflow: "hidden" }}>
      <button
        type="button"
        className="pressable"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((v) => !v)}
        style={{
          display: "flex",
          alignItems: "center",
          gap: 12,
          width: "100%",
          minHeight: 56,
          padding: "12px 14px",
          border: 0,
          background: "transparent",
          color: "var(--text)",
          cursor: "pointer",
          textAlign: "left",
        }}
      >
        <span aria-hidden style={{ display: "inline-flex", color: dirty ? "var(--primary)" : "var(--brand-leaf)" }}>
          {icon}
        </span>
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: "block", fontWeight: 700, fontSize: 15 }}>{title}</span>
          {hint ? (
            <span
              style={{
                display: "block",
                fontSize: 12,
                color: "var(--text-muted)",
                marginTop: 2,
                lineHeight: 1.35,
              }}
            >
              {hint}
            </span>
          ) : null}
        </span>
        {dirty ? (
          <span
            aria-label={t("app.admin_settings_screen.dirty_hint")}
            style={{
              flex: "0 0 auto",
              width: 8,
              height: 8,
              borderRadius: "50%",
              background: "var(--primary)",
            }}
          />
        ) : null}
        {badge ? (
          <span
            style={{
              flex: "0 0 auto",
              fontSize: 12,
              fontWeight: 650,
              color: "var(--text-muted)",
              background: "var(--surface-2)",
              borderRadius: 999,
              padding: "3px 9px",
              whiteSpace: "nowrap",
            }}
          >
            {badge}
          </span>
        ) : null}
        <CaretDown
          size={16}
          weight="bold"
          color="var(--text-muted)"
          style={{
            flex: "0 0 auto",
            transform: open ? "rotate(180deg)" : "none",
            transition: "transform 180ms ease",
          }}
        />
      </button>

      <div
        id={bodyId}
        role="region"
        aria-label={title}
        style={{
          display: "grid",
          gridTemplateRows: open ? "1fr" : "0fr",
          transition: "grid-template-rows 200ms ease",
        }}
      >
        <div style={{ overflow: "hidden", minHeight: 0 }}>
          <div className="stack" style={{ padding: "0 14px 14px", gap: 12 }}>
            <div aria-hidden style={{ height: 1, background: "var(--border)" }} />
            {children}
          </div>
        </div>
      </div>
    </div>
  );
}