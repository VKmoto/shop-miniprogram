import { useState } from "react";
import { Plus, Trash, Bell, Clock, CalendarDots, Megaphone, Robot } from "@phosphor-icons/react";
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
import { t } from "../../lib/i18n";

// Типы вариантов доставки (docs/DELIVERY.md): text — адрес словами; остальные —
// покупатель выбирает пункт выдачи кнопками (данные берём из открытых API служб).
const KIND_CHOICES: { value: DeliveryKind; label: string; hint: string }[] = [
  { value: "text", label: t("app.admin_settings_screen.371"), hint: t("app.admin_settings_screen.372") },
  { value: "pickup", label: t("app.data.70"), hint: t("app.admin_settings_screen.373") },
  { value: "pochta", label: t("app.admin_settings_screen.374"), hint: t("app.admin_settings_screen.375") },
  { value: "cdek", label: t("app.admin_settings_screen.376"), hint: t("app.admin_settings_screen.377") },
  { value: "fivepost", label: t("app.admin_settings_screen.378"), hint: t("app.admin_settings_screen.377") },
];

export function AdminSettingsScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerSettings(), []);
  return (
    <AdminShell title={t("app.admin_settings_screen.379")} back>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonText lines={6} />}
        empty={() => <div className="muted">{t("app.admin_settings_screen.380")}</div>}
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
      alert(e instanceof Error ? e.message : t("app.errors.55"));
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

      {/* Ассистенты (агенты): внешние ИИ-ассистенты покупателя и владельца. */}
      <button
        type="button"
        className="pressable"
        onClick={() => router.navigate("/admin/agents")}
        style={{
          display: "flex", alignItems: "center", gap: 12, width: "100%", padding: 14,
          borderRadius: "var(--radius)", border: "1px solid var(--border)",
          background: "var(--surface)", color: "var(--text)", cursor: "pointer", textAlign: "left",
        }}
      >
        <Robot size={24} weight="duotone" color="var(--brand-leaf)" />
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: "block", fontWeight: 700 }}>{t("app.admin_settings_screen.agents_entry")}</span>
          <span style={{ display: "block", fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>
            {t("app.admin_settings_screen.agents_entry_hint")}
          </span>
        </span>
      </button>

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
          <span style={{ display: "block", fontWeight: 700 }}>{t("app.admin_dashboard_screen.224")}</span>
          <span style={{ display: "block", fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>
            {t("app.admin_settings_screen.381")}
          </span>
        </span>
      </button>

      {/* Напоминание: владелица сама выбирает единицу — часы или дни. */}
      <div className="card stack" style={{ padding: 14, gap: 12 }}>
        <div className="row" style={{ gap: 8 }}>
          <Bell size={18} weight="duotone" color="var(--brand-leaf)" />
          <div className="section-title" style={{ marginBottom: 0 }}>
            {t("app.admin_settings_screen.382")}
          </div>
        </div>
        <div className="muted" style={{ fontSize: 13, marginTop: -4 }}>
          {t("app.admin_settings_screen.383")}
        </div>
        <div className="row" style={{ gap: 10, alignItems: "flex-end" }}>
          <div style={{ flex: 1 }}>
            <Field
              label={t("app.admin_settings_screen.384")}
              inputMode="numeric"
              value={remValue}
              onChange={setRemValue}
              error={remOk ? null : t("app.admin_settings_screen.385")}
            />
          </div>
          <div
            role="radiogroup"
            aria-label={t("app.admin_settings_screen.386")}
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
                { key: "hours", label: t("app.admin_settings_screen.387"), Icon: Clock },
                { key: "days", label: t("app.admin_settings_screen.388"), Icon: CalendarDots },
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
        <Field label={t("app.admin_settings_screen.389")} inputMode="numeric" value={retention} onChange={setRetention} />
      </div>

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="row row--between" style={{ marginBottom: 4 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_settings_screen.390")}</div>
          <Button size="sm" variant="secondary" icon={<Plus size={16} />}
            onClick={() => setOptions((o) => [...o, { id: `opt-${Date.now()}`, label: "", approx_price: "", note: "", kind: "text" }])}>
            {t("app.admin_categories_screen.194")}
          </Button>
        </div>
        {options.length === 0 ? <div className="muted" style={{ fontSize: 14 }}>{t("app.admin_settings_screen.391")}</div> : null}
        {options.map((o, i) => (
          <div key={o.id} className="card stack" style={{ padding: 12, gap: 8, background: "var(--surface-2)" }}>
            <Field label={t("app.admin_categories_screen.203")} value={o.label} onChange={(v) => update(i, { label: v })} />
            {/* Тип = откуда брать точки выдачи (см. KIND_CHOICES и docs/DELIVERY.md) */}
            <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>
                {t("app.admin_settings_screen.392")}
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
            <Field label={t("app.admin_settings_screen.393")} inputMode="decimal" value={o.approx_price} onChange={(v) => update(i, { approx_price: v })} />
            <Field label={t("app.admin_settings_screen.394")} value={o.note ?? ""} onChange={(v) => update(i, { note: v })} />
            {/* Для способов без каталога ПВЗ (Озон, курьер, «Другое»-подобные)
                спрашиваем адрес и отдельный телефон; подписи полей — свои. */}
            {!["pickup", "pochta", "cdek", "fivepost"].includes(o.kind ?? "") ? (
              <>
                <div className="muted" style={{ fontSize: 12 }}>
                  {t("app.admin_settings_screen.delivery_labels_hint")}
                </div>
                <Field
                  label={t("app.admin_settings_screen.delivery_address_label")}
                  value={o.address_label ?? ""}
                  onChange={(v) => update(i, { address_label: v })}
                />
                <Field
                  label={t("app.admin_settings_screen.delivery_phone_label")}
                  value={o.phone_label ?? ""}
                  onChange={(v) => update(i, { phone_label: v })}
                />
              </>
            ) : null}
            <button type="button" className="pressable" style={{ alignSelf: "flex-start", display: "inline-flex", alignItems: "center", gap: 6, minHeight: 44, padding: "0 10px", border: 0, background: "transparent", color: "var(--danger)", fontWeight: 600, cursor: "pointer" }}
              onClick={() => setOptions((opts) => opts.filter((_, j) => j !== i))}>
              <Trash size={16} /> {t("app.admin_payment_details_screen.282")}
            </button>
          </div>
        ))}
      </div>

      <Button block size="lg" disabled={!valid || busy} loading={busy} onClick={() => void save()}>{t("app.admin_categories_screen.208")}</Button>
    </div>
  );
}
