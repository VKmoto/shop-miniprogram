import { Minus, Plus } from "@phosphor-icons/react";
import type { CSSProperties } from "react";
import { hapticImpact } from "../lib/host";

interface StepperProps {
  value: number;
  onChange: (next: number) => void;
  min?: number;
  max?: number;
  disabled?: boolean;
  label?: string;
}

export function Stepper({
  value,
  onChange,
  min = 1,
  max = 999,
  disabled = false,
  label,
}: StepperProps) {
  const dec = () => {
    if (value > min) {
      hapticImpact("light");
      onChange(value - 1);
    }
  };
  const inc = () => {
    if (value < max) {
      hapticImpact("light");
      onChange(value + 1);
    }
  };

  const btnStyle = (enabled: boolean): CSSProperties => ({
    width: 48,
    height: 48,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    border: "1px solid var(--border)",
    background: "var(--surface-2)",
    color: enabled ? "var(--text)" : "var(--text-muted)",
    borderRadius: "var(--radius-sm)",
    cursor: enabled ? "pointer" : "default",
  });

  return (
    <div
      className="row"
      style={{ gap: 4 }}
      role="group"
      aria-label={label ?? "Количество"}
    >
      <button
        type="button"
        className="pressable"
        onClick={dec}
        disabled={disabled || value <= min}
        aria-label="Уменьшить"
        style={btnStyle(!disabled && value > min)}
      >
        <Minus size={18} weight="bold" />
      </button>
      <span
        aria-live="polite"
        style={{
          minWidth: 44,
          textAlign: "center",
          fontVariantNumeric: "tabular-nums",
          fontWeight: 700,
          fontSize: 16,
        }}
      >
        {value}
      </span>
      <button
        type="button"
        className="pressable"
        onClick={inc}
        disabled={disabled || value >= max}
        aria-label="Увеличить"
        style={btnStyle(!disabled && value < max)}
      >
        <Plus size={18} weight="bold" />
      </button>
    </div>
  );
}
