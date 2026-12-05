import type {
  Cart, Category, ChatMessage, CheckoutDelivery, Delivery, OrderStatus, OrderSummary,
  OwnerOrderFull, OwnerProduct, OwnerSettings, PaymentDetail, Product,
} from "../lib/types";

let seq = 1000;
const nid = () => String(++seq);

export interface StoredItem { id: string; title_snap: string; price_snap: string; qty: number; checklist: { done: boolean }; }

export const state = {
  role: "owner" as "owner" | "buyer",
  categories: [
    { id: "c-honey", name: "Мёд", emoji: "🍯", parent_id: null, children: [] },
    { id: "c-tea", name: "Травы и чай", emoji: "🌿", parent_id: null, children: [] },
    { id: "c-pastille", name: "Пастила", emoji: "🍎", parent_id: null, children: [] },
    { id: "c-choco", name: "Шоколад", emoji: "🍫", parent_id: null, children: [] },
  ] as Category[],
  products: [] as OwnerProduct[],
  cart: [] as Cart["items"],
  orders: [] as (OwnerOrderFull & { customer_name: string })[],
  payment: [
    { id: "p1", label: "Карта", value: "2202 2036 1234 5678", is_active: true },
    { id: "p2", label: "СБП по телефону", value: "+7 900 000-00-00", is_active: false },
  ] as PaymentDetail[],
  settings: {
    n_days_reminder: 3,
    reminder_value: 4,
    reminder_unit: "hours",
    retention_days: 30,
    delivery_options: [
      { id: "d-courier", label: "Курьер", approx_price: "300.00", note: "по городу" },
      { id: "d-pickup", label: "Самовывоз", approx_price: "0.00", note: "м. Рыбная" },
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
    `Заказ №${o.number.replace(/^#/, "")}`,
    ...o.items.map((i) => `${i.title_snap} × ${i.qty} — ${i.price_snap}`),
    `Итого: ${o.total}`,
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
  mk("Мёд гречишный", "450.00", "c-honey", "Тёмный гречишный мёд, июль, 500 мл.", 12, "🍯"),
  mk("Мёд акациевый", "520.00", "c-honey", "Светлый, нежный, не кристаллизуется.", 8, "🍯"),
  mk("Травяной чай", "310.00", "c-tea", "Сбор: чабрец, душица, зверобой. 100 г.", 20, "🌿"),
  mk("Пастила яблочная", "260.00", "c-pastille", "Натуральная, без сахара. 200 г.", 15, "🍎"),
  mk("Шоколад горький", "390.00", "c-choco", "72% какао, ручной работы. 90 г.", 25, "🍫"),
  mk("Шоколад с мёдом", "410.00", "c-choco", "Молочный шоколад с гречишным мёдом.", 10, "🍫"),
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
    number, status: "new", status_label: "Новый", total,
    created_at: iso(0), last_activity_at: iso(0),
    items, history: [{ from_status: null, to_status: "new", actor: opts.source, note: "", created_at: iso(0) }],
    delivery: { name: opts.delivery.name, phone: opts.delivery.phone, address: opts.delivery.address, comment: opts.delivery.comment, option_id: opts.delivery.option_id, tracking: opts.delivery.tracking },
    customer_phone: opts.customerPhone, customer_name: opts.customerName, tracking: opts.delivery.tracking ?? null,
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
  new: "Новый", approved: "Принят", assembling: "Собирается", shipped: "Отправлен", completed: "Завершён", cancelled: "Отменён",
};

export const emptyDelivery = (): Delivery => ({ name: "", phone: "", address: "", comment: "" });
