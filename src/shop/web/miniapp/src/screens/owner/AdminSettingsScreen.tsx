import { useState } from "react";
import { Plus, Trash, Bell, Clock, CalendarDots, Megaphone } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { HeaderPhotoBlock } from "./HeaderPhotoBlock";
import type { DeliveryKind, DeliveryOption, OwnerSettings, ReminderUnit } from "../../lib/types";

// Типы вариантов доставки (docs/DELIVERY.md): text — адрес словами; остальные —
// покупатель выбирает пункт выдачи кнопками (данные берём из открытых API служб).
const KIND_CHOICES: { value: DeliveryKind; label: string; hint: string }[] = [
  { value: "text", label: "Обычная (адрес словами)", hint: "Покупатель впишет адрес текстом" },
  { value: "pickup", label: "Самовывоз", hint: "Адрес не спрашиваем — согласуете в чате" },
  { value: "pochta", label: "Почта России (отделения)", hint: "Покупатель выберет отделение кнопками" },
  { value: "cdek", label: "СДЭК (пункты выдачи)", hint: "Покупатель выберет ПВЗ кнопками" },
  { value: "fivepost", label: "5Post (Пятёрочка)", hint: "Покупатель выберет ПВЗ кнопками" },
];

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
  const router = useRouter();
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

  // Переключатель «часов/дней» сохраняем СРАЗУ при нажатии: это выключатель, а не
  // поле формы — человек ждёт, что выбор останется. Раньше единица уезжала только
  // по кнопке «Сохранить», и при следующем открытии настроек снова были «часы».
  const changeUnit = async (next: ReminderUnit) => {
    if (next === remUnit) return;
    const prev = remUnit;
    setRemUnit(next);
    try {
      await api.ownerPatchSettings({ reminder_unit: next });
      hapticNotify("success");
    } catch {
      setRemUnit(prev);   // сервер не принял — возвращаем как было, без вранья
      hapticNotify("error");
    }
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      <HeaderPhotoBlock />

      {/* Промо-рассылка — отделена от настроек, но вход здесь тоже (как договорились). */}
      <button
        type="button"
        className="pressable"
        onClick={() => router.navigate("/admin/promo")}
        style={{
          display: "flex", alignItems: "center", gap: 12, width: "100%", padding: 14,
          borderRadius: "var(--radius)", border: "1px solid var(--border)",
          background: "var(--surface)", color: "var(--text)", cursor: "pointer", textAlign: "left",
        }}
      >
        <Megaphone size={24} weight="duotone" color="var(--brand-leaf)" />
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: "block", fontWeight: 700 }}>Промо-рассылка</span>
          <span style={{ display: "block", fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>
            Готовые тексты для покупателей и публикация в MAX-каналы.
          </span>
        </span>
      </button>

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
                  onClick={() => void changeUnit(key)}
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
            onClick={() => setOptions((o) => [...o, { id: `opt-${Date.now()}`, label: "", approx_price: "", note: "", kind: "text" }])}>
            Добавить
          </Button>
        </div>
        {options.length === 0 ? <div className="muted" style={{ fontSize: 14 }}>Нет вариантов доставки</div> : null}
        {options.map((o, i) => (
          <div key={o.id} className="card stack" style={{ padding: 12, gap: 8, background: "var(--surface-2)" }}>
            <Field label="Название" value={o.label} onChange={(v) => update(i, { label: v })} />
            {/* Тип = откуда брать точки выдачи (см. KIND_CHOICES и docs/DELIVERY.md) */}
            <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>
                Тип доставки
              </span>
              <select
                value={o.kind ?? "text"}
                onChange={(e) => update(i, { kind: e.target.value as DeliveryKind })}
                style={{
                  minHeight: 48, padding: "10px 12px", fontSize: 16,
                  borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
                  background: "var(--surface)", color: "var(--text)",
                }}
              >
                {KIND_CHOICES.map((c) => (
                  <option key={c.value} value={c.value}>{c.label}</option>
                ))}
              </select>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                {KIND_CHOICES.find((c) => c.value === (o.kind ?? "text"))?.hint}
              </span>
            </label>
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
