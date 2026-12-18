/* Types mirror the REST contract verbatim. Money is ALWAYS a decimal string like
   "450.00" (backend Numeric(12,2)) — never parsed to float for arithmetic.
   The frontend only renders these strings; totals come from the backend. */

export type Role = "owner" | "buyer";

export interface Me {
  role: Role;
  display_name: string;
  contact_shared: boolean;
  /** Телефон из последнего заказа (для подстановки в оформление). */
  last_phone?: string;
}

export interface MediaRef {
  id: string;
  kind: "photo" | "video";
  thumbnail_url: string;
  /** Первый кадр видео (мессенджер делает его сам) */
  poster_url?: string;
}

export interface MediaFull {
  id: string;
  kind: "photo" | "video";
  url: string;
  poster_url?: string;
}

export interface Category {
  id: string;
  name: string;
  emoji: string;
  parent_id: string | null;
  /** Товаров, висящих непосредственно на этом разделе (для админки). */
  product_count?: number;
  children: Category[];
}

export interface CatalogProduct {
  id: string;
  title: string;
  price: string;
  /** true — у товара есть фасовки, price = минимальная («от …») */
  has_variants?: boolean;
  /** id самой дешёвой активной фасовки — её добавляет быстрая кнопка «+». */
  default_variant_id?: string;
  category_id: string;
  media: MediaRef[];
}

export interface Catalog {
  categories: Category[];
  products: CatalogProduct[];
  /** Всего товаров по текущему фильтру (для порционной подгрузки) */
  total?: number;
  has_more?: boolean;
  offset?: number;
  limit?: number;
}

/** Фасовка товара: «100 г», «1 кг», «250 мл» — своя цена и остаток. */
export interface ProductVariant {
  id: string;
  label: string;
  price: string;
  stock: number | null;
  is_active?: boolean;
  media: MediaRef[] | MediaFull[];
}

export interface Product {
  id: string;
  title: string;
  description: string;
  price: string;
  stock: number | null;
  has_variants?: boolean;
  variants?: ProductVariant[];
  category_id: string;
  media: MediaFull[];
}

export interface CartItem {
  product_id: string;
  title: string;
  price: string;
  qty: number;
  /** фасовка: у одного товара в корзине может быть несколько строк */
  variant_id?: string;
  variant_label?: string;
}

export interface Cart {
  items: CartItem[];
  items_count: number;
  total: string;
}

export type OrderStatus =
  | "new"
  | "approved"
  | "assembling"
  | "shipped"
  | "completed"
  | "cancelled";

export interface OrderLine {
  title: string;
  qty: number;
  price: string;
}

export interface OrderSummary {
  number: string;
  status: OrderStatus;
  status_label: string;
  total: string;
  created_at: string;
  items: OrderLine[];
  tracking?: string;
  last_activity_at: string;
}

export interface MineOrdersResponse {
  orders: OrderSummary[];
}

export interface TimelineEvent {
  status: OrderStatus;
  status_label: string;
  at: string;
}

export interface OrderContact {
  seller_link?: string;
  seller_phone?: string;
}

export interface OrderTimeline {
  number: string;
  status: OrderStatus;
  status_label: string;
  timeline: TimelineEvent[];
  tracking?: string;
  contact: OrderContact | null;
}

/** Сообщение чата заказа. author="buyer"|"owner"; is_system — карточка заказа и
 *  служебные реплики (не в bubble). created_at — ISO. */
export interface ChatMessage {
  id: string;
  author: "buyer" | "owner" | "system";
  text: string;
  is_system: boolean;
  created_at: string;
  /** Подписанный URL фото (<img src>); отсутствует у текстовых сообщений. */
  photo_url?: string;
}

export interface ChatMessagesResponse {
  messages: ChatMessage[];
}

export interface CheckoutDelivery {
  name: string;
  phone: string;
  address: string;
  comment: string;
  option_id?: string;
  tracking?: string;
  /** Отдельный телефон для доставки (например, привязанный к Озон). */
  delivery_phone?: string;
  delivery_phone_label?: string;
  /** Выбранный ПВЗ (для служб с выбором точками); address тогда = адрес точки. */
  point?: DeliveryPoint;
}

export interface CheckoutResponse {
  order_number: string;
  total: string;
  total_items: number;
}

/* ---------------- Owner ---------------- */

/** Период выручки на «Обзоре»: день / неделя / месяц / год. */
export type StatsPeriod = "day" | "week" | "month" | "year";

export interface OwnerStats {
  orders_by_status: Partial<Record<OrderStatus, number>> & Record<string, number>;
  revenue_total: string;
  revenue_period: string;
  /** Суммы по всем периодам сразу — чтобы свайп карточки был мгновенным. */
  revenue_by_period?: Partial<Record<StatsPeriod, string>>;
  period?: StatsPeriod;
  period_days?: number;
  top_products: { title: string; qty: number; unit: string }[];
  repeat_customers: number;
  total_customers: number;
  by_source: {
    miniapp_telegram: number;
    miniapp_max: number;
    phone: number;
    other: number;
  };
}

export interface OwnerOrderSummary extends OrderSummary {
  customer_name: string;
  customer_phone: string;
  platform: string;
  source: string;
  delivery: Delivery;
  checklist_done: number;
  checklist_total: number;
}

