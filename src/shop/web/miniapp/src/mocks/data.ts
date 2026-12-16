import type {
  Cart, Category, ChatMessage, CheckoutDelivery, Delivery, OrderStatus, OrderSummary,
  OwnerOrderFull, OwnerProduct, OwnerSettings, PaymentDetail, Product,
} from "../lib/types";
import { t } from "../lib/i18n";

let seq = 1000;
const nid = () => String(++seq);

export interface StoredItem { id: string; title_snap: string; price_snap: string; qty: number; checklist: { done: boolean }; }

export const state = {
  role: "owner" as "owner" | "buyer",
  categories: [
    { id: "c-honey", name: t("app.data.62"), emoji: "🍯", parent_id: null, children: [] },
    { id: "c-tea", name: t("app.data.63"), emoji: "🌿", parent_id: null, children: [] },
    { id: "c-pastille", name: t("app.data.64"), emoji: "🍎", parent_id: null, children: [] },
    { id: "c-choco", name: t("app.data.65"), emoji: "🍫", parent_id: null, children: [] },
  ] as Category[],
  products: [] as OwnerProduct[],
  cart: [] as Cart["items"],
  orders: [] as (OwnerOrderFull & { customer_name: string })[],
  payment: [
    { id: "p1", label: t("app.data.66"), value: "2202 2036 1234 5678", is_active: true },
    { id: "p2", label: t("app.data.67"), value: "+7 900 000-00-00", is_active: false },
  ] as PaymentDetail[],
  settings: {
    n_days_reminder: 3,
    reminder_value: 4,
    reminder_unit: "hours",
    retention_days: 30,
    delivery_options: [
      { id: "d-courier", label: t("app.data.68"), approx_price: "300.00", note: t("app.data.69") },
      { id: "d-pickup", label: t("app.data.70"), approx_price: "0.00", note: t("app.data.71") },
    ],
  } as OwnerSettings,
  /** Чаты заказов по номеру; карточка заказа добавляется лениво при первом открытии. */
  chats: {} as Record<string, ChatMessage[]>,
  attempts: new Map<string, string>(),
};

