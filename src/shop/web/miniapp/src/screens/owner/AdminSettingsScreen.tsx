import { useState } from "react";
import { Plus, Trash, Bell, Clock, CalendarDots } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import type { DeliveryOption, OwnerSettings, ReminderUnit } from "../../lib/types";

export function AdminSettingsScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerSettings(), []);
  return (
    <AdminShell title="Настройки" back>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonText lines={6} />}
        empty={() => <div className="muted">Нет настроек</div>}
        content={(s) => <Body key="settings" initial={s} onSaved={reload} />} />
    </AdminShell>
  );
}

function Body({ initial, onSaved }: { initial: OwnerSettings; onSaved: () => void }) {
  const [remValue, setRemValue] = useState(String(initial.reminder_value ?? 4));
  const [remUnit, setRemUnit] = useState<ReminderUnit>(
    initial.reminder_unit === "days" ? "days" : "hours",
  );
  const [retention, setRetention] = useState(String(initial.retention_days));
  const [options, setOptions] = useState<DeliveryOption[]>(initial.delivery_options);
  const [busy, setBusy] = useState(false);

  const remOk = /^\d+$/.test(remValue) && Number(remValue) >= 1;
  const valid = remOk && /^\d+$/.test(retention);

  const save = async () => {
    if (!valid || busy) return;
    setBusy(true);
    try {
      await api.ownerPatchSettings({
        reminder_value: Number(remValue),
        reminder_unit: remUnit,
        retention_days: Number(retention),
        delivery_options: options,
      });
      hapticNotify("success");
      onSaved();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  const update = (i: number, patch: Partial<DeliveryOption>) =>
    setOptions((opts) => opts.map((o, j) => (j === i ? { ...o, ...patch } : o)));

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* Напоминание: владелица сама выбирает единицу — часы или дни. */}
      <div className="card stack" style={{ padding: 14, gap: 12 }}>
        <div className="row" style={{ gap: 8 }}>
          <Bell size={18} weight="duotone" color="var(--brand-leaf)" />
          <div className="section-title" style={{ marginBottom: 0 }}>
            Напоминание о неотвеченном заказе
          </div>
        </div>
        <div className="muted" style={{ fontSize: 13, marginTop: -4 }}>
          Если покупатель написал, а вы не ответили — бот пришлёт напоминание.
        </div>
        <div className="row" style={{ gap: 10, alignItems: "flex-end" }}>
          <div style={{ flex: 1 }}>
            <Field
              label="Через"
              inputMode="numeric"
              value={remValue}
              onChange={setRemValue}
              error={remOk ? null : "Целое число от 1"}
            />
          </div>
          <div
            role="radiogroup"
            aria-label="Единица интервала"
            style={{
              display: "flex",
              border: "1px solid var(--border)",
              borderRadius: "var(--radius-sm)",
              overflow: "hidden",
              marginBottom: remOk ? 0 : 22,
            }}
          >
            {(
              [
                { key: "hours", label: "часов", Icon: Clock },
                { key: "days", label: "дней", Icon: CalendarDots },
              ] as const
            ).map(({ key, label, Icon }) => {
              const active = remUnit === key;
              return (
                <button
                  key={key}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => setRemUnit(key)}
                  className="pressable"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 6,
                    minHeight: 48,
                    padding: "0 14px",
                    border: 0,
                    background: active ? "var(--primary)" : "var(--surface)",
                    color: active ? "var(--primary-contrast)" : "var(--text-muted)",
                    fontWeight: 650,
                    fontSize: 14,
                    cursor: "pointer",
                    touchAction: "manipulation",
                  }}
                >
                  <Icon size={16} weight={active ? "fill" : "regular"} />
                  {label}
                </button>
              );
            })}
          </div>
        </div>
        <Field label="Хранение заказов (дней)" inputMode="numeric" value={retention} onChange={setRetention} />
      </div>

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="row row--between" style={{ marginBottom: 4 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>Доставки</div>
          <Button size="sm" variant="secondary" icon={<Plus size={16} />}
            onClick={() => setOptions((o) => [...o, { id: `opt-${Date.now()}`, label: "", approx_price: "", note: "" }])}>
            Добавить
          </Button>
        </div>
        {options.length === 0 ? <div className="muted" style={{ fontSize: 14 }}>Нет вариантов доставки</div> : null}
        {options.map((o, i) => (
          <div key={o.id} className="card stack" style={{ padding: 12, gap: 8, background: "var(--surface-2)" }}>
            <Field label="Название" value={o.label} onChange={(v) => update(i, { label: v })} />
            <Field label="Ориентировочная цена" inputMode="decimal" value={o.approx_price} onChange={(v) => update(i, { approx_price: v })} />
            <Field label="Примечание" value={o.note ?? ""} onChange={(v) => update(i, { note: v })} />
            <button type="button" className="pressable" style={{ alignSelf: "flex-start", display: "inline-flex", alignItems: "center", gap: 6, minHeight: 44, padding: "0 10px", border: 0, background: "transparent", color: "var(--danger)", fontWeight: 600, cursor: "pointer" }}
              onClick={() => setOptions((opts) => opts.filter((_, j) => j !== i))}>
              <Trash size={16} /> Удалить
            </button>
          </div>
        ))}
      </div>

      <Button block size="lg" disabled={!valid || busy} loading={busy} onClick={() => void save()}>Сохранить</Button>
    </div>
  );
}
