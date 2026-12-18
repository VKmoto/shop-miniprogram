import { useState } from "react";
import {
  Plus,
  Trash,
  Bell,
  Clock,
  CalendarDots,
  Megaphone,
  Robot,
  Camera,
  Truck,
  Pencil,
  Palette,
  ChatCenteredText,
  Phone,
} from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { BottomSheet } from "../../components/BottomSheet";
import { SettingsSection } from "../../components/SettingsSection";
import { SettingsNavRow } from "../../components/SettingsNavRow";
import { HeaderPhotoBlock } from "./HeaderPhotoBlock";
import { PalettePicker } from "./PalettePicker";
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

// kind, у которых покупатель сам выбирает пункт выдачи — для них подписи
// адреса/телефона не нужны (см. docs/DELIVERY.md).
const PICKUP_KINDS: DeliveryKind[] = ["pickup", "pochta", "cdek", "fivepost"];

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
  // Текст приветствия бота: правит владелица, пусто → стандартный перевод из ru.json.
  const [greeting, setGreeting] = useState(initial.greeting_text ?? "");
  const [greetingBusy, setGreetingBusy] = useState(false);
  // Телефон для связи: подставляется в товарные промо-сообщения.
  const [phone, setPhone] = useState(initial.contact_phone ?? "");
  const [phoneBusy, setPhoneBusy] = useState(false);

  // Модалка варианта доставки: editIndex === null — создание нового, иначе правка.
  const [sheetOpen, setSheetOpen] = useState(false);
  const [editIndex, setEditIndex] = useState<number | null>(null);
  const [draft, setDraft] = useState<DeliveryOption | null>(null);

  const remOk = /^\d+$/.test(remValue) && Number(remValue) >= 1;
  const retOk = /^\d+$/.test(retention);

  // Сохранение приветствия — отдельной кнопкой внутри секции: у секции своя
  // кнопка «Сохранить», общая внизу экрана не подходит (там другие поля).
  const saveGreeting = async () => {
    if (greetingBusy) return;
    setGreetingBusy(true);
    try {
      await api.ownerPatchSettings({ greeting_text: greeting });
      hapticNotify("success");
      showToast(t("app.admin_settings_screen.greeting_saved"));
      onSaved();
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setGreetingBusy(false);
    }
  };

  // Сохранение телефона — отдельной кнопкой в своей секции.
  const savePhone = async () => {
    if (phoneBusy) return;
    setPhoneBusy(true);
    try {
      await api.ownerPatchSettings({ contact_phone: phone });
      hapticNotify("success");
      showToast(t("app.admin_settings_screen.phone_saved"));
      onSaved();
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setPhoneBusy(false);
    }
  };

  // Напоминание: владелица сама выбирает единицу — часы или дни.
  // Переключатель «часов/дней» сохраняем СРАЗУ при нажатии: это выключатель, а не
  // поле формы — человек ждёт, что выбор останется.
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

  // Кнопка «Сохранить» внизу — для полей напоминания и хранения.
  const saveReminders = async () => {
    if (!remOk || !retOk || busy) return;
    setBusy(true);
    try {
      await api.ownerPatchSettings({
        reminder_value: Number(remValue),
        reminder_unit: remUnit,
        retention_days: Number(retention),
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

  const patchDelivery = async (next: DeliveryOption[]) => {
    const prev = options;
    setOptions(next);
    try {
      await api.ownerPatchSettings({ delivery_options: next });
      hapticNotify("success");
      showToast(t("app.admin_settings_screen.delivery_saved"));
    } catch (e) {
      setOptions(prev);   // сервер не принял — возвращаем список как был
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.errors.55"));
    }
  };

  const openAdd = () => {
    setEditIndex(null);
    setDraft({ id: `opt-${Date.now()}`, label: "", approx_price: "", note: "", kind: "text" });
    setSheetOpen(true);
  };

  const openEdit = (i: number) => {
    setEditIndex(i);
    setDraft({ ...options[i] });
    setSheetOpen(true);
  };

  const commitDraft = async () => {
    if (!draft) return;
    const next =
      editIndex === null
        ? [...options, draft]
        : options.map((o, j) => (j === editIndex ? draft : o));
    setSheetOpen(false);
    setDraft(null);
    await patchDelivery(next);
  };

  const removeOption = async (i: number) => {
    if (!window.confirm(t("app.admin_settings_screen.delivery_delete_confirm"))) return;
    await patchDelivery(options.filter((_, j) => j !== i));
    setSheetOpen(false);
    setDraft(null);
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* Переходы в связанные разделы: агенты и промо — это отдельные экраны,
          а не поля настроек, поэтому отдельными строками-меню. */}
      <SettingsNavRow
        title={t("app.admin_settings_screen.agents_entry")}
        hint={t("app.admin_settings_screen.agents_entry_hint")}
        icon={<Robot size={22} weight="duotone" />}
        onClick={() => router.navigate("/admin/agents")}
      />
      <SettingsNavRow
        title={t("app.admin_dashboard_screen.224")}
        hint={t("app.admin_settings_screen.381")}
        icon={<Megaphone size={22} weight="duotone" />}
        onClick={() => router.navigate("/admin/promo")}
      />

      {/* Палитра магазина: владелец выбирает цветовую схему. Сохраняется сразу
          при клике (как переключатель напоминания), применяется на лету. */}
      <SettingsSection
        title={t("app.admin_settings_screen.palette_title")}
        hint={t("app.admin_settings_screen.palette_hint")}
        icon={<Palette size={22} weight="duotone" />}
      >
        <PalettePicker current={initial.palette} />
      </SettingsSection>

      {/* Приветствие бота: текст, который покупатель видит при первом контакте.
          Пустое значение = стандартный перевод из ru.json. */}
      <SettingsSection
        title={t("app.admin_settings_screen.greeting_title")}
        hint={t("app.admin_settings_screen.greeting_hint")}
        icon={<ChatCenteredText size={22} weight="duotone" />}
        dirty={greeting !== (initial.greeting_text ?? "")}
      >
        <Field
          label={t("app.admin_settings_screen.greeting_title")}
          value={greeting}
          onChange={setGreeting}
          placeholder={t("app.admin_settings_screen.greeting_placeholder")}
          multiline
          rows={5}
          maxLength={2000}
        />
        <Button block size="lg" loading={greetingBusy} onClick={() => void saveGreeting()}>
          {t("app.admin_categories_screen.208")}
        </Button>
      </SettingsSection>

      {/* Телефон для связи: подставляется в товарные промо-сообщения. */}
      <SettingsSection
        title={t("app.admin_settings_screen.phone_title")}
        hint={t("app.admin_settings_screen.phone_hint")}
        icon={<Phone size={22} weight="duotone" />}
        dirty={phone !== (initial.contact_phone ?? "")}
      >
        <Field
          label={t("app.admin_settings_screen.phone_title")}
          value={phone}
          onChange={setPhone}
          placeholder={t("app.admin_settings_screen.phone_placeholder")}
          inputMode="tel"
          maxLength={64}
        />
        <Button block size="lg" loading={phoneBusy} onClick={() => void savePhone()}>
          {t("app.admin_categories_screen.208")}
        </Button>
      </SettingsSection>

      {/* Фото шапки — свёрнуто: это редкая настройка, её не нужно показывать
          расправленной на каждом открытии экрана. */}
      <SettingsSection
        title={t("app.header_photo_block.404")}
        hint={t("app.admin_settings_screen.section_photo_hint")}
        icon={<Camera size={22} weight="duotone" />}
      >
        <HeaderPhotoBlock embedded />
      </SettingsSection>

      {/* Напоминание о неотвеченном заказе + срок хранения заказов. */}
      <SettingsSection
        title={t("app.admin_settings_screen.382")}
        hint={t("app.admin_settings_screen.383")}
        icon={<Bell size={22} weight="duotone" />}
        dirty={
          remValue !== String(initial.reminder_value ?? 4) ||
          retention !== String(initial.retention_days)
        }
      >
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
        <Button block size="lg" disabled={!remOk || !retOk || busy} loading={busy} onClick={() => void saveReminders()}>
          {t("app.admin_categories_screen.208")}
        </Button>
      </SettingsSection>

      {/* Доставки: список вариантов компактный, редактирование — в модалке,
          чтобы экран не превращался в простыню полей. */}
      <SettingsSection
        title={t("app.admin_settings_screen.390")}
        hint={t("app.admin_settings_screen.section_delivery_hint")}
        icon={<Truck size={22} weight="duotone" />}
        badge={t("app.admin_settings_screen.delivery_badge", { "0": options.length })}
      >
        {options.length === 0 ? (
          <div className="muted" style={{ fontSize: 14 }}>{t("app.admin_settings_screen.391")}</div>
        ) : null}
        {options.map((o, i) => (
          <div
            key={o.id}
            className="row row--between"
            style={{
              gap: 8,
              padding: "10px 12px",
              borderRadius: "var(--radius-sm)",
              background: "var(--surface-2)",
            }}
          >
            <span style={{ flex: 1, minWidth: 0 }}>
              <span style={{ display: "block", fontWeight: 650, fontSize: 14 }}>
                {o.label || t("app.admin_settings_screen.delivery_name_fallback")}
              </span>
              <span style={{ display: "block", fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                {KIND_CHOICES.find((c) => c.value === (o.kind ?? "text"))?.label}
                {o.approx_price ? ` · ${o.approx_price}` : ""}
              </span>
            </span>
            <button
              type="button"
              className="pressable"
              aria-label={t("app.admin_settings_screen.delivery_edit")}
              onClick={() => openEdit(i)}
              style={{
                display: "inline-flex", alignItems: "center", justifyContent: "center",
                width: 40, height: 40, border: "1px solid var(--border)",
                borderRadius: "var(--radius-sm)", background: "var(--surface)",
                color: "var(--text)", cursor: "pointer", flex: "0 0 auto",
              }}
            >
              <Pencil size={16} weight="bold" />
            </button>
            <button
              type="button"
              className="pressable"
              aria-label={t("app.admin_payment_details_screen.282")}
              onClick={() => void removeOption(i)}
              style={{
                display: "inline-flex", alignItems: "center", justifyContent: "center",
                width: 40, height: 40, border: "1px solid var(--border)",
                borderRadius: "var(--radius-sm)", background: "var(--surface)",
                color: "var(--danger)", cursor: "pointer", flex: "0 0 auto",
              }}
            >
              <Trash size={16} weight="bold" />
            </button>
          </div>
        ))}
        <Button
          block
          variant="secondary"
          icon={<Plus size={16} />}
          onClick={openAdd}
        >
          {t("app.admin_settings_screen.delivery_add")}
        </Button>
      </SettingsSection>

      <DeliverySheet
        open={sheetOpen}
        draft={draft}
        isNew={editIndex === null}
        onClose={() => { setSheetOpen(false); setDraft(null); }}
        onChange={(patch) => setDraft((d) => (d ? { ...d, ...patch } : d))}
        onSave={() => void commitDraft()}
        onDelete={() => editIndex !== null && void removeOption(editIndex)}
      />
    </div>
  );
}

/** Модалка варианта доставки: все поля правки в одном месте, список остаётся
    коротким. Кнопка «Готово» сразу сохраняет варианты на сервер. */
function DeliverySheet({
  open,
  draft,
  isNew,
  onClose,
  onChange,
  onSave,
  onDelete,
}: {
  open: boolean;
  draft: DeliveryOption | null;
  isNew: boolean;
  onClose: () => void;
  onChange: (patch: Partial<DeliveryOption>) => void;
  onSave: () => void;
  onDelete: () => void;
}) {
  if (!draft) return null;
  const showLabels = !PICKUP_KINDS.includes(draft.kind ?? "text");
  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title={isNew
        ? t("app.admin_settings_screen.delivery_add_title")
        : t("app.admin_settings_screen.delivery_edit_title")}
    >
      <div className="stack" style={{ gap: 12 }}>
        <Field label={t("app.admin_categories_screen.203")} value={draft.label} onChange={(v) => onChange({ label: v })} />
        {/* Тип = откуда брать точки выдачи (см. KIND_CHOICES и docs/DELIVERY.md) */}
        <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>
            {t("app.admin_settings_screen.392")}
          </span>
          <select
            value={draft.kind ?? "text"}
            onChange={(e) => onChange({ kind: e.target.value as DeliveryKind })}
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
            {KIND_CHOICES.find((c) => c.value === (draft.kind ?? "text"))?.hint}
          </span>
        </label>
        <Field label={t("app.admin_settings_screen.393")} inputMode="decimal" value={draft.approx_price} onChange={(v) => onChange({ approx_price: v })} />
        <Field label={t("app.admin_settings_screen.394")} value={draft.note ?? ""} onChange={(v) => onChange({ note: v })} />
        {/* Для способов без каталога ПВЗ (Озон, курьер, «Другое»-подобные)
            спрашиваем адрес и отдельный телефон; подписи полей — свои. */}
        {showLabels ? (
          <>
            <div className="muted" style={{ fontSize: 12 }}>
              {t("app.admin_settings_screen.delivery_labels_hint")}
            </div>
            <Field
              label={t("app.admin_settings_screen.delivery_address_label")}
              value={draft.address_label ?? ""}
              onChange={(v) => onChange({ address_label: v })}
            />
            <Field
              label={t("app.admin_settings_screen.delivery_phone_label")}
              value={draft.phone_label ?? ""}
              onChange={(v) => onChange({ phone_label: v })}
            />
          </>
        ) : null}
        <div className="row" style={{ gap: 8 }}>
          <Button block size="lg" onClick={onSave}>{t("app.admin_settings_screen.delivery_done")}</Button>
          {!isNew ? (
            <Button variant="ghost" size="lg" onClick={onDelete} style={{ color: "var(--danger)" }}>
              <Trash size={18} weight="bold" />
            </Button>
          ) : null}
        </div>
      </div>
    </BottomSheet>
  );
}
