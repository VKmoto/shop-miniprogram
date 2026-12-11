import { Receipt } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney, formatRelative, orderNo } from "../../lib/format";
import { useRouter } from "../../router";
import { TopBar } from "../../components/TopBar";
import { BottomNav } from "../../components/BottomNav";
import { ListRow } from "../../components/ListRow";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { ScreenState } from "../../components/ScreenState";
import { EmptyState } from "../../components/EmptyState";
import { Button } from "../../components/Button";
import type { OrderSummary } from "../../lib/types";
import { t } from "../../lib/i18n";

export function OrdersScreen() {
  const router = useRouter();
  const { data, loading, error, reload } = useApi(() => api.myOrders(), []);

  return (
    <div className="screen screen--with-nav">
      <TopBar title={t("app.orders_screen.139")} />
      <div className="screen__inner" style={{ paddingTop: 12 }}>
        <ScreenState
          loading={loading}
          error={error}
          data={data}
          reload={reload}
          isEmpty={(d) => d.orders.length === 0}
          empty={() => (
            <EmptyState
              icon={<Receipt size={40} weight="duotone" />}
              title={t("app.orders_screen.140")}
              description={t("app.orders_screen.141")}
              action={
                <Button onClick={() => router.navigate("/catalog")}>{t("app.cart_screen.97")}</Button>
              }
            />
          )}
          content={(d) => (
            <div className="card" style={{ overflow: "hidden" }}>
              {d.orders.map((o, idx) => (
                <OrderRow
                  key={o.number}
                  order={o}
                  last={idx === d.orders.length - 1}
                  onOpen={() => router.navigate(`/order/${encodeURIComponent(o.number)}`)}
                />
              ))}
            </div>
          )}
        />
      </div>
      <BottomNav />
    </div>
  );
}

function OrderRow({
  order,
  last,
  onOpen,
}: {
  order: OrderSummary;
  last: boolean;
  onOpen: () => void;
}) {
  return (
    <ListRow
      onClick={onOpen}
      title={t("app.data.72", { "0": orderNo(order.number) })}
      subtitle={t("app.orders_screen.142", { "0": order.items.length, "1": formatRelative(order.last_activity_at) })}
      style={{
        borderBottom: last ? "none" : "1px solid var(--border)",
        borderRadius: 0,
      }}
      right={
        <div style={{ textAlign: "right" }}>
          <OrderStatusPill status={order.status} label={order.status_label} />
          <div className="price" style={{ fontSize: 14, marginTop: 4 }}>
            {formatMoney(order.total)}
          </div>
        </div>
      }
    />
  );
}
