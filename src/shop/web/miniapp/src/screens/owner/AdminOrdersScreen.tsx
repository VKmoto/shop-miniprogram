import { useMemo, useState } from "react";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { useDebounce } from "../../hooks/useDebounce";
import { formatMoney, formatRelative, orderNo } from "../../lib/format";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { ListRow } from "../../components/ListRow";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonList } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { OrderStatus } from "../../lib/types";

const FILTERS: { value: OrderStatus | "all"; label: string }[] = [
  { value: "all", label: "Все" },
  { value: "new", label: "Новые" },
  { value: "approved", label: "Принятые" },
  { value: "assembling", label: "Сборка" },
  { value: "shipped", label: "Отправл." },
  { value: "completed", label: "Готовы" },
  { value: "cancelled", label: "Отмен." },
];

export function AdminOrdersScreen() {
  const router = useRouter();
  const [status, setStatus] = useState<OrderStatus | "all">("all");
  const [q, setQ] = useState("");
  const dq = useDebounce(q, 300);

  const { data, loading, error, reload } = useApi(
    () => api.ownerOrders(status === "all" ? undefined : status, dq || undefined),
    [status, dq],
  );

  const chips = useMemo(() => FILTERS, []);

  return (
    <AdminShell title="Заказы">
      <div className="stack" style={{ gap: 12 }}>
        <div style={{ position: "relative" }}>
          <span style={{ position: "absolute", left: 12, top: "50%", transform: "translateY(-50%)", color: "var(--text-muted)" }}>
            <MagnifyingGlass size={20} />
          </span>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            inputMode="search"
            placeholder="Поиск: имя, телефон, № заказа"
            aria-label="Поиск заказов"
            style={{ width: "100%", minHeight: 48, padding: "12px 12px 12px 42px", fontSize: 16, borderRadius: "var(--radius)", border: "1px solid var(--border)", background: "var(--surface)", color: "var(--text)" }}
          />
        </div>
        <div className="row" style={{ gap: 8, overflowX: "auto", paddingBottom: 4 }}>
          {chips.map((c) => {
            const active = status === c.value;
            return (
              <button key={c.value} type="button" className="pressable" onClick={() => setStatus(c.value)}
                style={{ flex: "0 0 auto", minHeight: 40, padding: "0 14px", borderRadius: 999, fontSize: 14, fontWeight: 600, whiteSpace: "nowrap", border: `1px solid ${active ? "var(--primary)" : "var(--border)"}`, background: active ? "var(--primary)" : "var(--surface)", color: active ? "var(--primary-contrast)" : "var(--text)", cursor: "pointer" }}>
                {c.label}
              </button>
            );
          })}
        </div>
        <ScreenState
          loading={loading}
          error={error}
          data={data}
          reload={reload}
          skeleton={<SkeletonList count={4} />}
          isEmpty={(d) => d.orders.length === 0}
          empty={() => <EmptyState title="Заказов нет" description="Измените фильтр или поиск." />}
          content={(d) => (
            <div className="card" style={{ overflow: "hidden" }}>
              {d.orders.map((o, idx) => (
                <ListRow
                  key={o.number}
                  onClick={() => router.navigate(`/admin/order/${encodeURIComponent(o.number)}`)}
                  title={`${o.customer_name || "Клиент"} · №${orderNo(o.number)}`}
                  subtitle={`${formatMoney(o.total)} · ${formatRelative(o.last_activity_at)}${o.checklist_total ? ` · чек-лист ${o.checklist_done}/${o.checklist_total}` : ""}`}
                  right={<OrderStatusPill status={o.status} label={o.status_label} />}
                  style={{ borderBottom: idx === d.orders.length - 1 ? "none" : "1px solid var(--border)", borderRadius: 0 }}
                />
              ))}
            </div>
          )}
        />
      </div>
    </AdminShell>
  );
}
