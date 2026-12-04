import type { CSSProperties, ReactNode } from "react";
import { hapticImpact } from "../lib/host";

interface ListRowProps {
  onClick?: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  right?: ReactNode;
  left?: ReactNode;
  style?: CSSProperties;
}

export function ListRow({ onClick, title, subtitle, right, left, style }: ListRowProps) {
  const content = (
    <>
      {left}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>{title}</div>
        {subtitle ? (
          <div style={{ fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>{subtitle}</div>
        ) : null}
      </div>
      {right}
    </>
  );

  if (onClick) {
    return (
      <button
        type="button"
        className="pressable"
        onClick={() => {
          hapticImpact("light");
          onClick();
        }}
        style={{
          display: "flex",
          alignItems: "center",
          gap: 12,
          width: "100%",
          minHeight: 60,
          padding: "12px 14px",
          textAlign: "left",
          border: 0,
          background: "var(--surface)",
          color: "inherit",
          cursor: "pointer",
          ...style,
        }}
      >
        {content}
      </button>
    );
  }

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 12,
        width: "100%",
        minHeight: 60,
        padding: "12px 14px",
        background: "var(--surface)",
        ...style,
      }}
    >
      {content}
    </div>
  );
}
