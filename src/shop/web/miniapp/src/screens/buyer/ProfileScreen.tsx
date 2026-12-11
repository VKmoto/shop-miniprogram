import { Bag, Receipt, UserCircle, Gear } from "@phosphor-icons/react";
import { formatMoney } from "../../lib/format";
import { useRouter } from "../../router";
import { useSession } from "../../state/session";
import { useCart } from "../../state/cart";
import { TopBar } from "../../components/TopBar";
import { BottomNav } from "../../components/BottomNav";
import { ListRow } from "../../components/ListRow";
import { ErrorState } from "../../components/ErrorState";
import { t } from "../../lib/i18n";

export function ProfileScreen() {
  const router = useRouter();
  const { me, loading, error, reload } = useSession();
  const { cart } = useCart();

  return (
    <div className="screen screen--with-nav">
      <TopBar title={t("app.bottom_nav.8")} />
      <div className="screen__inner" style={{ paddingTop: 12 }}>
        {loading ? (
          <div className="card" style={{ padding: 20, textAlign: "center" }}>
            <div className="muted">{t("app.profile_screen.157")}</div>
          </div>
        ) : error ? (
          <ErrorState title={error.title} message={error.message} fatal={error.fatal} onRetry={reload} />
        ) : me ? (
          <div className="stack" style={{ gap: 16 }}>
            <div className="card row" style={{ padding: 16, gap: 14 }}>
              <div
                style={{
                  width: 56,
                  height: 56,
                  borderRadius: "50%",
                  background: "var(--surface-2)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  color: "var(--primary)",
                }}
              >
                <UserCircle size={32} weight="duotone" />
              </div>
              <div>
                <div style={{ fontWeight: 700, fontSize: 17 }}>{me.display_name}</div>
              </div>
            </div>

            <div className="card" style={{ overflow: "hidden" }}>
              <ListRow
                onClick={() => router.navigate("/cart")}
                left={<Bag size={22} weight="duotone" color="var(--primary)" />}
                title={t("app.bottom_nav.6")}
                right={
                  <span className="muted" style={{ fontSize: 14 }}>
                    {cart.items_count > 0 ? `${cart.items_count} · ${formatMoney(cart.total)}` : t("app.profile_screen.158")}
                  </span>
                }
                style={{ borderBottom: "1px solid var(--border)", borderRadius: 0 }}
              />
              <ListRow
                onClick={() => router.navigate("/orders")}
                left={<Receipt size={22} weight="duotone" color="var(--primary)" />}
                title={t("app.orders_screen.139")}
                style={{ borderBottom: "1px solid var(--border)", borderRadius: 0 }}
              />
              {me.role === "owner" ? (
                <ListRow
                  onClick={() => router.navigate("/admin")}
                  left={<Gear size={22} weight="duotone" color="var(--brand-leaf)" />}
                  title={t("app.profile_screen.159")}
                  style={{ borderRadius: 0 }}
                />
              ) : null}
            </div>
          </div>
        ) : null}
      </div>
      <BottomNav />
    </div>
  );
}
