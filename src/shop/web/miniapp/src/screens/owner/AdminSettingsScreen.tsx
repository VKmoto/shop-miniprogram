import { useState } from "react";
import { Plus, Trash } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import type { DeliveryOption } from "../../lib/types";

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

function Body({ initial, onSaved }: { initial: { n_days_reminder: number; retention_days: number; delivery_options: DeliveryOption[] }; onSaved: () => void }) {
  const [nDays, setNDays] = useState(String(initial.n_days_reminder));
  const [retention, setRetention] = useState(String(initial.retention_days));
  const [options, setOptions] = useState<DeliveryOption[]>(initial.delivery_options);
  const [busy, setBusy] = useState(false);

  const valid = /^\d+$/.test(nDays) && /^\d+$/.test(retention);

  const save = async () => {
    if (!valid || busy) return;
    setBusy(true);
    try {
      await api.ownerPatchSettings({
        n_days_reminder: Number(nDays),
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
      <div className="card stack" style={{ padding: 14, gap: 12 }}>
        <Field label="Напоминание через (дней)" inputMode="numeric" value={nDays} onChange={setNDays} />
        <Field label="Хранение (дней)" inputMode="numeric" value={retention} onChange={setRetention} />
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
