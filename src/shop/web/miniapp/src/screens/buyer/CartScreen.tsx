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
import { t } from "../../lib/i18n";

export function CartScreen() {
  const router = useRouter();
  const { cart, loading, error, pending, set, remove, refresh } = useCart();

  return (
    <div
      className={
        "screen screen--with-nav" + (cart.items.length > 0 ? " screen--with-cta" : "")
      }
    >
      <TopBar title={t("app.bottom_nav.6")} />
      <div className="screen__inner" style={{ paddingTop: 12 }}>
        {loading ? (
          <SkeletonList count={3} />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void refresh()} />
        ) : cart.items.length === 0 ? (
          <EmptyState
            icon={<Bag size={40} weight="duotone" />}
            title={t("app.handlers.90")}
            description={t("app.cart_screen.96")}
            action={
              <Button variant="secondary" onClick={() => router.navigate("/catalog")}>
                {t("app.cart_screen.97")}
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
                      {formatMoney(item.price)} {t("app.cart_screen.98")}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="pressable"
                    aria-label={t("app.cart_screen.99", { "0": item.title })}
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
                    label={t("app.cart_screen.100", { "0": item.title })}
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
              <span className="muted">{t("app.cart_screen.101")} {cart.items_count} {t("app.handlers.95")}</span>
              <span className="price" style={{ fontSize: 20 }}>
                {formatMoney(cart.total)}
              </span>
            </div>
            <Button block size="lg" disabled={pending} onClick={() => router.navigate("/checkout")}>
              {t("app.cart_screen.102")}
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
