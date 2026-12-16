import { useEffect, useState, type CSSProperties } from "react";
import { Check, CheckSquare, ChatCircleDots, Phone, Plus, Trash, Truck } from "@phosphor-icons/react";
import { api, ApiRequestError } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney, formatDateTime, orderNo } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { Modal } from "../../components/Modal";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { OrderStatusPill } from "../../components/OrderStatusPill";
import { Stepper } from "../../components/Stepper";
import { AddItemModal } from "./AddItemModal";
import { useRouter } from "../../router";
import type { OrderStatus, OwnerOrderFull } from "../../lib/types";
import { t } from "../../lib/i18n";

/** Маленькая кнопка «−/+» в строке состава заказа. */
const stepBtnStyle: CSSProperties = {
  width: 32,
  height: 32,
  borderRadius: "var(--radius-sm)",
  border: "1px solid var(--border)",
  background: "var(--surface)",
  color: "var(--text)",
  fontWeight: 700,
  fontSize: 16,
  lineHeight: "1",
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
  cursor: "pointer",
};

// Allowed transitions per DESIGN/flow.
const TRANSITIONS: Record<OrderStatus, OrderStatus[]> = {
  new: ["approved", "cancelled"],
  approved: ["assembling", "cancelled"],
  assembling: ["shipped", "cancelled"],
  shipped: ["completed"],
  completed: [],
  cancelled: [],
};

const NEXT_LABEL: Record<OrderStatus, string> = {
  new: t("app.admin_order_detail_screen.237"),
  approved: t("app.admin_order_detail_screen.238"),
  assembling: t("app.chat_thread.18"),
  shipped: t("app.admin_order_detail_screen.239"),
  completed: t("app.order_status_pill.36"),
  cancelled: t("app.order_status_pill.37"),
};

export function AdminOrderDetailScreen({ number }: { number: string }) {
  const { data, loading, error, reload } = useApi(
    () => api.ownerOrder(number),
    [number],
  );

  return (
    <AdminShell title={t("app.data.72", { "0": orderNo(number) })} back>
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonText lines={8} />}
        empty={() => <div className="muted">{t("app.order_detail_screen.133")}</div>}
        content={(order) => <Body order={order} onReload={reload} />}
      />
    </AdminShell>
  );
}