export interface OwnerOrdersResponse {
  orders: OwnerOrderSummary[];
  /** Всего заказов по фильтру (для страниц) */
  total?: number;
  has_more?: boolean;
  offset?: number;
  limit?: number;
}

export interface Delivery {
  name: string;
  phone: string;
  address: string;
  comment: string;
  option_id?: string;
  tracking?: string;
  /** Отдельный телефон для доставки (если спрашивался у покупателя). */
  delivery_phone?: string;
  delivery_phone_label?: string;
  /** Выбранный ПВЗ (для служб с выбором точками). */
  point?: DeliveryPoint;
}

export interface OrderItem {
  id: string;
  title_snap: string;
  price_snap: string;
  qty: number;
  checklist: { done: boolean };
}

export interface OrderHistoryEntry {
  from_status: OrderStatus | null;
  to_status: OrderStatus;
  actor: string;
  note: string;
  created_at: string;
}

export interface OwnerOrderFull {
  number: string;
  status: OrderStatus;
  status_label: string;
  total: string;
  created_at: string;
  last_activity_at: string;
  items: OrderItem[];
  history: OrderHistoryEntry[];
  delivery: Delivery;
  customer_phone: string;
  customer_name: string;
  tracking: string | null;
  /** Отметка владелицы «Оплачено» (покупателю не показывается). */
  paid: boolean;
}

export interface OwnerProduct {
  id: string;
  title: string;
  description: string;
  price: string;
  stock: number | null;
  has_variants?: boolean;
  variants?: ProductVariant[];
  category_id: string;
  is_active: boolean;
  position: number;
  media: MediaFull[];
}

/** Строка выгрузки остатков: товар + фасовка (или сам товар). */
export interface StockRow {
  product_id: string;
  title: string;
  variant: string;
  price: string;
  stock: number | null;
  is_active: boolean;
}

export interface PaymentDetail {
  id: string;
  label: string;
  value: string;
  is_active: boolean;
}

export type DeliveryKind = "text" | "pickup" | "pochta" | "cdek" | "fivepost";

export interface DeliveryOption {
  id: string;
  label: string;
  approx_price: string;
  note?: string;
  /** text — адрес словами; служебные — мини-апп показывает выбор ПВЗ кнопками. */
  kind?: DeliveryKind;
  /** Подпись поля адреса для текстовых вариантов (правит владелица). */
  address_label?: string;
  /** Подпись поля телефона для текстовых вариантов (правит владелица). */
  phone_label?: string;
}

/** Карточка пункта выдачи от службы доставки (единый вид всех трёх служб). */
export interface DeliveryPoint {
  provider: string;
  id: string;
  title: string;
  address: string;
  lat: number;
  lon: number;
  work_time?: string;
  kind_label?: string;
}

export type ReminderUnit = "hours" | "days";

/** Палитра магазина (docs/FEATURES_BACKLOG.md §2). */
export type PaletteId = "warm" | "lavender" | "rose" | "silver" | "mint";

export interface OwnerSettings {
  n_days_reminder: number;
  /** Интервал напоминания: число + единица (владелица выбирает часы или дни). */
  reminder_value: number;
  reminder_unit: ReminderUnit;
  retention_days: number;
  delivery_options: DeliveryOption[];
  /** Палитра магазина: «тёплая натуральная» по умолчанию. */
  palette: PaletteId;
  /** Текст приветствия бота (настраивается владелицей; пусто → перевод из ru.json). */
  greeting_text: string;
  /** Телефон для связи владелицы (подставляется в товарные промо; пусто → блок пропускается). */
  contact_phone: string;
}

export interface ApiError {
  error: {
    code: string;
    message: string;
  };
}

/* ---------------- Промо (SPEC §6.6) ---------------- */

/** Целевой MAX-чат, куда бот сам постит и крепит промо. */
export interface PromoTarget {
  platform: string;       // «max»
  chat_id: string;
  message_id?: string | null;
  pinned?: boolean;
  title?: string;         // необязательная подсказка для владелицы
}

export interface PromoMessage {
  id: string;
  code: string;                 // код атрибуции promo_<код> (идёт в Order.source)
  text: string;
  cover_media_id: string | null;
  targets: PromoTarget[];
  is_active: boolean;
  created_at: string;
  // ---- товарное промо ----
  /** Товар, к которому привязано промо (null → классическое промо с текстом). */
  product_id: string | null;
  /** Включённые блоки: media | description | phone | link. */
  sections: string[];
  /** Медиа товара, исключённые из этого промо (товар не трогаем). */
  excluded_media_ids: string[];
  /** Описание, поправленное владелицей для этого промо (пусто → описание товара). */
  description_override: string;
}

export interface AgentSettings {
  enabled: boolean;
  buyer_enabled: boolean;
  owner_enabled: boolean;
  require_confirmation: boolean;
  max_orders_per_hour: number;
  max_messages_per_minute: number;
  sandbox: boolean;
}

export interface AgentEntry {
  id: string;
  name: string;
  kind: "buyer" | "owner";
  hint: string;
  is_active: boolean;
}

export interface AgentsResponse {
  settings: AgentSettings;
  agents: AgentEntry[];
}

export interface AgentCreated {
  id: string;
  name: string;
  kind: "buyer" | "owner";
  token: string;
  scopes: string[];
}
