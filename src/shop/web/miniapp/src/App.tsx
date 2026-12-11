import { useEffect, useRef, type ReactNode } from "react";
import { RouterProvider, useRouter, matchRoute } from "./router";
import { SessionProvider, useSession } from "./state/session";
import { CartProvider } from "./state/cart";
import { HeaderPhotoProvider } from "./state/header";
import { detectHost } from "./lib/host";
import { api } from "./lib/api";
import { Toaster } from "./components/Toaster";
import { ChatScreen } from "./screens/ChatScreen";
import { LoginScreen } from "./screens/LoginScreen";

import { CatalogScreen } from "./screens/buyer/CatalogScreen";
import { ProductScreen } from "./screens/buyer/ProductScreen";
import { CartScreen } from "./screens/buyer/CartScreen";
import { CheckoutScreen } from "./screens/buyer/CheckoutScreen";
import { OrdersScreen } from "./screens/buyer/OrdersScreen";
import { OrderDetailScreen } from "./screens/buyer/OrderDetailScreen";
import { ProfileScreen } from "./screens/buyer/ProfileScreen";

import { OwnerGate } from "./screens/owner/AdminShell";
import { AdminDashboardScreen } from "./screens/owner/AdminDashboardScreen";
import { AdminOrdersScreen } from "./screens/owner/AdminOrdersScreen";
import { AdminOrderDetailScreen } from "./screens/owner/AdminOrderDetailScreen";
import { AdminNewOrderScreen } from "./screens/owner/AdminNewOrderScreen";
import { AdminProductsScreen } from "./screens/owner/AdminProductsScreen";
import { AdminProductEditScreen } from "./screens/owner/AdminProductEditScreen";
import { AdminCategoriesScreen } from "./screens/owner/AdminCategoriesScreen";
import { AdminPaymentDetailsScreen } from "./screens/owner/AdminPaymentDetailsScreen";
import { AdminSettingsScreen } from "./screens/owner/AdminSettingsScreen";
import { AdminPromoScreen } from "./screens/owner/AdminPromoScreen";

function Routes() {
  const { path, navigate } = useRouter();
  const { me } = useSession();
  const redirected = useRef(false);

  // Прогреваем самые частые экраны сразу после входа: каталог и (для владелицы)
  // заказы. Тогда первое открытие вкладки не ждёт сеть.
  useEffect(() => {
    if (!me) return;
    void api.catalog({ limit: 12 }).catch(() => undefined);
    if (me.role === "owner") void api.ownerOrders().catch(() => undefined);
  }, [me]);

  // Deep-link из кнопки бота «💬 Открыть чат»: start_param = "chat-<номер>"
  // открывает СРАЗУ чат заказа (а не карточку) — кнопка обещает чат, и человек
  // не должен искать в нём ещё одну кнопку.
  useEffect(() => {
    if (redirected.current || !me) return;
    redirected.current = true;
    const sp = detectHost().startParam;
    if (sp && sp.startsWith("chat-")) {
      const number = sp.slice("chat-".length).trim();
      if (number) {
        navigate(
          me.role === "owner"
            ? `/admin/order/${encodeURIComponent(number)}/chat`
            : `/order/${encodeURIComponent(number)}/chat`,
          { replace: true },
        );
      }
    }
  }, [me, navigate]);

  let m: Record<string, string> | null;

  // Owner routes first.
  if (path === "/admin") return <OwnerGate><AdminDashboardScreen /></OwnerGate>;
  if (path === "/admin/orders") return <OwnerGate><AdminOrdersScreen /></OwnerGate>;
  if (path === "/admin/orders/new") return <OwnerGate><AdminNewOrderScreen /></OwnerGate>;
  // Чат заказа — отдельным экраном (раньше жил блоком в карточке и мешал листать).
  if ((m = matchRoute("/admin/order/:number/chat", path))) return <OwnerGate><ChatScreen number={m.number} me="owner" /></OwnerGate>;
  if ((m = matchRoute("/admin/order/:number", path))) return <OwnerGate><AdminOrderDetailScreen number={m.number} /></OwnerGate>;
  if (path === "/admin/products") return <OwnerGate><AdminProductsScreen /></OwnerGate>;
  if ((m = matchRoute("/admin/product/:id", path))) return <OwnerGate><AdminProductEditScreen id={m.id} /></OwnerGate>;
  if (path === "/admin/categories") return <OwnerGate><AdminCategoriesScreen /></OwnerGate>;
  if (path === "/admin/promo") return <OwnerGate><AdminPromoScreen /></OwnerGate>;
  if (path === "/admin/payment-details") return <OwnerGate><AdminPaymentDetailsScreen /></OwnerGate>;
  if (path === "/admin/settings") return <OwnerGate><AdminSettingsScreen /></OwnerGate>;

  // Buyer routes.
  if ((m = matchRoute("/product/:id", path))) return <ProductScreen id={m.id} />;
  if ((m = matchRoute("/order/:number/chat", path))) return <ChatScreen number={m.number} me="buyer" />;
  if ((m = matchRoute("/order/:number", path))) return <OrderDetailScreen number={m.number} />;
  if (path === "/cart") return <CartScreen />;
  if (path === "/checkout") return <CheckoutScreen />;
  if (path === "/orders") return <OrdersScreen />;
  if (path === "/profile") return <ProfileScreen />;
  if (path === "/catalog") return <CatalogScreen />;

  // Default.
  return <CatalogScreen />;
}

/** Браузерный вход: вне мессенджеров данные запуска взять неоткуда, поэтому
    показываем экран входа через Telegram Login Widget. Внутри Telegram/MAX
    (или при живом cookie-сеансе) — сразу приложение. */
function WebGate({ children }: { children: ReactNode }) {
  const { me, loading, reload } = useSession();
  const host = detectHost();
  if (host.kind !== "web") return <>{children}</>;
  if (loading) {
    return (
      <div
        style={{
          minHeight: "100dvh", display: "flex", alignItems: "center",
          justifyContent: "center", background: "var(--bg)", color: "var(--text)",
        }}
      >
        <div className="muted">Загружаем магазин…</div>
      </div>
    );
  }
  if (!me) return <LoginScreen onLogged={reload} />;
  return <>{children}</>;
}

export default function App() {
  return (
    <RouterProvider initialPath="/catalog">
      <SessionProvider>
        <HeaderPhotoProvider>
          <CartProvider>
            <WebGate>
              <Routes />
            </WebGate>
            <Toaster />
          </CartProvider>
        </HeaderPhotoProvider>
      </SessionProvider>
    </RouterProvider>
  );
}
