import { useRef, useState, type CSSProperties, type TouchEvent } from "react";
import { Plus, ArrowUp, Megaphone } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { hapticImpact } from "../../lib/host";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { Button } from "../../components/Button";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { STATUS_LABELS } from "../../components/OrderStatusPill";
import type { OrderStatus, StatsPeriod } from "../../lib/types";
import { t } from "../../lib/i18n";

const STATUS_ORDER: OrderStatus[] = [
  "new",
  "approved",
  "assembling",
  "shipped",
  "completed",
  "cancelled",
];

// Подписи — только период: слово «Выручка» уже в соседней карточке,
// внутри маленькой карточки оно занимало всю ширину.
/** Деньги в карточках: шрифт подстраивается под ширину, очень длинная сумма
    не вылезает за карточку и не ломает равенство колонок. */
const moneyStyle: CSSProperties = {
  fontSize: "clamp(17px, 5vw, 22px)",
  whiteSpace: "nowrap",
  overflow: "hidden",
  textOverflow: "ellipsis",
};

const PERIODS: { key: StatsPeriod; label: string }[] = [
  { key: "day", label: t("app.admin_dashboard_screen.210") },
  { key: "week", label: t("app.admin_dashboard_screen.211") },
  { key: "month", label: t("app.admin_dashboard_screen.212") },
  { key: "year", label: t("app.admin_dashboard_screen.213") },
];

