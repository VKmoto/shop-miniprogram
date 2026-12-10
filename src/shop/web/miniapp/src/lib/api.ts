/* Typed REST client. Every call attaches the raw initData as X-Init-Data.
   On non-2xx we parse {error:{code,message}} and throw an ApiRequestError carrying
   the HTTP status (so callers can distinguish 401 "open from messenger" from a
   transient network blip). */

import { getInitData } from "./host";
import type {
  Cart,
  Catalog,
  Category,
  ChatMessage,
  ChatMessagesResponse,
  CheckoutDelivery,
  CheckoutResponse,
  Delivery,
  Me,
  OrderStatus,
  OrderTimeline,
  OwnerOrderFull,
  OwnerOrdersResponse,
  OwnerProduct,
  OwnerSettings,
  OwnerStats,
  PaymentDetail,
  Product,
  PromoMessage,
  PromoTarget,
  StatsPeriod,
  StockRow,
} from "./types";

export class ApiRequestError extends Error {
  code: string;
  status: number;
  constructor(message: string, code: string, status: number) {
    super(message);
    this.name = "ApiRequestError";
    this.code = code;
    this.status = status;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers ?? {});
  const initData = getInitData();
  if (initData) headers.set("X-Init-Data", initData);
  if (options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });

  let data: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!response.ok) {
    const errObj = (data as { error?: { code?: string; message?: string } })?.error;
    const status = response.status;
    // Понятные причины вместо «Не получилось»: сервер не всегда отвечает JSON
    // (например, 413 от aiohttp приходит простым текстом).
    const byStatus: Record<number, string> = {
      401: "Нужно открыть из мессенджера",
      403: "Нет доступа",
      413: "Файл слишком большой: видео — до 50 МБ, фото — до 10 МБ",
      503: "Магазин перезагружается, попробуйте через минуту",
      504: "Сервер не ответил вовремя, попробуйте ещё раз",
    };
    const message =
      errObj?.message ??
      byStatus[status] ??
      "Не получилось. Попробуйте ещё раз";
    throw new ApiRequestError(message, errObj?.code ?? "error", status);
  }

  return data as T;
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    body: body === undefined ? "{}" : JSON.stringify(body),
  });
}

function patch<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: "PATCH",
    body: body === undefined ? "{}" : JSON.stringify(body),
  });
}

function del<T>(path: string): Promise<T> {
  return request<T>(path, { method: "DELETE" });
}

/* ---------------- Buyer ---------------- */

