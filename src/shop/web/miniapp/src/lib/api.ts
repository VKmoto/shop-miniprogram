/* Typed REST client. Every call attaches the raw initData as X-Init-Data.
   On non-2xx we parse {error:{code,message}} and throw an ApiRequestError carrying
   the HTTP status (so callers can distinguish 401 "open from messenger" from a
   transient network blip). */

import { getInitData } from "./host";
import { t } from "./i18n";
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
  AgentCreated,
  AgentSettings,
  AgentsResponse,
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
    const status = response.status;    // Понятные причины вместо «Не получилось»: сервер не всегда отвечает JSON
    // (например, 413 от aiohttp приходит простым текстом).
    const byStatus: Record<number, string> = {
      401: t("app.api.45"),
      403: t("app.api.46"),
      413: t("app.api.47"),
      503: t("app.api.48"),
      504: t("app.api.49"),
    };
    const message =
      errObj?.message ??
      byStatus[status] ??
      t("app.api.50");
    throw new ApiRequestError(message, errObj?.code ?? "error", status);
  }

  // Любая запись (POST/PATCH/DELETE) могла изменить списки — сбрасываем кэш,
  // чтобы следующий экран показал свежие данные, а не старые из кэша.
  if ((options.method ?? "GET").toUpperCase() !== "GET") clearApiCache();
  return data as T;
}

export const SINGLE_UPLOAD_LIMIT = 8 * 1024 * 1024;   // проходи�� прокси без 413
export const MEDIA_LIMITS_MB = { photo: 10, video: 50 } as const;

/** Загрузить фото/видео товара: мелкое — одним запросом, крупное — частями.
    onProgress получает проценты (0–100), чтобы плитка показывала прогресс. */
export async function uploadProductMedia(
  productId: string,
  file: File,
  onProgress?: (percent: number) => void,
): Promise<{ media_id: string }> {
  const kind = file.type.startsWith("video/") || /\.(mp4|mov|webm|mkv)$/i.test(file.name)
    ? "video"
    : "photo";
  const limitMb = MEDIA_LIMITS_MB[kind];
  if (file.size > limitMb * 1024 * 1024) {
    throw new ApiRequestError(
      t("app.api.51", { "0": kind === "video" ? t("app.api.52") : t("app.chat_thread.19"), "1": (file.size / 1024 / 1024).toFixed(1) }) +
      t("app.api.53", { "0": limitMb }),
      "media_too_big",
      413,
    );
  }

  // Прямую отправку в MAX из браузера пробовать бессмысленно: CDN MAX
  // отвечает 400 на браузерный User-Agent (проверено), поэтому и загрузка,
  // и воспроизведение идут через наш сервер.
  if (file.size <= SINGLE_UPLOAD_LIMIT) {
    onProgress?.(15);
    const res = await api.ownerUploadMedia(productId, file);
    onProgress?.(100);
    return res;
  }

  const started = await api.ownerUploadStart();
  const chunkSize = Math.max(512 * 1024, started.chunk_bytes || 2 * 1024 * 1024);
  let offset = 0;
  try {
    while (offset < file.size) {
      const chunk = file.slice(offset, Math.min(offset + chunkSize, file.size));
      const res = await api.ownerUploadChunk(started.upload_id, chunk, offset);
      offset = res.received;
      onProgress?.(Math.min(95, Math.round((offset / file.size) * 90) + 5));
    }
    const done = await api.ownerUploadFinish(started.upload_id, {
      product_id: productId,
      filename: file.name || "video.mp4",
    });
    onProgress?.(100);
    return done;
  } catch (err) {
    // Не оставляем мусор на сервере
    try {
      await api.ownerUploadCancel(started.upload_id);
    } catch {
      /* уже собрано или удалено */
    }
    throw err;
  }
}

