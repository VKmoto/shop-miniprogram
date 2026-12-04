import {
  Bag,
  House,
  Receipt,
  UserCircle,
} from "@phosphor-icons/react";
import { useCart } from "../state/cart";
import { useRouter } from "../router";

const TABS = [
  { path: "/catalog", label: "Каталог", Icon: House },
  { path: "/cart", label: "Корзина", Icon: Bag },
  { path: "/orders", label: "Заказы", Icon: Receipt },
  { path: "/profile", label: "Профиль", Icon: UserCircle },
] as const;

export function BottomNav() {
  const { path, navigate } = useRouter();
  const { cart } = useCart();

  return (
    <nav className="tabbar" aria-label="Основная навигация">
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
              <span className="badge-count" aria-label={`${cart.items_count} в корзине`}>
                {cart.items_count > 99 ? "99+" : cart.items_count}
              </span>
            ) : null}
          </button>
        );
      })}
    </nav>
  );
}
