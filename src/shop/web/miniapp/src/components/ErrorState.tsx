import { WarningCircle, ArrowsClockwise } from "@phosphor-icons/react";
import { Button } from "./Button";
import { t } from "../lib/i18n";

interface ErrorStateProps {
  title?: string;
  message: string;
  fatal?: boolean;
  onRetry?: () => void;
}

export function ErrorState({ title, message, fatal, onRetry }: ErrorStateProps) {
  return (
    <div
      role="alert"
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
      <WarningCircle size={40} weight="duotone" color="var(--danger)" />
      <div style={{ fontSize: 16, fontWeight: 700, color: "var(--text)" }}>
        {title ?? t("app.error_state.29")}
      </div>
      <div style={{ fontSize: 14, maxWidth: 300 }}>{message}</div>
      {!fatal && onRetry ? (
        <div style={{ marginTop: 8 }}>
          <Button
            variant="secondary"
            icon={<ArrowsClockwise size={18} weight="bold" />}
            onClick={onRetry}
          >
            {t("app.error_state.30")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
