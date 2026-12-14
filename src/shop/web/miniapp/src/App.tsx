import { Component, Suspense, lazy, useEffect, useRef, type ReactNode } from "react";
import { RouterProvider, useRouter, matchRoute } from "./router";
import { SessionProvider, useSession } from "./state/session";
import { CartProvider } from "./state/cart";
import { HeaderPhotoProvider } from "./state/header";
import { detectHost } from "./lib/host";
import { api } from "./lib/api";
import { releaseAllVideos } from "./lib/videoManager";
import { Toaster } from "./components/Toaster";
import { SkeletonList } from "./components/Skeleton";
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
import { t } from "./lib/i18n";

// Админские экраны грузим отдельными кусками: покупателю они не нужны вовсе,
// а владельцу — только когда откроет. Это заметно уменьшает первый бандл.
// ВАЖНО: чанки должны попадать в образ Amvera (dist/assets/*.js) — иначе
// админка падает с 404 (проверяется tests/test_frontend_quality.py).
const AdminDashboardScreen = lazy(() => import("./screens/owner/AdminDashboardScreen").then((m) => ({ default: m.AdminDashboardScreen })));
const AdminOrdersScreen = lazy(() => import("./screens/owner/AdminOrdersScreen").then((m) => ({ default: m.AdminOrdersScreen })));
const AdminOrderDetailScreen = lazy(() => import("./screens/owner/AdminOrderDetailScreen").then((m) => ({ default: m.AdminOrderDetailScreen })));
const AdminNewOrderScreen = lazy(() => import("./screens/owner/AdminNewOrderScreen").then((m) => ({ default: m.AdminNewOrderScreen })));
const AdminProductsScreen = lazy(() => import("./screens/owner/AdminProductsScreen").then((m) => ({ default: m.AdminProductsScreen })));
const AdminProductEditScreen = lazy(() => import("./screens/owner/AdminProductEditScreen").then((m) => ({ default: m.AdminProductEditScreen })));
const AdminProductCreateScreen = lazy(() => import("./screens/owner/AdminProductCreateScreen").then((m) => ({ default: m.AdminProductCreateScreen })));
const AdminCategoriesScreen = lazy(() => import("./screens/owner/AdminCategoriesScreen").then((m) => ({ default: m.AdminCategoriesScreen })));
const AdminPaymentDetailsScreen = lazy(() => import("./screens/owner/AdminPaymentDetailsScreen").then((m) => ({ default: m.AdminPaymentDetailsScreen })));
const AdminSettingsScreen = lazy(() => import("./screens/owner/AdminSettingsScreen").then((m) => ({ default: m.AdminSettingsScreen })));
const AdminPromoScreen = lazy(() => import("./screens/owner/AdminPromoScreen").then((m) => ({ default: m.AdminPromoScreen })));
const AdminAgentsScreen = lazy(() => import("./screens/owner/AdminAgentsScreen").then((m) => ({ default: m.AdminAgentsScreen })));

/** Подгрузка вырезанного экрана: короткий скелетон вместо пустого места. */
function ScreenFallback() {
  return (
    <div className="screen">
      <div className="screen__inner" style={{ paddingTop: 16 }}>
        <SkeletonList count={4} />
      </div>
    </div>
  );
}

/**
 * Страховка от «протухших» чанков: после деплоя браузер может помнить старый
 * лениво загруженный файл, которого на сервере уже нет. Раньше это давало
 * пустой экран (админка «не включалась»). Теперь — одна автоперезагрузка
 * с обходом кэша; если не помогло, показываем понятную ошибку.
 */
class ChunkGuard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidCatch(error: Error): void {
    const chunkProblem = /dynamically imported module|Importing a module script failed|Failed to fetch|Loading chunk/i
      .test(String(error?.message ?? error));
    const key = "miniapp:reloaded-for-chunk";
    if (chunkProblem && !sessionStorage.getItem(key)) {
      sessionStorage.setItem(key, "1");
      const url = new URL(window.location.href);
      url.searchParams.set("v", String(Date.now()));
      window.location.replace(url.toString());
    }
  }

  render(): ReactNode {
    if (this.state.failed) {
      return (
        <div className="screen">
          <div className="screen__inner" style={{ paddingTop: 40, textAlign: "center" }}>
            <div className="muted" style={{ marginBottom: 12 }}>{t("app.app.load_error")}</div>
            <button
              type="button"
              className="pressable"
              onClick={() => window.location.reload()}
              style={{
                padding: "12px 20px", borderRadius: "var(--radius)", border: 0,
                background: "var(--primary)", color: "var(--primary-contrast)",
                fontSize: 15, fontWeight: 700, cursor: "pointer",
              }}
            >
              {t("app.app.reload")}
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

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
  if (path === "/admin/products/new") return <OwnerGate><AdminProductCreateScreen /></OwnerGate>;
  if ((m = matchRoute("/admin/product/:id", path))) return <OwnerGate><AdminProductEditScreen id={m.id} /></OwnerGate>;
  if (path === "/admin/categories") return <OwnerGate><AdminCategoriesScreen /></OwnerGate>;
  if (path === "/admin/promo") return <OwnerGate><AdminPromoScreen /></OwnerGate>;
  if (path === "/admin/payment-details") return <OwnerGate><AdminPaymentDetailsScreen /></OwnerGate>;
  if (path === "/admin/agents") return <OwnerGate><AdminAgentsScreen /></OwnerGate>;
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
        <div className="muted">{t("app.app.4")}</div>
      </div>
    );
  }
  if (!me) return <LoginScreen onLogged={reload} />;
  return <>{children}</>;
}

export default function App() {
  // Ушли в фон (свернули мессенджер/переключили вкладку) — не тратим трафик:
  // отпускаем все активные видео, к ним вернёмся с сохранённой позиции.
  useEffect(() => {
    const onHidden = () => {
      if (document.visibilityState === "hidden") releaseAllVideos();
    };
    document.addEventListener("visibilitychange", onHidden);
    return () => document.removeEventListener("visibilitychange", onHidden);
  }, []);

  return (
    <RouterProvider initialPath="/catalog">
      <SessionProvider>
        <HeaderPhotoProvider>
          <CartProvider>
            <WebGate>
              <ChunkGuard>
                <Suspense fallback={<ScreenFallback />}>
                  <Routes />
                </Suspense>
              </ChunkGuard>
            </WebGate>            <Toaster />
          </CartProvider>
        </HeaderPhotoProvider>
      </SessionProvider>
    </RouterProvider>
  );
}
