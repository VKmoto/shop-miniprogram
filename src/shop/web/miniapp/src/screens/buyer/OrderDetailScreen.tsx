import { useState } from "react";
import { ChatCircle, Copy, Package, Truck } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney, formatDateTime, orderNo } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { TopBar } from "../../components/TopBar";
import { Button } from "../../components/Button";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { useRouter } from "../../router";
import type { OrderTimeline } from "../../lib/types";
import { t } from "../../lib/i18n";

export function OrderDetailScreen({ number }: { number: string }) {
  const { data, loading, error, reload } = useApi(
    () => api.orderTimeline(number),
    [number],
  );

  return (
    <div className="screen" style={{ paddingBottom: "calc(var(--safe-bottom) + 16px)" }}>
      <TopBar title={t("app.data.72", { "0": orderNo(number) })} back />
      <div className="screen__inner" style={{ paddingTop: 12 }}>
        <ScreenState
          loading={loading}
          error={error}
          data={data}
          reload={reload}
          skeleton={<SkeletonText lines={5} />}
          empty={() => (
            <EmptyState
              icon={<Package size={40} weight="duotone" />}
              title={t("app.order_detail_screen.133")}
              description={t("app.order_detail_screen.134")}
            />
          )}
          content={(order) => <OrderBody order={order} />}
        />
      </div>
    </div>
  );
}

function OrderBody({ order }: { order: OrderTimeline }) {
  const navigate = useRouter().navigate;
  const [copied, setCopied] = useState(false);

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="card" style={{ padding: 16 }}>
        <OrderStatusPill status={order.status} label={order.status_label} />
        {order.tracking ? (
          <div className="row" style={{ marginTop: 12 }}>
            <Truck size={20} weight="duotone" color="var(--text-muted)" />
            <span style={{ fontWeight: 600 }}>{order.tracking}</span>
            <button
              type="button"
              className="pressable"
              aria-label={t("app.order_detail_screen.135")}
              onClick={() => {
                void navigator.clipboard?.writeText(order.tracking ?? "");
                setCopied(true);
                hapticNotify("success");
                setTimeout(() => setCopied(false), 1500);
              }}
              style={{
                marginLeft: "auto",
                width: 44,
                height: 44,
                border: 0,
                background: "transparent",
                color: copied ? "var(--success)" : "var(--text-muted)",
                cursor: "pointer",
              }}
            >
              <Copy size={18} />
            </button>
          </div>
        ) : null}
      </div>

      {/* Чат с продавцом — отдельным экраном: в карточке он занимал полэкрана
          и перехватывал свайпы, из-за чего ниже не добраться. */}
      <div className="card stack" style={{ padding: 16, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          {t("app.order_detail_screen.136")}
        </div>
        <Button
          variant="secondary"
          block
          icon={<ChatCircle size={18} weight="duotone" />}
          onClick={() => navigate(`/order/${encodeURIComponent(order.number)}/chat`)}
        >
          {t("app.order_detail_screen.137")}
        </Button>
      </div>

      {/* Timeline */}
      <div className="card" style={{ padding: 16 }}>
        <div className="section-title">{t("app.order_detail_screen.138")}</div>
        <ol style={{ listStyle: "none", margin: "12px 0 0", padding: 0, position: "relative" }}>
          {order.timeline.map((ev, idx) => {
            const last = idx === order.timeline.length - 1;
            return (
              <li key={`${ev.status}-${idx}`} style={{ position: "relative", paddingLeft: 26, paddingBottom: last ? 0 : 18 }}>
                {!last ? (
                  <span
                    aria-hidden
                    style={{
                      position: "absolute",
                      left: 6,
                      top: 16,
                      bottom: -2,
                      width: 2,
                      background: "var(--border)",
                    }}
                  />
                ) : null}
                <span
                  aria-hidden
                  style={{
                    position: "absolute",
                    left: 0,
                    top: 4,
                    width: 14,
                    height: 14,
                    borderRadius: "50%",
                    background: last ? "var(--primary)" : "var(--brand-leaf)",
                    border: "2px solid var(--surface)",
                  }}
                />
                <div style={{ fontWeight: 600, fontSize: 15 }}>{ev.status_label}</div>
                <div className="muted" style={{ fontSize: 13 }}>
                  {formatDateTime(ev.at)}
                </div>
              </li>
            );
          })}
        </ol>
      </div>

      {/* Отдельного блока с телефоном/ссылкой продавца нет: общение идёт в чате
          заказа (так решено — максимум в мини-аппе). Раньше здесь висела
          неактивная кнопка «Написать продавцу», хотя контакты не заполняются. */}
    </div>
  );
}
