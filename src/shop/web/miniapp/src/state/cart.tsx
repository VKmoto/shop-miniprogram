/* Cart: the backend is the source of truth (add/set/remove all return the full
   cart shape). This context caches the latest cart and exposes mutating helpers
   that call the API and store the returned cart — so the badge and total stay
   consistent with the server without any frontend math. */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api } from "../lib/api";
import { hapticNotify } from "../lib/host";
import type { Cart } from "../lib/types";
import { t } from "../lib/i18n";

const EMPTY_CART: Cart = { items: [], items_count: 0, total: "0.00" };

interface CartValue {
  cart: Cart;
  loading: boolean;
  pending: boolean;
  error: string | null;
  qtyOf: (productId: string) => number;
  add: (productId: string, qty?: number, variantId?: string) => Promise<void>;
  addMany: (lines: { product_id: string; variant_id?: string; qty: number }[]) => Promise<void>;
  set: (productId: string, qty: number, variantId?: string) => Promise<void>;
  remove: (productId: string, variantId?: string) => Promise<void>;
  refresh: () => Promise<void>;
  clear: () => void;
}

const CartContext = createContext<CartValue | null>(null);

export function CartProvider({ children }: { children: ReactNode }) {
  const [cart, setCart] = useState<Cart>(EMPTY_CART);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setCart(await api.cart());
    } catch (err) {
      setError(err instanceof Error ? err.message : t("app.cart.422"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const run = useCallback(
    async (fn: () => Promise<Cart>, notify: "add" | "remove" | "change" = "change") => {
      setPending(true);
      setError(null);
      try {
        const next = await fn();
        setCart(next);
        hapticNotify(notify === "remove" ? "warning" : "success");
      } catch (err) {
        setError(err instanceof Error ? err.message : t("app.cart.423"));
        hapticNotify("error");
      } finally {
        setPending(false);
      }
    },
    [],
  );

  const value = useMemo<CartValue>(
    () => ({
      cart,
      loading,
      pending,
      error,
      qtyOf: (productId) =>
        cart.items.find((i) => i.product_id === productId)?.qty ?? 0,
      add: (productId, qty = 1, variantId) =>
        run(() => api.cartAdd([{ product_id: productId, variant_id: variantId, qty }]), "add"),
      // набрали несколько фасовок одного товара за один заход — одна отправка
      addMany: (lines) => run(() => api.cartAdd(lines), "add"),
      set: (productId, qty, variantId) => run(() => api.cartSet(productId, qty, variantId)),
      remove: (productId, variantId) => run(() => api.cartRemove(productId, variantId), "remove"),
      refresh,
      clear: () => setCart(EMPTY_CART),
    }),
    [cart, loading, pending, error, run, refresh],
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useCart(): CartValue {
  const ctx = useContext(CartContext);
  if (!ctx) throw new Error("useCart must be used inside CartProvider");
  return ctx;
}
