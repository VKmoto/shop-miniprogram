import { http, HttpResponse } from "msw";
import {
  addToCart, catalogProducts, centsToStr, createOrder, ensureChat, fullProduct, priceToCents,
  recalcCart, removeFromCart, setCart, state, STATUS_LABELS, summaryOf,
} from "./data";
import type { OrderStatus } from "../lib/types";
import { t } from "../lib/i18n";

// Тело ответа ограничено JSON-типами msw: моки отдают только plain-данные.
type JsonBody = NonNullable<Parameters<typeof HttpResponse.json>[0]>;
const json = (v: JsonBody, status = 200) => HttpResponse.json(v, { status });
const notFound = (code = "not_found", message = t("app.handlers.86")) => json({ error: { code, message } }, 404);

// Buyer "me" toggles role via ?role=buyer for demos; default owner to exercise admin.
const me = () => {
  const role = new URL(window.location.href).searchParams.get("role") === "buyer" ? "buyer" : "owner";
  state.role = role;
  return { role, display_name: role === "owner" ? t("app.handlers.87") : t("app.handlers.88"), contact_shared: true };
};

const timelineFor = (o: (typeof state.orders)[number]) => ({
  number: o.number, status: o.status, status_label: STATUS_LABELS[o.status],
  timeline: o.history.map((h) => ({ status: h.to_status, status_label: STATUS_LABELS[h.to_status], at: h.created_at })),
  tracking: o.tracking ?? undefined,
  // contact only after approved AND consent — emulate: approved+ and a consented flag
  contact: o.status !== "new" && o.status !== "cancelled" ? { seller_link: "https://t.me/shop_owner", seller_phone: "+7 900 000-00-00" } : null,
});

