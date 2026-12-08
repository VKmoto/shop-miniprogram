import {
  useId,
  useState,
  type ChangeEvent,
  type CSSProperties,
  type KeyboardEvent,
} from "react";

type InputMode =
  | "none"
  | "text"
  | "decimal"
  | "numeric"
  | "tel"
  | "search"
  | "email"
  | "url";

interface BaseProps {
  label: string;
  hint?: string;
  error?: string | null;
  required?: boolean;
  /** Client-side validator run on blur (inline validation after blur). */
  validate?: (value: string) => string | null;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  autoComplete?: string;
  disabled?: boolean;
  inputMode?: InputMode;
  maxLength?: number;
  multiline?: boolean;
  rows?: number;
  type?: string;
  /** Перехват клавиш (например Enter для поиска, чтобы не сабмитить форму). */
  onKeyDown?: (e: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
  /** Вызывается после ухода из поля (например, чтобы сохранить правку). */
  onBlur?: () => void;
}

export function Field({
  label,
  hint,
  error: externalError,
  required,
  validate,
  value,
  onChange,
  placeholder,
  autoComplete,
  disabled,
  inputMode,
  maxLength,
  multiline,
  rows,
  type,
  onKeyDown,
  onBlur,
}: BaseProps) {
  const id = useId();
  const [touched, setTouched] = useState(false);
  const [blurError, setBlurError] = useState<string | null>(null);

  const error = externalError ?? (touched ? blurError : null);

  const handleBlur = () => {
    setTouched(true);
    if (validate) setBlurError(validate(value));
    onBlur?.();
  };

  const handleChange = (
    e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
  ) => onChange(e.target.value);

  const style = inputStyle(!!error, !!multiline);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <label
        htmlFor={id}
        style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}
      >
        {label}
        {required ? <span style={{ color: "var(--danger)" }}> *</span> : null}
      </label>
      {multiline ? (
        <textarea
          id={id}
          value={value}
          onChange={handleChange}
          onBlur={handleBlur}
          placeholder={placeholder}
          autoComplete={autoComplete}
          disabled={disabled}
          maxLength={maxLength}
          rows={rows ?? 3}
          onKeyDown={onKeyDown}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-err` : hint ? `${id}-hint` : undefined}
          style={style}
        />
      ) : (
        <input
          id={id}
          type={type ?? "text"}
          value={value}
          onChange={handleChange}
          onBlur={handleBlur}
          placeholder={placeholder}
          autoComplete={autoComplete}
          disabled={disabled}
          inputMode={inputMode}
          maxLength={maxLength}
          onKeyDown={onKeyDown}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-err` : hint ? `${id}-hint` : undefined}
          style={style}
        />
      )}
      {error ? (
        <span id={`${id}-err`} style={{ color: "var(--danger)", fontSize: 12 }}>
          {error}
        </span>
      ) : hint ? (
        <span id={`${id}-hint`} style={{ color: "var(--text-muted)", fontSize: 12 }}>
          {hint}
        </span>
      ) : null}
    </div>
  );
}

function inputStyle(hasError: boolean, multiline: boolean): CSSProperties {
  return {
    width: "100%",
    minHeight: 48,
    padding: "12px 14px",
    fontSize: 16,
    borderRadius: "var(--radius-sm)",
    border: `1px solid ${hasError ? "var(--danger)" : "var(--border)"}`,
    background: "var(--surface)",
    color: "var(--text)",
    outline: "none",
    resize: multiline ? "vertical" : "none",
    lineHeight: 1.4,
  };
}