/** Прямая отправка файла в MAX по одноразовой ссылке от сервера.

    Браузер шлёт multipart с полем `data` на адрес MAX. Ответ читать не нужно
    (и нельзя: у CDN нет CORS-заголовков), поэтому отправляем в режиме no-cors,
    а факт приёма проверяет сервер: он запрашивает ссылку на видео/сообщение.
*/
async function uploadDirect(
  productId: string,
  file: File,
  kind: "photo" | "video",
  onProgress?: (percent: number) => void,
): Promise<{ media_id: string }> {
  const ticket = await api.ownerUploadTicket(kind);
  onProgress?.(10);
  const form = new FormData();
  form.append("data", file, file.name || (kind === "video" ? "video.mp4" : "photo.jpg"));
  await fetch(ticket.url, { method: "POST", body: form, mode: "no-cors" });
  onProgress?.(70);
  const saved = await api.ownerUploadDirect({
    product_id: productId,
    token: ticket.token,
    kind,
    filename: file.name || (kind === "video" ? "video.mp4" : "photo.jpg"),
  });
  onProgress?.(100);
  return saved;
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

// ---- Лёгкий кэш для «горячих» списков -------------------------------------
// Экран при повторном открытии рисуется мгновенно из кэша, а свежие данные
// подтягиваются фоном. TTL небольшой: данные не успевают устареть заметно.
const _cache = new Map<string, { at: number; data: unknown }>();

function cached<T>(key: string, ttlMs: number, fn: () => Promise<T>): Promise<T> {
  const hit = _cache.get(key);
  const now = Date.now();
  if (hit && now - hit.at < ttlMs) {
    void fn()
      .then((fresh) => _cache.set(key, { at: Date.now(), data: fresh }))
      .catch(() => undefined);
    return Promise.resolve(hit.data as T);
  }
  return fn().then((fresh) => {
    _cache.set(key, { at: Date.now(), data: fresh });
    return fresh;
  });
}

/** Сбросить кэш списков (после изменений: добавили товар/заказ и т.п.). */
export function clearApiCache(): void {
  _cache.clear();
}

export const api = {
  me: () => request<Me>("/api/me"),

  // Каталог порциями: первый экран быстро, дальше — по прокрутке.
  // Клиентский замер (тап → экран). Сервер только пишет в лог.
  perf: (event: string, ms: number, extra: Record<string, unknown> = {}) =>
    post<{ ok: boolean }>("/api/perf", { event, ms, ...extra }),

  catalog: (params: {
    limit?: number; offset?: number; q?: string; category_id?: string;
  } = {}) => {
    const sp = new URLSearchParams();
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    if (params.q) sp.set("q", params.q);
    if (params.category_id) sp.set("category_id", params.category_id);
    const qs = sp.toString();
    return cached(`catalog:${qs}`, 15_000, () =>
      request<Catalog>(`/api/catalog${qs ? `?${qs}` : ""}`),
    );
  },

  product: (id: string) =>
    cached(`product:${id}`, 20_000, () => request<Product>(`/api/product/${encodeURIComponent(id)}`)),

  /** Начать загрузку карточки заранее (по тапу на карточку каталога). */
  prefetchProduct: (id: string) => {
    void cached(`product:${id}`, 20_000, () =>
      request<Product>(`/api/product/${encodeURIComponent(id)}`),
    ).catch(() => undefined);
  },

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
  orderDeleteMessage: (number: string, messageId: string) =>
    del<{ ok: boolean }>(
      `/api/orders/${encodeURIComponent(number)}/messages/${encodeURIComponent(messageId)}`,
    ),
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

  ownerOrders: (
    status?: OrderStatus, q?: string, limit = 50, offset = 0,
  ) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (q) params.set("q", q);
    if (limit) params.set("limit", String(limit));
    if (offset) params.set("offset", String(offset));
    const qs = params.toString();
    return cached(`ownerOrders:${qs}`, 5_000, () =>
      request<OwnerOrdersResponse>(`/api/owner/orders${qs ? `?${qs}` : ""}`),
    );
  },

  ownerOrderDelete: (number: string) =>
    del<{ ok: boolean }>(`/api/owner/orders/${encodeURIComponent(number)}`),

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
  ownerOrderPaid: (number: string, paid: boolean) =>
    patch<{ ok: boolean; paid: boolean }>(
      `/api/owner/orders/${encodeURIComponent(number)}/paid`, { paid },
    ),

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

  ownerProducts: () => cached("ownerProducts", 10_000, () => request<OwnerProduct[]>("/api/owner/products")),
  // Остатки: строки для окна + готовый CSV (тот же, что уйдёт боту)
  ownerStock: () =>
    request<{ rows: StockRow[]; csv: string; filename: string }>("/api/owner/stock"),
  ownerStockSend: () =>
    post<{ ok: boolean; filename: string; to: string }>("/api/owner/stock/send", {}),  ownerProduct: (id: string) =>
    request<OwnerProduct>(`/api/owner/products/${encodeURIComponent(id)}`),

  ownerReorderMedia: (productId: string, ids: string[]) =>
    post<{ ok: boolean; count: number }>(
      `/api/owner/products/${encodeURIComponent(productId)}/media/reorder`,
      { ids },
    ),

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

  ownerReorderProducts: (ids: string[]) =>
    post<{ ok: boolean; count: number }>("/api/owner/products/reorder", { ids }),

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

  // Загрузка частями: входной прокси Amvera не пропускает тело больше ~10 МБ,
  // поэтому крупные файлы идут кусками по 2 МБ.
  ownerUploadStart: () =>
    request<{ upload_id: string; chunk_bytes: number }>("/api/owner/uploads", {
      method: "POST",
      body: "{}",
    }),
  ownerUploadChunk: (uploadId: string, chunk: Blob, offset: number) =>
    request<{ received: number }>(
      `/api/owner/uploads/${encodeURIComponent(uploadId)}?offset=${offset}`,
      { method: "PUT", body: chunk, headers: { "Content-Type": "application/octet-stream" } },
    ),
  ownerUploadFinish: (
    uploadId: string,
    payload: { product_id: string; filename: string; variant_id?: string },
  ) =>
    request<{ media_id: string }>(
      `/api/owner/uploads/${encodeURIComponent(uploadId)}/finish`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  ownerUploadCancel: (uploadId: string) =>
    del<{ ok: true }>(`/api/owner/uploads/${encodeURIComponent(uploadId)}`),

  // Прямая загрузка в MAX: сервер выдаёт одноразовый адрес приёмника, файл
  // уходит с телефона сразу в MAX (Amvera его не видит и не режет по 10 МБ).
  ownerUploadTicket: (kind: "photo" | "video") =>
    post<{ url: string; token: string; kind: string }>(
      "/api/owner/uploads/ticket", { kind },
    ),
  ownerUploadDirect: (payload: {
    product_id: string; token: string; kind: string; filename: string; variant_id?: string;
  }) => post<{ media_id: string }>("/api/owner/uploads/direct", payload),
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
    // товарное промо
    product_id?: string | null;
    sections?: string[];
    excluded_media_ids?: string[];
    description_override?: string;
  }) => post<PromoMessage>("/api/owner/promo", payload),
  ownerPromoPatch: (
    id: string,
    payload: Partial<{
      text: string;
      code: string;
      is_active: boolean;
      cover_media_id: string | null;
      product_id: string | null;
      sections: string[];
      excluded_media_ids: string[];
      description_override: string;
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

  // --- агенты (ветка feature/agent-api) ---
  ownerAgents: () => request<AgentsResponse>("/api/owner/agents"),
  ownerPatchAgentSettings: (payload: Partial<AgentSettings>) =>
    patch<AgentSettings>("/api/owner/agents/settings", payload),
  ownerCreateAgent: (payload: { name: string; kind: "buyer" | "owner" }) =>
    post<AgentCreated>("/api/owner/agents", payload),
  ownerDeleteAgent: (id: string) =>
    del<{ ok: boolean }>(`/api/owner/agents/${encodeURIComponent(id)}`),

  ownerSettings: () => request<OwnerSettings>("/api/owner/settings"),  ownerPatchSettings: (
    payload: Partial<{
      reminder_value: number;
      reminder_unit: OwnerSettings["reminder_unit"];
      n_days_reminder: number;
      retention_days: number;
      delivery_options: OwnerSettings["delivery_options"];
      palette: OwnerSettings["palette"];
      greeting_text: OwnerSettings["greeting_text"];
      contact_phone: OwnerSettings["contact_phone"];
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