export function AdminDashboardScreen() {
  const router = useRouter();
  // По умолчанию — месяц; свайпом по карточке периода меняем день/неделю/год.
  const [period, setPeriod] = useState<StatsPeriod>("month");
  const { data, loading, error, reload } = useApi(
    () => api.ownerStats(period),
    [period],
  );

  return (
    <AdminShell
      title={t("app.admin_dashboard_screen.214")}
      right={
        <Button
          size="sm"
          icon={<Plus size={18} weight="bold" />}
          onClick={() => router.navigate("/admin/orders/new")}
          style={{ marginRight: 8 }}
        >
          {t("app.admin_dashboard_screen.215")}
        </Button>
      }
    >
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonText lines={6} />}
        empty={() => <div className="muted">{t("app.admin_dashboard_screen.216")}</div>}
        content={(s) => (
          <div className="stack" style={{ gap: 16 }}>
            {/* Сетка 1fr/1fr: карточки ровно одной ширины независимо от длины
                суммы — длинная «1 250 000.00» раньше растягивала левую карточку
                и верхний ряд был шире нижнего. */}
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", gap: 12 }}>
              <div className="card" style={{ padding: 16, minWidth: 0 }}>
                <div className="muted" style={{ fontSize: 13 }}>{t("app.admin_dashboard_screen.217")}</div>
                <div className="price" style={moneyStyle}>
                  {formatMoney(s.revenue_total)}
                </div>
              </div>
              {/* Период листается свайпом по самой карточке: цифры всех четырёх
                  периодов приходят сразу, поэтому смена мгновенная */}
              <RevenuePeriodCard
                value={period}
                onChange={setPeriod}
                amounts={s.revenue_by_period}
                fallback={s.revenue_period}
              />
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", gap: 12 }}>
              <div className="card" style={{ padding: 16, minWidth: 0 }}>
                <div className="muted" style={{ fontSize: 13 }}>{t("app.admin_dashboard_screen.218")}</div>
                <div style={{ fontSize: 22, fontWeight: 800 }}>{s.total_customers}</div>
              </div>
              <div className="card" style={{ padding: 16, minWidth: 0 }}>
                <div className="muted" style={{ fontSize: 13 }}>{t("app.admin_dashboard_screen.219")}</div>
                <div style={{ fontSize: 22, fontWeight: 800 }}>{s.repeat_customers}</div>
              </div>
            </div>

            <div className="card" style={{ padding: 16 }}>
              <div className="section-title">{t("app.admin_dashboard_screen.220")}</div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: 10,
                  marginTop: 10,
                }}
              >
                {STATUS_ORDER.map((st) => (
                  <div key={st} className="row row--between">
                    <OrderStatusPill status={st} label={STATUS_LABELS[st]} />
                    <span style={{ fontWeight: 700 }}>{s.orders_by_status[st] ?? 0}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="card" style={{ padding: 16 }}>
              <div className="section-title">{t("app.admin_dashboard_screen.221")}</div>
              {s.top_products.length === 0 ? (
                <div className="muted" style={{ fontSize: 14, marginTop: 8 }}>{t("app.admin_dashboard_screen.222")}</div>
              ) : (
                <ul style={{ margin: "8px 0 0", padding: 0, listStyle: "none" }}>
                  {s.top_products.map((p, i) => (
                    <li key={i} className="row row--between" style={{ padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
                      <span>{p.title}</span>
                      <span className="muted" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <ArrowUp size={14} weight="bold" color="var(--success)" />
                        {p.qty} {p.unit}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="card" style={{ padding: 16 }}>
              <div className="section-title">{t("app.admin_dashboard_screen.223")}</div>
              <div className="row" style={{ flexWrap: "wrap", gap: 8, marginTop: 10 }}>
                {Object.entries(s.by_source).map(([k, v]) => (
                  <span
                    key={k}
                    style={{
                      padding: "6px 12px",
                      borderRadius: 999,
                      background: "var(--surface-2)",
                      fontSize: 13,
                      fontWeight: 600,
                    }}
                  >
                    {sourceLabel(k)}: {v}
                  </span>
                ))}
              </div>
            </div>

            <button
              type="button"
              className="pressable"
              onClick={() => router.navigate("/admin/promo")}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 12,
                width: "100%",
                padding: 16,
                borderRadius: "var(--radius)",
                border: "1px solid var(--border)",
                background: "var(--surface)",
                color: "var(--text)",
                cursor: "pointer",
                textAlign: "left",
              }}
            >
              <span style={{ color: "var(--brand-leaf)", flex: "0 0 auto" }}>
                <Megaphone size={26} weight="duotone" />
              </span>
              <span style={{ flex: 1, minWidth: 0 }}>
                <span style={{ display: "block", fontWeight: 700 }}>{t("app.admin_dashboard_screen.224")}</span>
                <span style={{ display: "block", fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>
                  {t("app.admin_dashboard_screen.225")}
                </span>
              </span>
            </button>
          </div>
        )}
      />
    </AdminShell>
  );
}

function sourceLabel(k: string): string {
  const map: Record<string, string> = {
    miniapp_telegram: t("app.admin_dashboard_screen.226"),
    miniapp_max: t("app.admin_dashboard_screen.227"),
    phone: t("app.checkout_screen.119"),
    other: t("app.checkout_screen.123"),
  };
  return map[k] ?? k;
}

/** Карточка «Выручка за период» — листается свайпом.

    Владелица просила: не отдельная карусель под карточками, а само маленькое
    окошко статистики. Все четыре суммы приходят с сервера сразу, поэтому при
    свайпе цифры меняются мгновенно, без ожидания запроса.
*/
function RevenuePeriodCard({
  value,
  onChange,
  amounts,
  fallback,
}: {
  value: StatsPeriod;
  onChange: (next: StatsPeriod) => void;
  amounts?: Partial<Record<StatsPeriod, string>>;
  fallback: string;
}) {
  const index = Math.max(0, PERIODS.findIndex((p) => p.key === value));
  const [drag, setDrag] = useState(0);
  const [dragging, setDragging] = useState(false);
  const startX = useRef<number | null>(null);
  const swiped = useRef(false);

  const step = (delta: number) => {
    const next = Math.min(PERIODS.length - 1, Math.max(0, index + delta));
    if (next !== index) {
      onChange(PERIODS[next].key);
      hapticImpact("light");
    }
  };

  const onTouchStart = (e: TouchEvent) => {
    startX.current = e.touches[0]?.clientX ?? null;
    swiped.current = false;
    setDragging(true);
  };

  const onTouchMove = (e: TouchEvent) => {
    const start = startX.current;
    if (start === null) return;
    const now = e.touches[0]?.clientX ?? start;
    const dx = now - start;
    const atEdge =
      (index === 0 && dx > 0) ||
      (index === PERIODS.length - 1 && dx < 0);
    setDrag(dx * (atEdge ? 0.3 : 1));
  };

  const onTouchEnd = (e: TouchEvent) => {
    const start = startX.current;
    startX.current = null;
    setDragging(false);
    setDrag(0);
    if (start === null) return;
    const end = e.changedTouches[0]?.clientX ?? start;
    const dx = end - start;
    if (Math.abs(dx) < 24) return;
    swiped.current = true;
    step(dx < 0 ? 1 : -1);
  };

  const trackStyle: CSSProperties = {
    display: "flex",
    transform: `translateX(calc(${-index * 100}% + ${drag}px))`,
    transition: dragging ? "none" : "transform 300ms cubic-bezier(0.22, 0.61, 0.36, 1)",
    willChange: "transform",
  };

  return (
    <div
      className="card"
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      onClick={() => {
        if (swiped.current) {
          swiped.current = false;
          return;
        }
        step(1);
      }}
      role="button"
      aria-label={t("app.admin_dashboard_screen.228", { "0": PERIODS[index].label })}
      style={{
        padding: 0,
        overflow: "hidden",
        touchAction: "pan-y",
        cursor: "pointer",
        background: "var(--surface-2)",
        minWidth: 0,
      }}
    >
      <div style={trackStyle}>
        {PERIODS.map((p, i) => (
          <div key={p.key} style={{ flex: "0 0 100%", padding: "16px 16px 8px" }}>
            <div className="muted" style={{ fontSize: 13, whiteSpace: "nowrap" }}>
              {p.label}
            </div>
            <div className="price" style={moneyStyle}>
              {formatMoney(amounts?.[p.key] ?? (i === index ? fallback : "0"))}
            </div>
          </div>
        ))}
      </div>
      <div
        className="row"
        style={{ gap: 4, justifyContent: "center", paddingBottom: 8 }}
        aria-hidden
      >
        {PERIODS.map((p, i) => (
          <span
            key={p.key}
            style={{
              width: i === index ? 14 : 5,
              height: 5,
              borderRadius: 999,
              background: i === index ? "var(--primary)" : "var(--border)",
              transition: "width 200ms ease, background 200ms ease",
            }}
          />
        ))}
      </div>
    </div>
  );
}
