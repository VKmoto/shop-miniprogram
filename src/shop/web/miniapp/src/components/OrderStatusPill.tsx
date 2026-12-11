import type { OrderStatus } from "../lib/types";
import { t } from "../lib/i18n";

const STATUS_TOKENS: Record<OrderStatus, { bg: string; fg: string }> = {
  new: { bg: "var(--status-new-bg)", fg: "var(--status-new-fg)" },
  approved: { bg: "var(--status-approved-bg)", fg: "var(--status-approved-fg)" },
  assembling: { bg: "var(--status-assembling-bg)", fg: "var(--status-assembling-fg)" },
  shipped: { bg: "var(--status-shipped-bg)", fg: "var(--status-shipped-fg)" },
  completed: { bg: "var(--status-completed-bg)", fg: "var(--status-completed-fg)" },
  cancelled: { bg: "var(--status-cancelled-bg)", fg: "var(--status-cancelled-fg)" },
};

export const STATUS_LABELS: Record<OrderStatus, string> = {
  new: t("app.order_status_pill.32"),
  approved: t("app.order_status_pill.33"),
  assembling: t("app.order_status_pill.34"),
  shipped: t("app.order_status_pill.35"),
  completed: t("app.order_status_pill.36"),
  cancelled: t("app.order_status_pill.37"),
};

interface Props {
  status: OrderStatus;
  label?: string;
}

export function OrderStatusPill({ status, label }: Props) {
  const tokens = STATUS_TOKENS[status] ?? { bg: "var(--surface-2)", fg: "var(--text-muted)" };
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        padding: "4px 10px",
        borderRadius: 999,
        background: tokens.bg,
        color: tokens.fg,
        fontSize: 12,
        fontWeight: 700,
        whiteSpace: "nowrap",
      }}
    >
      {label ?? STATUS_LABELS[status] ?? status}
    </span>
  );
}
