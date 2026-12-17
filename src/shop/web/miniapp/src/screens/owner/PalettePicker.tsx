import { useState } from "react";
import { Check, Palette } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { PALETTES, type Palette as PaletteType, type PaletteId } from "../../lib/palettes";
import { setPaletteLive } from "../../lib/palette";
import { Button } from "../../components/Button";
import { t } from "../../lib/i18n";

/** Секция выбора палитры магазина: карточки-превью с названием и подсказкой.
    Клик по карточке сразу сохраняет палитру на сервер и применяет на лету. */
export function PalettePicker({ current }: { current: PaletteId }) {
  const [selected, setSelected] = useState<PaletteId>(current);
  const [busy, setBusy] = useState(false);

  const choose = async (id: PaletteId) => {
    if (id === selected || busy) return;
    setSelected(id);
    setBusy(true);
    try {
      await api.ownerPatchSettings({ palette: id });
      setPaletteLive(id);
      hapticNotify("success");
      showToast(t("app.admin_settings_screen.palette_saved"));
    } catch (e) {
      setSelected(current);   // сервер не принял — возвращаем как было
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack" style={{ gap: 10 }}>
      {PALETTES.map((p) => (
        <PaletteCard
          key={p.id}
          palette={p}
          selected={selected === p.id}
          disabled={busy}
          onChoose={() => void choose(p.id)}
        />
      ))}
    </div>
  );
}

function PaletteCard({
  palette,
  selected,
  disabled,
  onChoose,
}: {
  palette: PaletteType;
  selected: boolean;
  disabled: boolean;
  onChoose: () => void;
}) {
  // Превью: три кружка (фон, поверхность, акцент) из светлой темы.
  const swatches = [palette.light.bg, palette.light["surface-2"], palette.light.primary];
  return (
    <button
      type="button"
      className="pressable"
      role="radio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onChoose}
      style={{
        display: "flex",
        alignItems: "center",
        gap: 12,
        width: "100%",
        minHeight: 64,
        padding: "12px 14px",
        borderRadius: "var(--radius)",
        border: selected ? "2px solid var(--primary)" : "1px solid var(--border)",
        background: selected ? "var(--surface-2)" : "var(--surface)",
        color: "var(--text)",
        cursor: disabled ? "default" : "pointer",
        textAlign: "left",
        opacity: disabled ? 0.6 : 1,
      }}
    >
      <span aria-hidden style={{ display: "inline-flex", gap: 4, flex: "0 0 auto" }}>
        {swatches.map((c, i) => (
          <span
            key={i}
            style={{
              width: 22, height: 22, borderRadius: "50%",
              background: c, border: "1px solid rgba(0,0,0,.12)",
              boxShadow: i === 2 ? "inset 0 0 0 1px rgba(255,255,255,.25)" : undefined,
            }}
          />
        ))}
      </span>
      <span style={{ flex: 1, minWidth: 0 }}>
        <span style={{ display: "block", fontWeight: 700, fontSize: 15 }}>{t(palette.nameKey)}</span>
        <span style={{ display: "block", fontSize: 12, color: "var(--text-muted)", marginTop: 2, lineHeight: 1.35 }}>
          {t(palette.hintKey)}
        </span>
      </span>
      {selected ? (
        <Check size={20} weight="bold" color="var(--primary)" style={{ flex: "0 0 auto" }} />
      ) : null}
    </button>
  );
}