import { useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { MagnifyingGlass, MapPin } from "@phosphor-icons/react";
import { api } from "../lib/api";
import type { DeliveryPoint } from "../lib/types";
import { Button } from "./Button";
import { Field } from "./Field";
import { t } from "../lib/i18n";

/**
 * Выбор пункта выдачи службы доставки (Почта/СДЭК/5Post) — решение владелицы:
 * «писает населённый пункт, потом выбирает кнопками отделение и закрепляет выбор».
 * Список точек отдаёт НАШ бэкенд (/api/delivery/points), он же резолвит город —
 * браузер наружу не ходит (CORS/CSP/ключи нас не волнуют).
 */
export function DeliveryPointPicker({
  optionId,
  serviceLabel,
  value,
  onSelect,
}: {
  optionId: string;
  serviceLabel: string;
  value: DeliveryPoint | null;
  onSelect: (point: DeliveryPoint | null) => void;
}) {
  const [city, setCity] = useState("");
  const [searchedCity, setSearchedCity] = useState<string | null>(null);
  const [points, setPoints] = useState<DeliveryPoint[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const search = async () => {
    const q = city.trim();
    if (q.length < 2 || loading) return;
    setLoading(true);
    setError(null);
    setPoints([]);
    onSelect(null); // новый поиск — старый выбор больше не действителен
    try {
      const res = await api.deliveryPoints(optionId, q);
      setPoints(res.points ?? []);
      setSearchedCity(q);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("app.delivery_point_picker.20"));
      setSearchedCity(null);
    } finally {
      setLoading(false);
    }
  };

  const onEnter = (e: ReactKeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    // Enter внутри <form> оформил бы заказ — гасим, ищем сами
    if (e.key === "Enter") {
      e.preventDefault();
      void search();
    }
  };

  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
        <div style={{ flex: 1 }}>
          <Field
            label={t("app.delivery_point_picker.21")}
            required
            value={city}
            onChange={(v) => setCity(v)}
            onKeyDown={onEnter}
            placeholder={t("app.delivery_point_picker.22")}
            autoComplete="address-level2"
            error={error ?? undefined}
          />
        </div>
        <Button
          type="button"
          variant="secondary"
          onClick={() => void search()}
          loading={loading}
          disabled={city.trim().length < 2}
          icon={<MagnifyingGlass size={18} />}
          style={{ marginBottom: error ? 22 : 0 }}
        >
          {t("app.delivery_point_picker.23")}
        </Button>
      </div>

      {loading ? (
        <div className="muted" style={{ fontSize: 14 }}>
          {t("app.delivery_point_picker.24")}
        </div>
      ) : null}

      {!loading && points.length > 0 ? (
        <div className="stack" style={{ gap: 8 }}>
          <div className="muted" style={{ fontSize: 13 }}>
            {serviceLabel} · {searchedCity}{t("app.delivery_point_picker.25")} {points.length}
          </div>
          {points.map((p) => {
            const active = value?.provider === p.provider && value?.id === p.id;
            return (
              <button
                key={`${p.provider}:${p.id}`}
                type="button"
                className="pressable"
                onClick={() => onSelect(active ? null : p)}
                style={{
                  textAlign: "left",
                  padding: 12,
                  borderRadius: "var(--radius-sm)",
                  border: `1px solid ${active ? "var(--primary)" : "var(--border)"}`,
                  background: active
                    ? "color-mix(in srgb, var(--primary) 8%, var(--surface))"
                    : "var(--surface)",
                  cursor: "pointer",
                }}
              >
                <div className="row row--between">
                  <span style={{ fontWeight: 600 }}>
                    {p.kind_label ? `${p.kind_label} · ` : ""}
                    {p.title}
                  </span>
                  {active ? (
                    <span style={{ color: "var(--primary)", fontWeight: 700, fontSize: 13 }}>
                      {t("app.delivery_point_picker.26")}
                    </span>
                  ) : null}
                </div>
                <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>
                  {p.address}
                </div>
                {p.work_time ? (
                  <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                    {t("app.delivery_point_picker.27")} {p.work_time}
                  </div>
                ) : null}
              </button>
            );
          })}
        </div>
      ) : null}

      {!loading && searchedCity !== null && points.length === 0 && !error ? (
        <div className="muted row" style={{ gap: 6, fontSize: 14 }}>
          <MapPin size={16} /> {t("app.delivery_point_picker.empty_city", { "0": searchedCity })}</div>
      ) : null}
    </div>
  );
}
