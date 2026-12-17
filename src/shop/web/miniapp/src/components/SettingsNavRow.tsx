import type { ReactNode } from "react";
import { CaretRight } from "@phosphor-icons/react";

interface SettingsNavRowProps {
  title: string;
  /** Иконка перехода; та же семья Phosphor, что и в остальном интерфейсе. */
  icon: ReactNode;
  hint?: string;
  onClick: () => void;
}

/**
 * Строка перехода в связанный экран (агенты, промо-рассылка).
 *
 * Отделена от настроек намеренно: это не поля формы, а вход в отдельный
 * раздел. Выглядит как строка меню, а не как карточка настройки — так экран
 * настроек не смешивает «поля, которые сохраняются» и «куды можно уйти».
 */
export function SettingsNavRow({ title, icon, hint, onClick }: SettingsNavRowProps) {
  return (
    <button
      type="button"
      className="pressable"
      onClick={onClick}
      style={{
        display: "flex",
        alignItems: "center",
        gap: 12,
        width: "100%",
        minHeight: 56,
        padding: "12px 14px",
        borderRadius: "var(--radius)",
        border: "1px solid var(--border)",
        background: "var(--surface)",
        color: "var(--text)",
        cursor: "pointer",
        textAlign: "left",
      }}
    >
      <span aria-hidden style={{ display: "inline-flex", color: "var(--brand-leaf)" }}>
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
      <CaretRight size={16} weight="bold" color="var(--text-muted)" style={{ flex: "0 0 auto" }} />
    </button>
  );
}