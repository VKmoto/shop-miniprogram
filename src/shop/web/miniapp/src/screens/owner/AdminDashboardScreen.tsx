import { Plus, ArrowUp, Megaphone } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { Button } from "../../components/Button";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { STATUS_LABELS } from "../../components/OrderStatusPill";
import type { OrderStatus } from "../../lib/types";

const STATUS_ORDER: OrderStatus[] = [
  "new",
  "approved",
  "assembling",
  "shipped",
  "completed",
  "cancelled",
];

export function AdminDashboardScreen() {
  const router = useRouter();
  const { data, loading, error, reload } = useApi(() => api.ownerStats(), []);

  return (
    <AdminShell
      title="Обзор"
      right={
        <Button
          size="sm"
          icon={<Plus size={18} weight="bold" />}
          onClick={() => router.navigate("/admin/orders/new")}
          style={{ marginRight: 8 }}
        >
          Заказ
        </Button>
      }
    >
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonText lines={6} />}
        empty={() => <div className="muted">Нет данных</div>}
        content={(s) => (
          <div className="stack" style={{ gap: 16 }}>
            <div className="row" style={{ gap: 12 }}>
              <div className="card" style={{ flex: 1, padding: 16 }}>
                <div className="muted" style={{ fontSize: 13 }}>Выручка (всего)</div>
                <div className="price" style={{ fontSize: 22 }}>
                  {formatMoney(s.revenue_total)}
                </div>
              </div>
              <div className="card" style={{ flex: 1, padding: 16 }}>
                <div className="muted" style={{ fontSize: 13 }}>За период</div>
                <div className="price" style={{ fontSize: 22 }}>
                  {formatMoney(s.revenue_period)}
                </div>
              </div>
            </div>

            <div className="row" style={{ gap: 12 }}>
              <div className="card" style={{ flex: 1, padding: 16 }}>
                <div className="muted" style={{ fontSize: 13 }}>Клиентов</div>
                <div style={{ fontSize: 22, fontWeight: 800 }}>{s.total_customers}</div>
              </div>
              <div className="card" style={{ flex: 1, padding: 16 }}>
                <div className="muted" style={{ fontSize: 13 }}>Повторных</div>
                <div style={{ fontSize: 22, fontWeight: 800 }}>{s.repeat_customers}</div>
              </div>
            </div>

            <div className="card" style={{ padding: 16 }}>
              <div className="section-title">Заказы по статусам</div>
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
              <div className="section-title">Топ товаров</div>
              {s.top_products.length === 0 ? (
                <div className="muted" style={{ fontSize: 14, marginTop: 8 }}>Пока пусто</div>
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
              <div className="section-title">Источники заказов</div>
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
                <span style={{ display: "block", fontWeight: 700 }}>Промо-рассылка</span>
                <span style={{ display: "block", fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>
                  Готовые тексты для покупателей. Заказы придут с пометкой источника — видно в «Источниках» выше.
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
    telegram: "Telegram",
    max: "MAX",
    miniapp: "Мини-апп",
    phone: "Телефон",
    other: "Другое",
  };
  return map[k] ?? k;
}
