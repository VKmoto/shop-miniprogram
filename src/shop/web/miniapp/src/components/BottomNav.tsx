import {
  Bag,
  House,
  Receipt,
  UserCircle,
} from "@phosphor-icons/react";
import { useCart } from "../state/cart";
import { useRouter } from "../router";
import { t } from "../lib/i18n";

const TABS = [
  { path: "/catalog", label: t("app.bottom_nav.5"), Icon: House },
  { path: "/cart", label: t("app.bottom_nav.6"), Icon: Bag },
  { path: "/orders", label: t("app.bottom_nav.7"), Icon: Receipt },
  { path: "/profile", label: t("app.bottom_nav.8"), Icon: UserCircle },
] as const;

export function BottomNav() {
  const { path, navigate } = useRouter();
  const { cart } = useCart();

  return (
    <nav className="tabbar" aria-label={t("app.bottom_nav.9")}>
      {TABS.map(({ path: tabPath, label, Icon }) => {
        const active = path === tabPath || path.startsWith(tabPath + "/");
        return (
          <button
            key={tabPath}
            type="button"
            className="tabbar__item"
            data-active={active}
            aria-current={active ? "page" : undefined}
            onClick={() => navigate(tabPath)}
          >
            <Icon size={24} weight={active ? "fill" : "regular"} />
            <span>{label}</span>
            {tabPath === "/cart" && cart.items_count > 0 ? (
              <span className="badge-count" aria-label={t("app.bottom_nav.10", { "0": cart.items_count })}>
                {cart.items_count > 99 ? "99+" : cart.items_count}
              </span>
            ) : null}
          </button>
        );
      })}
    </nav>
  );
}