/** Сообщение чата для мока: карточка заказа (is_system) при первом открытии. */
export function ensureChat(number: string): ChatMessage[] | null {
  if (state.chats[number]) return state.chats[number];
  const o = state.orders.find((x) => x.number === number || `#${x.number}` === number);
  if (!o) return null;
  const card = [
    t("app.data.72", { "0": o.number.replace(/^#/, "") }),
    ...o.items.map((i) => `${i.title_snap} × ${i.qty} — ${i.price_snap}`),
    t("app.data.73", { "0": o.total }),
  ].join("\n");
  state.chats[number] = [
    { id: nid(), author: "buyer", text: card, is_system: true, created_at: o.created_at },
  ];
  return state.chats[number];
}

function mk(
  title: string, price: string, category_id: string, description: string, stock: number | null, emoji: string,
): OwnerProduct {
  const id = nid();
  return {
    id, title, description, price, stock, category_id, is_active: true, position: 0,
    media: [{ id: nid(), kind: "photo", url: `/media/${id}?emoji=${encodeURIComponent(emoji)}` }],
  };
}

state.products.push(
  mk(t("app.data.74"), "450.00", "c-honey", t("app.data.75"), 12, "🍯"),
  mk(t("app.data.76"), "520.00", "c-honey", t("app.data.77"), 8, "🍯"),
  mk(t("app.data.78"), "310.00", "c-tea", t("app.data.79"), 20, "🌿"),
  mk(t("app.data.80"), "260.00", "c-pastille", t("app.data.81"), 15, "🍎"),
  mk(t("app.data.82"), "390.00", "c-choco", t("app.data.83"), 25, "🍫"),
  mk(t("app.data.84"), "410.00", "c-choco", t("app.data.85"), 10, "🍫"),
);

const catalogProduct = (p: OwnerProduct) => ({
  id: p.id, title: p.title, price: p.price, category_id: p.category_id,
  media: p.media.map((m) => ({ id: m.id, kind: m.kind, thumbnail_url: m.url })),
});
export const catalogProducts = () => state.products.filter((p) => p.is_active).map(catalogProduct);

export function fullProduct(id: string): Product | null {
  const p = state.products.find((x) => x.id === id);
  if (!p) return null;
  return { id: p.id, title: p.title, description: p.description, price: p.price, stock: p.stock, category_id: p.category_id, media: p.media };
}

/* money helpers: cents via BigInt so no float drift in mocks */
export function priceToCents(price: string): bigint {
  const [i, f] = price.replace(/[^0-9.]/g, "").split(".");
  return BigInt(i || "0") * 100n + BigInt((f ?? "00").padEnd(2, "0").slice(0, 2));
}
export function centsToStr(c: bigint): string {
  const whole = (c / 100n).toString();
  const frac = (c % 100n).toString().padStart(2, "0");
  return `${whole}.${frac}`;
}
export function cartShape(items: Cart["items"]): Cart {
  let count = 0; let cents = 0n;
  for (const it of items) { count += it.qty; cents += priceToCents(it.price) * BigInt(it.qty); }
  return { items, items_count: count, total: centsToStr(cents) };
}

export function recalcCart(): Cart { return cartShape(state.cart); }

export function addToCart(product_id: string, qty: number): Cart {
  const p = state.products.find((x) => x.id === product_id);
  if (!p) throw new Error("product not found");
  const ex = state.cart.find((i) => i.product_id === product_id);
  if (ex) ex.qty += qty;
  else state.cart.push({ product_id, title: p.title, price: p.price, qty });
  return recalcCart();
}
export function setCart(product_id: string, qty: number): Cart {
  if (qty <= 0) return removeFromCart(product_id);
  const ex = state.cart.find((i) => i.product_id === product_id);
  if (ex) ex.qty = qty;
  else { const p = state.products.find((x) => x.id === product_id); if (p) state.cart.push({ product_id, title: p.title, price: p.price, qty }); }
  return recalcCart();
}
export function removeFromCart(product_id: string): Cart {
  state.cart = state.cart.filter((i) => i.product_id !== product_id);
  return recalcCart();
}

const iso = (d = 0) => new Date(Date.now() - d * 3600_000).toISOString();

export function createOrder(opts: {
  delivery: CheckoutDelivery; source: string; platform: string; customerName: string; customerPhone: string;
  items: { title: string; qty: number; price: string; product_id?: string }[];
}): OwnerOrderFull & { customer_name: string } {
  const number = String(10000 + state.orders.length + 1);
  const items: StoredItem[] = opts.items.map((i) => ({
    id: nid(), title_snap: i.title, price_snap: i.price, qty: i.qty, checklist: { done: false },
  }));
  const total = centsToStr(items.reduce((s, it) => s + priceToCents(it.price_snap) * BigInt(it.qty), 0n));
  const order: OwnerOrderFull & { customer_name: string } = {
    number, status: "new", status_label: t("app.order_status_pill.32"), total,
    created_at: iso(0), last_activity_at: iso(0),
    items, history: [{ from_status: null, to_status: "new", actor: opts.source, note: "", created_at: iso(0) }],
    delivery: { name: opts.delivery.name, phone: opts.delivery.phone, address: opts.delivery.address, comment: opts.delivery.comment, option_id: opts.delivery.option_id, tracking: opts.delivery.tracking },
    customer_phone: opts.customerPhone, customer_name: opts.customerName, tracking: opts.delivery.tracking ?? null,
    paid: false,
  };
  state.orders.unshift(order);
  return order;
}

export function summaryOf(o: OwnerOrderFull): OrderSummary {
  return {
    number: o.number, status: o.status, status_label: o.status_label, total: o.total,
    created_at: o.created_at, items: o.items.map((i) => ({ title: i.title_snap, qty: i.qty, price: i.price_snap })),
    tracking: o.tracking ?? undefined, last_activity_at: o.last_activity_at,
  };
}

export const STATUS_LABELS: Record<OrderStatus, string> = {
  new: t("app.order_status_pill.32"), approved: t("app.order_status_pill.33"), assembling: t("app.order_status_pill.34"), shipped: t("app.order_status_pill.35"), completed: t("app.order_status_pill.36"), cancelled: t("app.order_status_pill.37"),
};

export const emptyDelivery = (): Delivery => ({ name: "", phone: "", address: "", comment: "" });