function Body({ order, onReload }: { order: OwnerOrderFull; onReload: () => void }) {
  const navigate = useRouter().navigate;
  const [busy, setBusy] = useState(false);
  const [tracking, setTracking] = useState(order.tracking ?? "");
  const [paid, setPaid] = useState(order.paid);
  useEffect(() => {
    setPaid(order.paid);
  }, [order]);
  // Чек-лист сборки — всплывающее окно, а не блок в ленте: во время сборки
  // владелице нужен только список позиций с галочками и кнопка «Готово».
  const [checklistOpen, setChecklistOpen] = useState(false);
  // Отметки держим локально и обновляем сразу: если после каждого нажатия
  // перезагружать экран (onReload), он уходит в скелетон и окно закрывается.
  const [items, setItems] = useState(order.items);
  useEffect(() => {
    setItems(order.items);
  }, [order]);

  const doneCount = items.filter((it) => it.checklist.done).length;
  const itemsCount = items.length;

  // Состав можно править только ДО отправки (новый / принят / собирается).
  const editable = ["new", "approved", "assembling"].includes(order.status);
  const [addOpen, setAddOpen] = useState(false);
  const [editBusy, setEditBusy] = useState(false);

  const changeQty = async (itemId: string, qty: number) => {
    if (editBusy) return;
    setEditBusy(true);
    try {
      if (qty <= 0) {
        await api.ownerOrderRemoveItem(order.number, itemId);
      } else {
        await api.ownerOrderSetItemQty(order.number, itemId, qty);
      }
      hapticNotify("success");
      onReload();
    } catch (e) {
      hapticNotify("error");
      if (e instanceof ApiRequestError && e.message) alert(e.message);
    } finally {
      setEditBusy(false);
    }
  };

  const removeItem = async (itemId: string) => {
    if (editBusy) return;
    setEditBusy(true);
    try {
      await api.ownerOrderRemoveItem(order.number, itemId);
      hapticNotify("success");
      onReload();
    } catch (e) {
      hapticNotify("error");
      if (e instanceof ApiRequestError && e.message) alert(e.message);
    } finally {
      setEditBusy(false);
    }
  };

  const changeStatus = async (to: OrderStatus) => {
    setBusy(true);
    try {
      await api.ownerOrderStatus(order.number, to);
      hapticNotify("success");
      onReload();
    } catch (e) {
      hapticNotify("error");
      if (e instanceof ApiRequestError && e.message) alert(e.message);
    } finally {
      setBusy(false);
    }
  };

  const deleteOrder = async () => {
    if (!window.confirm(t("app.admin_order_detail_screen.delete_confirm", { "0": order.number }))) return;
    setBusy(true);
    try {
      await api.ownerOrderDelete(order.number);
      hapticNotify("success");
      navigate("/admin/orders", { replace: true });
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const saveTracking = async () => {
    setBusy(true);
    try {
      await api.ownerOrderTracking(order.number, tracking.trim());
      hapticNotify("success");
      onReload();
    } finally {
      setBusy(false);
    }
  };

  const togglePaid = async (next: boolean) => {
    if (busy) return;
    // Оптимистично: галочка встаёт сразу, при ошибке откатываем.
    setPaid(next);
    setBusy(true);
    try {
      await api.ownerOrderPaid(order.number, next);
      hapticNotify("success");
    } catch (e) {
      setPaid(!next);
      hapticNotify("error");
      if (e instanceof ApiRequestError && e.message) alert(e.message);
    } finally {
      setBusy(false);
    }
  };

  const toggleChecklist = async (itemId: string, done: boolean) => {
    // Оптимистично: галочка встаёт сразу, окно не закрывается и не мигает.
    setItems((prev) =>
      prev.map((it) =>
        it.id === itemId ? { ...it, checklist: { ...it.checklist, done } } : it,
      ),
    );
    try {
      await api.ownerChecklist(order.number, itemId, done);
    } catch {
      // Откат при ошибке — иначе галочка соврёт о состоянии на сервере.
      setItems((prev) =>
        prev.map((it) =>
          it.id === itemId ? { ...it, checklist: { ...it.checklist, done: !done } } : it,
        ),
      );
      hapticNotify("error");
    }
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="card" style={{ padding: 16 }}>
        <div className="row row--between">
          <OrderStatusPill status={order.status} label={order.status_label} />
          <span className="price" style={{ fontSize: 20 }}>{formatMoney(order.total)}</span>
        </div>
        <div className="muted" style={{ fontSize: 13, marginTop: 8 }}>
          {t("app.admin_order_detail_screen.240")} {formatDateTime(order.created_at)}
        </div>
        {/* Отметка только для владелицы: покупателю не транслируется. */}
        <label
          className="row"
          style={{ gap: 8, marginTop: 12, fontWeight: 600, cursor: busy ? "default" : "pointer" }}
        >
          <input
            type="checkbox"
            checked={paid}
            disabled={busy}
            onChange={(e) => void togglePaid(e.target.checked)}
            style={{ width: 22, height: 22, accentColor: "var(--primary)" }}
          />
          {t("app.admin_order_detail_screen.paid")}
        </label>
      </div>

      <div className="card stack" style={{ padding: 16, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_order_detail_screen.241")}</div>
        <div><b>{order.customer_name}</b></div>
        {order.customer_phone ? (
          <a href={`tel:${order.customer_phone}`} className="row" style={{ color: "var(--primary)", fontWeight: 600, textDecoration: "none", gap: 6 }}>
            <Phone size={16} /> {order.customer_phone}
          </a>
        ) : null}
      </div>

      <div className="card stack" style={{ padding: 16, gap: 8 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_order_detail_screen.242")}</div>
        {order.delivery.point ? (
          <>
            {/* ПВЗ выбран покупателем кнопками — показываем службу, название и адрес точки */}
            <div style={{ fontWeight: 600 }}>
              {[order.delivery.point.kind_label, order.delivery.point.title]
                .filter(Boolean)
                .join(" · ")}
            </div>
            <div>{order.delivery.point.address}</div>
            {order.delivery.point.work_time ? (
              <div className="muted" style={{ fontSize: 13 }}>
                {t("app.delivery_point_picker.27")} {order.delivery.point.work_time}
              </div>
            ) : null}
          </>
        ) : (
          <div>{order.delivery.address}</div>
        )}
        {order.delivery.delivery_phone ? (
          <div style={{ fontSize: 14 }}>
            {order.delivery.delivery_phone_label || t("app.admin_order_detail_screen.delivery_phone")}
            {": "}
            <a href={`tel:${order.delivery.delivery_phone}`} style={{ color: "var(--primary)", fontWeight: 600, textDecoration: "none" }}>
              {order.delivery.delivery_phone}
            </a>
          </div>
        ) : null}
        {order.delivery.comment ? <div className="muted" style={{ fontSize: 14 }}>«{order.delivery.comment}»</div> : null}
      </div>

      <div className="card stack" style={{ padding: 16, gap: 10 }}>
        <div className="row row--between" style={{ alignItems: "center" }}>
          <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_order_detail_screen.243")}</div>
          {editable ? (
            <button type="button" className="pressable" onClick={() => setAddOpen(true)}
              style={{
                display: "inline-flex", alignItems: "center", gap: 4,
                border: 0, background: "transparent", color: "var(--primary)",
                fontWeight: 700, fontSize: 13, cursor: "pointer", padding: "6px 2px",
              }}>
              <Plus size={16} weight="bold" /> {t("app.admin_categories_screen.194")}
            </button>
          ) : null}
        </div>
        {items.map((it) => (
          <div key={it.id} className="row" style={{ gap: 8, alignItems: "flex-start" }}>
            <Check
              size={18}
              weight="bold"
              style={{
                marginTop: 3,
                color: it.checklist.done ? "var(--primary)" : "var(--border)",
                flexShrink: 0,
              }}
            />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 600 }}>{it.title_snap}</div>
              <div className="muted" style={{ fontSize: 13 }}>
                {it.qty} × {formatMoney(it.price_snap)}
              </div>
            </div>
            {editable ? (
              <div className="row" style={{ gap: 2, flexShrink: 0 }}>
                <button type="button" aria-label={t("app.admin_order_detail_screen.244")} className="pressable"
                  disabled={busy} onClick={() => void changeQty(it.id, it.qty - 1)}
                  style={stepBtnStyle}>
                  −
                </button>
                <button type="button" aria-label={t("app.admin_order_detail_screen.245")} className="pressable"
                  disabled={busy} onClick={() => void changeQty(it.id, it.qty + 1)}
                  style={stepBtnStyle}>
                  +
                </button>
                <button type="button" aria-label={t("app.admin_order_detail_screen.246")} className="pressable"
                  disabled={busy} onClick={() => void removeItem(it.id)}
                  style={{ ...stepBtnStyle, color: "var(--danger)" }}>
                  <Trash size={16} weight="bold" />
                </button>
              </div>
            ) : null}
          </div>
        ))}
        <Button
          variant="secondary"
          block
          icon={<CheckSquare size={18} weight="duotone" />}
          onClick={() => setChecklistOpen(true)}
        >
          {t("app.admin_order_detail_screen.247")} {doneCount} {t("app.admin_order_detail_screen.248")} {itemsCount}
        </Button>
      </div>

      {addOpen ? (
        <AddItemModal
          onClose={() => setAddOpen(false)}
          onAdded={() => { setAddOpen(false); onReload(); }}
          orderNumber={order.number}
        />
      ) : null}

      <Modal
        open={checklistOpen}
        onClose={() => setChecklistOpen(false)}
        title={t("app.admin_order_detail_screen.249")}
      >
        <div className="stack" style={{ gap: 12 }}>
          <div className="muted" style={{ fontSize: 13 }}>{t("app.admin_order_detail_screen.checklist_hint")}          </div>
          {items.map((it) => (
            <label
              key={it.id}
              className="row"
              style={{ gap: 10, alignItems: "flex-start", cursor: "pointer" }}
            >
              <input
                type="checkbox"
                checked={it.checklist.done}
                onChange={(e) => void toggleChecklist(it.id, e.target.checked)}
                style={{ width: 22, height: 22, marginTop: 2, accentColor: "var(--primary)" }}
              />
              <div style={{ flex: 1 }}>
                <div style={{ fontWeight: 600 }}>{it.title_snap}</div>
                <div className="muted" style={{ fontSize: 13 }}>{it.qty} × {formatMoney(it.price_snap)}</div>
              </div>
            </label>
          ))}
          {/* Две кнопки: сборку не всегда можно закончить сразу — «Отложить»
              закрывает окно, ничего не теряя (отметки уже в базе). */}
          <div className="row" style={{ gap: 8 }}>
            <div style={{ flex: 1 }}>
              <Button
                variant="secondary"
                block
                onClick={() => {
                  setChecklistOpen(false);
                  showToast(t("app.admin_order_detail_screen.250"));
                }}
              >
                {t("app.admin_order_detail_screen.251")}
              </Button>
            </div>
            <div style={{ flex: 1 }}>
              <Button
                block
                onClick={() => {
                  setChecklistOpen(false);
                  hapticNotify("success");
                  showToast(
                    doneCount === itemsCount && itemsCount > 0
                      ? t("app.admin_order_detail_screen.252")
                      : t("app.admin_order_detail_screen.253"),
                  );
                }}
              >
                {t("app.admin_order_detail_screen.254")}
              </Button>
            </div>
          </div>
        </div>
      </Modal>

      {/* Чат с покупателем — отдельным экраном: в карточке он занимал полэкрана
          и перехватывал свайпы, из-за чего ниже не добраться. */}
      <div className="card stack" style={{ padding: 16, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          {t("app.admin_order_detail_screen.255")}
        </div>
        <Button
          variant="secondary"
          block
          icon={<ChatCircleDots size={18} weight="duotone" />}
          onClick={() => navigate(`/admin/order/${encodeURIComponent(order.number)}/chat`)}
        >
          {t("app.order_detail_screen.137")}
        </Button>
      </div>

      <div className="card stack" style={{ padding: 16, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_order_detail_screen.256")}</div>
        <Field label={t("app.admin_order_detail_screen.257")} value={tracking} onChange={setTracking} placeholder={t("app.admin_order_detail_screen.258")} />
        <Button variant="secondary" icon={<Truck size={18} />} disabled={busy} onClick={() => void saveTracking()}>
          {t("app.admin_order_detail_screen.259")}
        </Button>
      </div>

      {TRANSITIONS[order.status].length > 0 ? (
        <div className="card stack" style={{ padding: 16, gap: 10 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_order_detail_screen.260")}</div>
          {TRANSITIONS[order.status].map((to) => (
            <Button
              key={to}
              variant={to === "cancelled" ? "danger" : "primary"}
              block
              disabled={busy}
              icon={to === "completed" || to === "approved" ? <Check size={18} /> : undefined}
              onClick={() => void changeStatus(to)}
            >
              {NEXT_LABEL[to]}
            </Button>
          ))}
        </div>
      ) : null}

      <div className="card stack" style={{ padding: 16, gap: 8 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_order_detail_screen.261")}</div>
        {order.history.map((h, i) => (
          <div key={i} style={{ fontSize: 14 }}>
            <b>{h.from_status ?? "—"} → {h.to_status}</b>{" "}
            <span className="muted">· {h.actor} · {formatDateTime(h.created_at)}</span>
            {h.note ? <div className="muted">«{h.note}»</div> : null}
          </div>
        ))}
      </div>

      <div className="card stack" style={{ padding: 16, gap: 8 }}>
        <Button
          variant="danger"
          block
          icon={<Trash size={18} />}
          disabled={busy}
          onClick={() => void deleteOrder()}
        >
          {t("app.admin_order_detail_screen.delete")}
        </Button>
      </div>
    </div>
  );
}
