import type { ReactNode } from "react";

interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}

export function EmptyState({ icon, title, description, action }: EmptyStateProps) {
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        textAlign: "center",
        gap: 10,
        padding: "40px 24px",
        color: "var(--text-muted)",
      }}
    >
      {icon ? (
        <div style={{ color: "var(--primary)", opacity: 0.85, marginBottom: 4 }}>{icon}</div>
      ) : null}
      <div style={{ fontSize: 16, fontWeight: 700, color: "var(--text)" }}>{title}</div>
      {description ? <div style={{ fontSize: 14, maxWidth: 280 }}>{description}</div> : null}
      {action ? <div style={{ marginTop: 8 }}>{action}</div> : null}
    </div>
  );
}
