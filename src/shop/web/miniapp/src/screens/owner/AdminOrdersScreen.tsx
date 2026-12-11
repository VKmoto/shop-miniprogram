import { useEffect, useMemo, useState } from "react";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { api, api as apiClient } from "../../lib/api";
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
import type { OrderStatus, OwnerOrderSummary } from "../../lib/types";
import { t } from "../../lib/i18n";

const FILTERS: { value: OrderStatus | "all"; label: string }[] = [
  { value: "all", label: t("app.catalog_screen.107") },
  { value: "new", label: t("app.admin_orders_screen.262") },
  { value: "approved", label: t("app.admin_orders_screen.263") },
  { value: "assembling", label: t("app.admin_orders_screen.264") },
  { value: "shipped", label: t("app.admin_orders_screen.265") },
  { value: "completed", label: t("app.admin_orders_screen.266") },
  { value: "cancelled", label: t("app.admin_orders_screen.267") },
];

export function AdminOrdersScreen() {
  const router = useRouter();
  const [status, setStatus] = useState<OrderStatus | "all">("all");
  const [q, setQ] = useState("");
  const dq = useDebounce(q, 300);

  const [more, setMore] = useState<OwnerOrderSummary[]>([]);
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(false);

  const { data, loading, error, reload } = useApi(
    () => api.ownerOrders(status === "all" ? undefined : status, dq || undefined, 30, 0),
    [status, dq],
  );

  const chips = useMemo(() => FILTERS, []);

  // Новый фильтр/поиск — сбрасываем накопленные страницы.
  useEffect(() => {
    setMore([]);
    setOffset(0);
  }, [status, dq]);

  // Замер «тап по вкладке → экран заказов отрисован».
  useEffect(() => {
    try {
      const raw = sessionStorage.getItem("perf:nav");
      sessionStorage.removeItem("perf:nav");
      if (!raw) return;
      const [path, started] = raw.split("|");
      if (path !== "/admin/orders") return;
      const ms = Math.round(performance.now() - Number(started));
      if (ms > 0) void apiClient.perf("admin_orders_open", ms, {}).catch(() => undefined);
    } catch {
      /* ignore */
    }
  }, []);

  const shown = [...(data?.orders ?? []), ...more];
  const canMore = Boolean(data?.has_more) || hasMore;

  const loadMore = async () => {
    const next = offset === 0 ? (data?.orders.length ?? 30) : offset;
    const res = await api.ownerOrders(
      status === "all" ? undefined : status, dq || undefined, 30, next,
    ).catch(() => null);
    if (!res) return;
    setMore((prev) => [...prev, ...res.orders]);
    setOffset(next + res.orders.length);
    setHasMore(Boolean(res.has_more));
  };

  return (
    <AdminShell title={t("app.bottom_nav.7")}>
      <div className="stack" style={{ gap: 12 }}>
        <div style={{ position: "relative" }}>
          <span style={{ position: "absolute", left: 12, top: "50%", transform: "translateY(-50%)", color: "var(--text-muted)" }}>
            <MagnifyingGlass size={20} />
          </span>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            inputMode="search"
            placeholder={t("app.admin_orders_screen.268")}
            aria-label={t("app.admin_orders_screen.269")}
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
          isEmpty={() => shown.length === 0}
          empty={() => <EmptyState title={t("app.admin_orders_screen.270")} description={t("app.admin_orders_screen.271")} />}
          content={(d) => (
            <div className="card" style={{ overflow: "hidden" }}>
              {shown.map((o, idx) => (
                <ListRow
                  key={o.number}
                  onClick={() => router.navigate(`/admin/order/${encodeURIComponent(o.number)}`)}
                  title={t("app.admin_orders_screen.272", { "0": o.customer_name || t("app.admin_order_detail_screen.241"), "1": orderNo(o.number) })}
                  subtitle={t("app.admin_orders_screen.273", { "0": formatMoney(o.total), "1": formatRelative(o.last_activity_at), "2": o.checklist_total ? t("app.admin_orders_screen.274", { "0": o.checklist_done, "1": o.checklist_total }) : "" })}
                  right={<OrderStatusPill status={o.status} label={o.status_label} />}
                  style={{ borderBottom: idx === d.orders.length - 1 ? "none" : "1px solid var(--border)", borderRadius: 0 }}
                />
              ))}
              {canMore ? (
                <button
                  type="button"
                  className="pressable"
                  onClick={() => void loadMore()}
                  style={{
                    width: "100%", padding: "14px 0", border: 0,
                    background: "transparent", color: "var(--primary)",
                    fontSize: 15, fontWeight: 700, cursor: "pointer",
                  }}
                >
                  {t("app.admin_orders_screen.more")}
                </button>
              ) : null}
            </div>
          )}
        />
      </div>
    </AdminShell>
  );
}
