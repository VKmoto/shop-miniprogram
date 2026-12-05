import { useState } from "react";
import { ChatCircle, Copy, Package, Truck } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney, formatDateTime, orderNo, uuid } from "../../lib/format";
import { hapticNotify, openExternal } from "../../lib/host";
import { TopBar } from "../../components/TopBar";
import { Button } from "../../components/Button";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { ChatThread } from "../../components/ChatThread";
import type { OrderTimeline } from "../../lib/types";

export function OrderDetailScreen({ number }: { number: string }) {
  const { data, loading, error, reload } = useApi(
    () => api.orderTimeline(number),
    [number],
  );

  return (
    <div className="screen" style={{ paddingBottom: "calc(var(--safe-bottom) + 16px)" }}>
      <TopBar title={`Заказ №${orderNo(number)}`} back />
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
              title="Заказ не найден"
              description="Возможно, он ещё не появился."
            />
          )}
          content={(order) => <OrderBody order={order} onReload={reload} />}
        />
      </div>
    </div>
  );
}

function OrderBody({ order, onReload }: { order: OrderTimeline; onReload: () => void }) {
  const [copied, setCopied] = useState(false);
  const [consenting, setConsenting] = useState(false);

  const consentOnce = async () => {
    setConsenting(true);
    try {
      await api.consentContact(order.number, uuid());
      hapticNotify("success");
      onReload();
    } catch {
      hapticNotify("error");
    } finally {
      setConsenting(false);
    }
  };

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
              aria-label="Скопировать трек-номер"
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

      {/* Чат с продавцом — основной канал связи (минимум бота, максимум мини-аппа). */}
      <div className="stack" style={{ gap: 8 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          Чат с продавцом
        </div>
        <ChatThread number={order.number} me="buyer" />
      </div>

      {/* Timeline */}
      <div className="card" style={{ padding: 16 }}>
        <div className="section-title">История заказа</div>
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

      {/* Seller contact appears only when backend provided it (approved + consented). */}
      {order.contact ? (
        <div className="card stack" style={{ padding: 16, gap: 12 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>
            Продавец
          </div>
          <Button
            block
            icon={<ChatCircle size={20} weight="bold" />}
            onClick={() => {
              if (order.contact?.seller_link) openExternal(order.contact.seller_link);
            }}
            disabled={!order.contact.seller_link}
          >
            Написать продавцу
          </Button>
          {order.contact.seller_phone ? (
            <a
              href={`tel:${order.contact.seller_phone}`}
              className="pressable"
              style={{
                textAlign: "center",
                color: "var(--primary)",
                fontWeight: 600,
                padding: 12,
              }}
            >
              {order.contact.seller_phone}
            </a>
          ) : null}
        </div>
      ) : (
        <p className="muted" style={{ fontSize: 14, textAlign: "center", padding: "8px 0" }}>
          Контакт продавца появится после подтверждения заказа.
        </p>
      )}

      {/* If buyer hasn't consented and seller_link not yet available, offer consent. */}
      {!order.contact ? (
        <Button
          variant="secondary"
          block
          loading={consenting}
          onClick={() => void consentOnce()}
        >
          Разрешить продавцу связаться
        </Button>
      ) : null}
    </div>
  );
}
