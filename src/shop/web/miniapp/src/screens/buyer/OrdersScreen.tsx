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

export function OrdersScreen() {
  const router = useRouter();
  const { data, loading, error, reload } = useApi(() => api.myOrders(), []);

  return (
    <div className="screen screen--with-nav">
      <TopBar title="Мои заказы" />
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
              title="Заказов пока нет"
              description="Оформите первый заказ в каталоге."
              action={
                <Button onClick={() => router.navigate("/catalog")}>В каталог</Button>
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
      title={`Заказ №${orderNo(order.number)}`}
      subtitle={`${order.items.length} поз. · ${formatRelative(order.last_activity_at)}`}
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
