import { useId, type CSSProperties, type ChangeEvent } from "react";

interface Option {
  value: string;
  label: string;
}

interface SelectFieldProps {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: Option[];
  hint?: string;
  disabled?: boolean;
  /** Показать звёздочку обязательного поля. */
  required?: boolean;
  /** Пустая строка-опция «не выбрано» с этим текстом (например «Без раздела»). */
  emptyLabel?: string;
}

/** Нативный <select> в той же оболочке, что Field: единый вид форм админки. */
export function SelectField({
  label,
  value,
  onChange,
  options,
  hint,
  disabled,
  required,
  emptyLabel,
}: SelectFieldProps) {
  const id = useId();
  const handleChange = (e: ChangeEvent<HTMLSelectElement>) => onChange(e.target.value);
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <label
        htmlFor={id}
        style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}
      >
        {label}
        {required ? <span style={{ color: "var(--danger)" }}> *</span> : null}
      </label>
      <select
        id={id}
        value={value}
        onChange={handleChange}
        disabled={disabled}
        style={selectStyle()}
      >
        {emptyLabel !== undefined ? <option value="">{emptyLabel}</option> : null}
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      {hint ? (
        <span style={{ color: "var(--text-muted)", fontSize: 12 }}>{hint}</span>
      ) : null}
    </div>
  );
}

function selectStyle(): CSSProperties {
  return {
    width: "100%",
    minHeight: 48,
    padding: "12px 14px",
    fontSize: 16,
    borderRadius: "var(--radius-sm)",
    border: "1px solid var(--border)",
    background: "var(--surface)",
    color: "var(--text)",
    outline: "none",
    lineHeight: 1.4,
  };
}