export const handlers = [
  http.get("/api/me", () => json(me())),
  http.get("/api/catalog", () => json({ categories: state.categories, products: catalogProducts() })),
  http.get("/api/product/:id", ({ params }) => {
    const p = fullProduct(String(params.id));
    return p ? json(p) : notFound("product_not_found", t("app.handlers.89"));
  }),

  http.get("/api/cart", () => json(recalcCart())),
  http.post("/api/cart/add", async ({ request }) => {
    const b = (await request.json()) as { product_id: string; qty: number };
    return json(addToCart(b.product_id, b.qty ?? 1));
  }),
  http.post("/api/cart/set", async ({ request }) => {
    const b = (await request.json()) as { product_id: string; qty: number };
    return json(setCart(b.product_id, b.qty));
  }),
  http.post("/api/cart/remove", async ({ request }) => {
    const b = (await request.json()) as { product_id: string };
    return json(removeFromCart(b.product_id));
  }),

  http.post("/api/orders/checkout", async ({ request }) => {
    const b = (await request.json()) as { delivery: any; consent_contact: boolean; attempt_id: string };
    const cached = state.attempts.get(b.attempt_id);
    if (cached) {
      const o = state.orders.find((x) => x.number === cached)!;
      return json({ order_number: o.number, total: o.total, total_items: o.items.reduce((s, i) => s + i.qty, 0) });
    }
    if (!state.cart.length) return json({ error: { code: "empty_cart", message: t("app.handlers.90") } }, 400);
    const order = createOrder({
      delivery: b.delivery, source: "miniapp", platform: "web",
      customerName: b.delivery.name, customerPhone: b.delivery.phone,
      items: state.cart.map((i) => ({ title: i.title, qty: i.qty, price: i.price, product_id: i.product_id })),
    });
    state.attempts.set(b.attempt_id, order.number);
    state.cart = [];
    return json({ order_number: order.number, total: order.total, total_items: order.items.reduce((s, i) => s + i.qty, 0) });
  }),

  http.get("/api/delivery-options", () => json(state.settings.delivery_options)),

  http.get("/api/orders/mine", () => json({ orders: state.orders.map(summaryOf) })),
  http.get("/api/orders/:number/timeline", ({ params }) => {
    const o = state.orders.find((x) => x.number === String(params.number));
    return o ? json(timelineFor(o)) : notFound();
  }),
  http.post("/api/orders/:number/consent-contact", () => json({ ok: true })),

  // ---- Чат заказа ----
  http.get("/api/orders/:number/messages", ({ params }) => {
    const msgs = ensureChat(String(params.number));
    return msgs ? json({ messages: msgs }) : notFound();
  }),
  http.post("/api/orders/:number/messages", async ({ params, request }) => {
    const msgs = ensureChat(String(params.number));
    if (!msgs) return notFound();
    const b = (await request.json()) as { text: string };
    const text = (b.text ?? "").trim();
    if (!text) return json({ error: { code: "empty_message", message: t("app.handlers.91") } }, 400);
    const author: "buyer" | "owner" = state.role === "owner" ? "owner" : "buyer";
    const m = { id: "m-" + Math.random().toString(36).slice(2, 8), author, text, is_system: false, created_at: new Date().toISOString() };
    msgs.push(m);
    return json(m);
  }),
  http.post("/api/orders/:number/messages/photo", async ({ params }) => {
    const msgs = ensureChat(String(params.number));
    if (!msgs) return notFound();
    const author: "buyer" | "owner" = state.role === "owner" ? "owner" : "buyer";
    // Заглушка фото: inline-SVG data-URL (без бэкенда <img> должен что-то показать).
    const photo =
      "data:image/svg+xml;utf8," +
      encodeURIComponent(
        "<svg xmlns='http://www.w3.org/2000/svg' width='260' height='180'>" +
          "<rect width='100%' height='100%' fill='#EADFCB'/>" +
          t("app.handlers.92") +
          "</svg>",
      );
    const m = { id: "m-" + Math.random().toString(36).slice(2, 8), author, text: "", is_system: false, created_at: new Date().toISOString(), photo_url: photo };
    msgs.push(m);
    return json(m);
  }),
  http.post("/api/owner/orders/:number/payment-details", async ({ params }) => {
    const msgs = ensureChat(String(params.number));
    if (!msgs) return notFound();
    const active = state.payment.find((x) => x.is_active);
    if (!active) return json({ error: { code: "no_payment_details", message: t("app.handlers.93") } }, 400);
    const body = active.label ? `${active.label}\n${active.value}` : active.value;
    const m = { id: "m-" + Math.random().toString(36).slice(2, 8), author: "owner" as const, text: t("app.handlers.94", { "0": body }), is_system: false, created_at: new Date().toISOString() };
    msgs.push(m);
    return json(m);
  }),

  // ---- Owner ----
  http.get("/api/owner/stats", () => {
    const by: Record<string, number> = {};
    let cents = 0n;
    for (const o of state.orders) {
      by[o.status] = (by[o.status] ?? 0) + 1;
      if (o.status !== "cancelled") cents += priceToCents(o.total);
    }
    return json({
      orders_by_status: by, revenue_total: centsToStr(cents), revenue_period: centsToStr(cents),
      top_products: [{ title: t("app.data.74"), qty: 24, unit: t("app.handlers.95") }, { title: t("app.data.82"), qty: 18, unit: t("app.handlers.95") }],
      repeat_customers: 4, total_customers: 12,
      by_source: { telegram: 5, max: 3, miniapp: 2, phone: 1, other: 1 },
    });
  }),
  http.get("/api/owner/orders", ({ request }) => {
    const url = new URL(request.url);
    const status = url.searchParams.get("status");
    const q = (url.searchParams.get("q") ?? "").toLowerCase();
    let list = state.orders.slice();
    if (status) list = list.filter((o) => o.status === status);
    if (q) list = list.filter((o) => `${o.customer_name} ${o.customer_phone} ${o.number}`.toLowerCase().includes(q));
    return json({ orders: list.map((o) => ({ ...summaryOf(o), customer_name: o.customer_name, customer_phone: o.customer_phone, platform: "web", source: "miniapp", delivery: o.delivery, checklist_done: o.items.filter((i) => i.checklist.done).length, checklist_total: o.items.length })) });
  }),
  http.get("/api/owner/orders/manual", () => notFound()),
  http.get("/api/owner/orders/:number", ({ params }) => {
    const o = state.orders.find((x) => x.number === String(params.number));
    if (!o) return notFound();
    const { customer_name: _cn, ...rest } = o;
    return json(rest);
  }),
  http.post("/api/owner/orders/:number/status", async ({ params, request }) => {
    const b = (await request.json()) as { to_status: OrderStatus; note?: string };
    const o = state.orders.find((x) => x.number === String(params.number));
    if (!o) return notFound();
    o.history.push({ from_status: o.status, to_status: b.to_status, actor: "owner", note: b.note ?? "", created_at: new Date().toISOString() });
    o.status = b.to_status; o.status_label = STATUS_LABELS[b.to_status]; o.last_activity_at = new Date().toISOString();
    return json({ ok: true });
  }),
  http.post("/api/owner/orders/:number/tracking", async ({ params, request }) => {
    const b = (await request.json()) as { tracking: string };
    const o = state.orders.find((x) => x.number === String(params.number));
    if (!o) return notFound();
    o.tracking = b.tracking; o.delivery.tracking = b.tracking;
    return json({ ok: true });
  }),
  http.post("/api/owner/orders/:number/checklist/:item_id", async ({ params, request }) => {
    const b = (await request.json()) as { done: boolean };
    const o = state.orders.find((x) => x.number === String(params.number));
    const it = o?.items.find((i) => i.id === String(params.item_id));
    if (!it) return notFound();
    it.checklist.done = b.done;
    return json({ ok: true });
  }),
  http.post("/api/owner/orders/manual", async ({ request }) => {
    const b = (await request.json()) as any;
    const order = createOrder({
      delivery: b.delivery, source: b.source, platform: b.platform,
      customerName: b.customer_name, customerPhone: b.customer_phone,
      items: b.items.map((i: { product_id: string; qty: number }) => {
        const p = state.products.find((x) => x.id === i.product_id)!;
        return { title: p.title, qty: i.qty, price: p.price };
      }),
    });
    return json({ order_number: order.number });
  }),

  http.get("/api/owner/products", () => json(state.products)),
  http.post("/api/owner/products", async ({ request }) => {
    const b = (await request.json()) as any;
    const id = String(Number(state.products[state.products.length - 1]?.id ?? 1000) + 1);
    state.products.push({ id, title: b.title, description: b.description ?? "", price: b.price, stock: b.stock ?? null, category_id: b.category_id, is_active: true, position: 0, media: [] });
    return json({ id });
  }),
  http.patch("/api/owner/products/:id", async ({ params, request }) => {
    const b = (await request.json()) as any;
    const p = state.products.find((x) => x.id === String(params.id));
    if (!p) return notFound();
    Object.assign(p, b);
    return json({ ok: true });
  }),
  http.post("/api/owner/products/:id/hide", ({ params }) => { const p = state.products.find((x) => x.id === String(params.id)); if (p) p.is_active = false; return json({ ok: true }); }),
  http.post("/api/owner/products/:id/show", ({ params }) => { const p = state.products.find((x) => x.id === String(params.id)); if (p) p.is_active = true; return json({ ok: true }); }),
  http.delete("/api/owner/products/:id", ({ params }) => { state.products = state.products.filter((x) => x.id !== String(params.id)); return json({ ok: true }); }),
  http.post("/api/owner/products/:id/media", () => json({ media_id: "m-" + Math.random().toString(36).slice(2, 8) })),
  http.delete("/api/owner/media/:id", () => json({ ok: true })),

  http.get("/api/owner/categories", () => json(state.categories)),
  http.post("/api/owner/categories", async ({ request }) => {
    const b = (await request.json()) as any;
    const id = "c-" + Math.random().toString(36).slice(2, 7);
    state.categories.push({ id, name: b.name, emoji: b.emoji ?? "", parent_id: b.parent_id, children: [] });
    return json({ id });
  }),

  http.get("/api/owner/payment-details", () => json(state.payment)),
  http.post("/api/owner/payment-details", async ({ request }) => {
    const b = (await request.json()) as { label: string; value: string };
    const id = "p-" + Math.random().toString(36).slice(2, 7);
    // актуальный ровно один: если активных нет — первый становится актуальным.
    const hasActive = state.payment.some((x) => x.is_active);
    state.payment.push({ id, label: b.label, value: b.value, is_active: !hasActive });
    return json({ id });
  }),
  http.patch("/api/owner/payment-details/:id", async ({ params, request }) => {
    const b = (await request.json()) as any;
    const d = state.payment.find((x) => x.id === String(params.id));
    if (d) {
      if ("is_active" in b && b.is_active) {
        state.payment.forEach((x) => { x.is_active = false; });
      }
      Object.assign(d, b);
    }
    return json({ ok: true });
  }),
  http.delete("/api/owner/payment-details/:id", ({ params }) => { state.payment = state.payment.filter((x) => x.id !== String(params.id)); return json({ ok: true }); }),

  http.get("/api/owner/settings", () => json(state.settings)),
  http.patch("/api/owner/settings", async ({ request }) => {
    const b = (await request.json()) as any;
    Object.assign(state.settings, b);
    return json({ ok: true });
  }),

  // media proxy placeholder (SVG by emoji query) so thumbnails render
  http.get("/media/:id", ({ request }) => {
    const url = new URL(request.url);
    const emoji = decodeURIComponent(url.searchParams.get("emoji") ?? "🛍️");
    const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='400' height='400'><rect width='100%' height='100%' fill='%23F1EBE0'/><text x='50%' y='54%' font-size='140' text-anchor='middle'>${emoji}</text></svg>`;
    return new HttpResponse(svg, { headers: { "Content-Type": "image/svg+xml" } });
  }),
];
