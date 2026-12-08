import { Bag, Trash } from "@phosphor-icons/react";
import { formatMoney } from "../../lib/format";
import { useRouter } from "../../router";
import { useCart } from "../../state/cart";
import { TopBar } from "../../components/TopBar";
import { Button } from "../../components/Button";
import { Stepper } from "../../components/Stepper";
import { EmptyState } from "../../components/EmptyState";
import { ErrorState } from "../../components/ErrorState";
import { SkeletonList } from "../../components/Skeleton";
import { BottomNav } from "../../components/BottomNav";

export function CartScreen() {
  const router = useRouter();
  const { cart, loading, error, pending, set, remove, refresh } = useCart();

  return (
    <div
      className={
        "screen screen--with-nav" + (cart.items.length > 0 ? " screen--with-cta" : "")
      }
    >
      <TopBar title="Корзина" />
      <div className="screen__inner" style={{ paddingTop: 12 }}>
        {loading ? (
          <SkeletonList count={3} />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void refresh()} />
        ) : cart.items.length === 0 ? (
          <EmptyState
            icon={<Bag size={40} weight="duotone" />}
            title="Корзина пуста"
            description="Добавьте товары из каталога."
            action={
              <Button variant="secondary" onClick={() => router.navigate("/catalog")}>
                В каталог
              </Button>
            }
          />
        ) : (
          <div className="stack" style={{ gap: 10 }}>
            {cart.items.map((item) => (
              <div
                key={`${item.product_id}:${item.variant_id ?? ""}`}
                className="card"
                style={{ padding: 12 }}
              >
                <div className="row row--between" style={{ alignItems: "flex-start" }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: 15 }}>
                      {item.title}
                      {item.variant_label ? ` · ${item.variant_label}` : ""}
                    </div>
                    <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>
                      {formatMoney(item.price)} / шт
                    </div>
                  </div>
                  <button
                    type="button"
                    className="pressable"
                    aria-label={`Удалить ${item.title}`}
                    disabled={pending}
                    onClick={() => void remove(item.product_id, item.variant_id || undefined)}
                    style={{
                      width: 44,
                      height: 44,
                      border: 0,
                      background: "transparent",
                      color: "var(--danger)",
                      cursor: "pointer",
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <Trash size={20} weight="bold" />
                  </button>
                </div>
                <div className="row row--between" style={{ marginTop: 8 }}>
                  <Stepper
                    value={item.qty}
                    min={1}
                    onChange={(q) =>
                      void set(item.product_id, q, item.variant_id || undefined)
                    }
                    disabled={pending}
                    label={`Количество: ${item.title}`}
                  />
                  <span className="price">{formatMoney(itemTotal(item.price, item.qty))}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {cart.items.length > 0 ? (
        <div className="sticky-cta sticky-cta--above-tabbar">
          <div className="sticky-cta__inner stack" style={{ gap: 10 }}>
            <div className="row row--between">
              <span className="muted">Итого · {cart.items_count} шт</span>
              <span className="price" style={{ fontSize: 20 }}>
                {formatMoney(cart.total)}
              </span>
            </div>
            <Button block size="lg" disabled={pending} onClick={() => router.navigate("/checkout")}>
              Оформить заказ
            </Button>
          </div>
        </div>
      ) : null}
      {/* Меню остаётся и в корзине: уход с экрана не должен требовать «назад».
          Кнопка оформления поднята над таб-баром (.sticky-cta--above-tabbar). */}
      <BottomNav />
    </div>
  );
}

/* Per-line display helper. Uses BigInt cents so there is no float math.
   The authoritative total still comes from the backend (cart.total). */
function itemTotal(price: string, qty: number): string {
  const [intRaw, fracRaw] = price.replace(/[^0-9.]/g, "").split(".");
  const cents = BigInt(intRaw || "0") * 100n + BigInt((fracRaw ?? "00").padEnd(2, "0").slice(0, 2));
  const total = cents * BigInt(qty);
  const sign = total < 0n ? "-" : "";
  const abs = total < 0n ? -total : total;
  const whole = abs / 100n;
  const frac = (abs % 100n).toString().padStart(2, "0");
  const showFrac = frac !== "00";
  const wholeStr = whole.toString().replace(/\B(?=(\d{3})+(?!\d))/g, "\u00A0");
  return showFrac ? `${sign}${wholeStr}.${frac}` : `${sign}${wholeStr}`;
}