export const api = {
  me: () => request<Me>("/api/me"),

  catalog: () => request<Catalog>("/api/catalog"),

  product: (id: string) => request<Product>(`/api/product/${encodeURIComponent(id)}`),

  cart: () => request<Cart>("/api/cart"),
  // Корзина: позиция = «товар + фасовка». Добавлять можно пачкой — покупатель
  // набирает несколько фасовок одного товара за один заход.
  cartAdd: (lines: { product_id: string; variant_id?: string; qty: number }[]) =>
    post<Cart>("/api/cart/add", { items: lines }),
  cartSet: (product_id: string, qty: number, variant_id?: string) =>
    post<Cart>("/api/cart/set", { product_id, qty, variant_id }),
  cartRemove: (product_id: string, variant_id?: string) =>
    post<Cart>("/api/cart/remove", { product_id, variant_id }),

  checkout: (
    delivery: CheckoutDelivery,
    consent_contact: boolean,
    attempt_id: string,
  ) =>
    post<CheckoutResponse>("/api/orders/checkout", {
      delivery,
      consent_contact,
      attempt_id,
    }),

  myOrders: () =>
    request<{ orders: import("./types").OrderSummary[] }>("/api/orders/mine"),

  orderTimeline: (number: string) =>
    request<OrderTimeline>(`/api/orders/${encodeURIComponent(number)}/timeline`),

  // Buyer-readable delivery options. Not in the core buyer contract, so the
  // backend may not expose it; checkout degrades to "no picker" on any error.
  deliveryOptions: () =>
    request<import("./types").DeliveryOption[]>("/api/delivery-options"),

  // Подбор пунктов выдачи: сервер резолвит город и ходит в открытое API службы.
  deliveryPoints: (option_id: string, city: string) =>
    post<{ points: import("./types").DeliveryPoint[] }>("/api/delivery/points", {
      option_id,
      city,
    }),

  consentContact: (number: string, attempt_id: string) =>
    post<{ ok: true }>(
      `/api/orders/${encodeURIComponent(number)}/consent-contact`,
      { attempt_id },
    ),

  /* ---------------- Чат заказа (доступен обеим сторонам) ---------------- */

  orderMessages: (number: string) =>
    request<ChatMessagesResponse>(
      `/api/orders/${encodeURIComponent(number)}/messages`,
    ),
  orderSendMessage: (number: string, text: string) =>
    post<ChatMessage>(`/api/orders/${encodeURIComponent(number)}/messages`, {
      text,
    }),
  orderSendPhoto: (number: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<ChatMessage>(
      `/api/orders/${encodeURIComponent(number)}/messages/photo`,
      { method: "POST", body: form },
    );
  },

  /* ---------------- Owner ---------------- */

  // Фото шапки магазина: чтение — всем, замена — только владелице
  headerPhoto: () => request<{ url: string | null }>("/api/header-photo"),
  ownerSetHeaderPhoto: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ url: string | null }>("/api/owner/header-photo", {
      method: "POST",
      body: form,
    });
  },
  ownerResetHeaderPhoto: () =>
    del<{ url: string | null }>("/api/owner/header-photo"),

  ownerStats: (period?: StatsPeriod) =>
    request<OwnerStats>(
      `/api/owner/stats${period ? `?period=${encodeURIComponent(period)}` : ""}`,
    ),

  ownerOrders: (status?: OrderStatus, q?: string) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (q) params.set("q", q);
    const qs = params.toString();
    return request<OwnerOrdersResponse>(
      `/api/owner/orders${qs ? `?${qs}` : ""}`,
    );
  },

  ownerOrder: (number: string) =>
    request<OwnerOrderFull>(`/api/owner/orders/${encodeURIComponent(number)}`),

  ownerOrderStatus: (number: string, to_status: OrderStatus, note?: string) =>
    post<{ ok: true }>(`/api/owner/orders/${encodeURIComponent(number)}/status`, {
      to_status,
      note,
    }),

  ownerOrderTracking: (number: string, tracking: string) =>
    post<{ ok: true }>(`/api/owner/orders/${encodeURIComponent(number)}/tracking`, {
      tracking,
    }),

  ownerChecklist: (number: string, item_id: string, done: boolean) =>
    post<{ ok: true }>(
      `/api/owner/orders/${encodeURIComponent(number)}/checklist/${encodeURIComponent(item_id)}`,
      { done },
    ),

  // правка состава заказа: покупатель попросил добавить/убрать позиции
  ownerOrderAddItem: (
    number: string,
    payload: { product_id: string; variant_id?: string; qty: number },
  ) => post<OwnerOrderFull>(
    `/api/owner/orders/${encodeURIComponent(number)}/items`, payload,
  ),
  ownerOrderSetItemQty: (number: string, item_id: string, qty: number) =>
    patch<OwnerOrderFull>(
      `/api/owner/orders/${encodeURIComponent(number)}/items/${encodeURIComponent(item_id)}`,
      { qty },
    ),
  ownerOrderRemoveItem: (number: string, item_id: string) =>
    del<OwnerOrderFull>(
      `/api/owner/orders/${encodeURIComponent(number)}/items/${encodeURIComponent(item_id)}`,
    ),

  ownerManualOrder: (payload: {
    customer_name: string;
    customer_phone: string;
    platform: "other";
    source: "phone" | "other";
    items: { product_id: string; qty: number }[];
    delivery: Delivery;
  }) => post<{ order_number: string }>("/api/owner/orders/manual", payload),

  ownerProducts: () => request<OwnerProduct[]>("/api/owner/products"),
  // Остатки: строки для окна + готовый CSV (тот же, что уйдёт боту)
  ownerStock: () =>
    request<{ rows: StockRow[]; csv: string; filename: string }>("/api/owner/stock"),
  ownerStockSend: () =>
    post<{ ok: boolean; filename: string; to: string }>("/api/owner/stock/send", {}),  ownerProduct: (id: string) =>
    request<OwnerProduct>(`/api/owner/products/${encodeURIComponent(id)}`),

  // --- фасовки товара ---
  ownerAddVariant: (productId: string, payload: {
    label: string; price: string; stock: number | null;
  }) => post<{ id: string }>(
    `/api/owner/products/${encodeURIComponent(productId)}/variants`, payload,
  ),
  ownerPatchVariant: (id: string, payload: Partial<{
    label: string; price: string; stock: number | null;
  }>) => patch<{ ok: true }>(`/api/owner/variants/${encodeURIComponent(id)}`, payload),
  ownerDeleteVariant: (id: string) =>
    del<{ ok: true }>(`/api/owner/variants/${encodeURIComponent(id)}`),
  ownerVariantPhoto: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ id: string }>(
      `/api/owner/variants/${encodeURIComponent(id)}/media`,
      { method: "POST", body: form },
    );
  },

  ownerCreateProduct: (payload: {
    title: string;
    description: string;
    price: string;
    category_id: string;
    stock: number | null;
  }) => post<{ id: string }>("/api/owner/products", payload),

  ownerPatchProduct: (
    id: string,
    payload: Partial<{
      title: string;
      description: string;
      price: string;
      category_id: string;
      stock: number | null;
      is_active: boolean;
      position: number;
    }>,
  ) => patch<{ ok: true }>(`/api/owner/products/${encodeURIComponent(id)}`, payload),

  ownerHideProduct: (id: string) =>
    post<{ ok: true }>(`/api/owner/products/${encodeURIComponent(id)}/hide`, {}),
  ownerShowProduct: (id: string) =>
    post<{ ok: true }>(`/api/owner/products/${encodeURIComponent(id)}/show`, {}),
  ownerDeleteProduct: (id: string) =>
    del<{ ok: true }>(`/api/owner/products/${encodeURIComponent(id)}`),

  ownerUploadMedia: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    // Видео и фото уходят в мессенджер по-разному (Telegram send_video vs
    // send_photo, MAX /uploads?type=video vs image) — тип передаём явно.
    const kind = file.type.startsWith("video/") ? "video" : "photo";
    return request<{ media_id: string }>(
      `/api/owner/products/${encodeURIComponent(id)}/media?kind=${kind}`,
      { method: "POST", body: form },
    );
  },
  ownerDeleteMedia: (id: string) =>
    del<{ ok: true }>(`/api/owner/media/${encodeURIComponent(id)}`),

  ownerCategories: () => request<Category[]>("/api/owner/categories"),
  ownerCreateCategory: (payload: {
    name: string;
    parent_id: string | null;
    emoji: string;
  }) => post<{ id: string }>("/api/owner/categories", payload),
  ownerPatchCategory: (
    id: string,
    payload: Partial<{ name: string; emoji: string }>,
  ) => patch<{ ok: true }>(`/api/owner/categories/${encodeURIComponent(id)}`, payload),
  ownerDeleteCategory: (id: string) =>
    del<{ ok: true; deleted_products: number }>(
      `/api/owner/categories/${encodeURIComponent(id)}`,
    ),

  ownerPaymentDetails: () =>
    request<PaymentDetail[]>("/api/owner/payment-details"),
  ownerCreatePaymentDetail: (payload: { label: string; value: string }) =>
    post<{ id: string }>("/api/owner/payment-details", payload),
  ownerPatchPaymentDetail: (
    id: string,
    payload: Partial<{ label: string; value: string; is_active: boolean }>,
  ) =>
    patch<{ ok: true }>(
      `/api/owner/payment-details/${encodeURIComponent(id)}`,
      payload,
    ),
  ownerDeletePaymentDetail: (id: string) =>
    del<{ ok: true }>(`/api/owner/payment-details/${encodeURIComponent(id)}`),

  /** Владелица шлёт актуальные реквизиты как сообщение чата. */
  ownerSendPaymentDetails: (number: string) =>
    post<ChatMessage>(
      `/api/owner/orders/${encodeURIComponent(number)}/payment-details`,
      {},
    ),

  /* ---------------- Промо (SPEC §6.6) ---------------- */

  ownerPromoList: () => request<{ promo: PromoMessage[] }>("/api/owner/promo"),
  ownerPromoCreate: (payload: {
    text: string;
    code?: string;
    is_active?: boolean;
    cover_media_id?: string | null;
    targets?: PromoTarget[];
  }) => post<PromoMessage>("/api/owner/promo", payload),
  ownerPromoPatch: (
    id: string,
    payload: Partial<{
      text: string;
      code: string;
      is_active: boolean;
      cover_media_id: string | null;
    }>,
  ) => patch<PromoMessage>(`/api/owner/promo/${encodeURIComponent(id)}`, payload),
  ownerPromoDelete: (id: string) =>
    del<{ ok: true }>(`/api/owner/promo/${encodeURIComponent(id)}`),
  ownerPromoSetTargets: (id: string, targets: PromoTarget[]) =>
    request<PromoMessage>(`/api/owner/promo/${encodeURIComponent(id)}/targets`, {
      method: "PUT",
      body: JSON.stringify({ targets }),
    }),
  /** «Отправить мне»: бот пришлёт готовое сообщение владелице, она перешлёт сама. */
  ownerPromoSendMe: (id: string) =>
    post<{ ok: true; delivered: boolean }>(
      `/api/owner/promo/${encodeURIComponent(id)}/send-me`, {},
    ),
  /** Опубликовать в целевые MAX-чаты (бот постит и крепит). Сводка в ответе. */
  ownerPromoPublish: (id: string) =>
    post<{ ok: true; sent: number; pinned: number; errors: string[] }>(
      `/api/owner/promo/${encodeURIComponent(id)}/publish`, {},
    ),
  /** Загрузить/заменить обложку промо (multipart). */
  ownerPromoUploadCover: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<PromoMessage>(
      `/api/owner/promo/${encodeURIComponent(id)}/cover`,
      { method: "POST", body: form },
    );
  },

  ownerSettings: () => request<OwnerSettings>("/api/owner/settings"),  ownerPatchSettings: (
    payload: Partial<{
      reminder_value: number;
      reminder_unit: OwnerSettings["reminder_unit"];
      n_days_reminder: number;
      retention_days: number;
      delivery_options: OwnerSettings["delivery_options"];
    }>,
  ) => patch<{ ok: true }>("/api/owner/settings", payload),

  // --- вход из обычного браузера (Telegram Login Widget) ---
  webConfig: () =>
    request<{ bot_username: string; ready: boolean }>("/api/web/config"),
  webAuth: (payload: Record<string, unknown>) =>
    post<{ ok: true; role: "owner" | "buyer" }>("/api/web/auth", { payload }),
  webAuthCode: (code: string) =>
    post<{ ok: true; role: "owner" | "buyer" }>("/api/web/auth/code", { code }),
  webLogout: () => post<{ ok: true }>("/api/web/logout"),
};
