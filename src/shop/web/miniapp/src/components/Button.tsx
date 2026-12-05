import type { ButtonHTMLAttributes, CSSProperties, ReactNode } from "react";
import { hapticImpact } from "../lib/host";

type Variant = "primary" | "secondary" | "ghost" | "danger" | "brand";
type Size = "md" | "lg" | "sm";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  block?: boolean;
  loading?: boolean;
  icon?: ReactNode;
}

const VARIANTS: Record<Variant, { bg: string; fg: string; border: string }> = {
  primary: { bg: "var(--primary)", fg: "var(--primary-contrast)", border: "transparent" },
  brand: { bg: "var(--brand-leaf)", fg: "#FFFFFF", border: "transparent" },
  secondary: { bg: "var(--surface)", fg: "var(--text)", border: "var(--border)" },
  ghost: { bg: "transparent", fg: "var(--text)", border: "transparent" },
  danger: { bg: "var(--danger)", fg: "#FFFFFF", border: "transparent" },
};

// CSSProperties (а не CSS-строка): объект корректно раскрывается в style;
// раньше строка «раскрывалась» в индексные ключи и размеры не применялись.
const SIZES: Record<Size, CSSProperties> = {
  sm: { padding: "8px 12px", fontSize: 13, minHeight: 40 },
  md: { padding: "0 16px", fontSize: 15, minHeight: 48 },
  lg: { padding: "0 20px", fontSize: 16, minHeight: 52 },
};

export function Button({
  variant = "primary",
  size = "md",
  block = false,
  loading = false,
  icon,
  children,
  disabled,
  onClick,
  style,
  ...rest
}: ButtonProps) {
  const v = VARIANTS[variant];
  return (
    <button
      {...rest}
      disabled={disabled || loading}
      onClick={(e) => {
        if (disabled || loading) return;
        hapticImpact("light");
        onClick?.(e);
      }}
      className="pressable"
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        gap: 8,
        width: block ? "100%" : undefined,
        borderRadius: "var(--radius)",
        border: `1px solid ${v.border}`,
        background: v.bg,
        color: v.fg,
        fontWeight: 650,
        cursor: disabled || loading ? "default" : "pointer",
        opacity: disabled ? 0.5 : 1,
        WebkitTapHighlightColor: "transparent",
        ...SIZES[size],
        ...style,
      }}
    >
      {loading ? <Spinner color={v.fg} /> : icon}
      {children}
    </button>
  );
}

function Spinner({ color }: { color: string }) {
  return (
    <span
      aria-hidden
      style={{
        width: 16,
        height: 16,
        borderRadius: "50%",
        border: `2px solid ${color}`,
        borderTopColor: "transparent",
        display: "inline-block",
        animation: "spin 0.7s linear infinite",
      }}
    />
  );
}
