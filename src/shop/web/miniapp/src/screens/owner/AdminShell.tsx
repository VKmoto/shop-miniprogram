import type { ReactNode } from "react";
import {
  ChartBar,
  ClipboardText,
  Package,
  Tag,
  CreditCard,
  Sliders,
  House,
} from "@phosphor-icons/react";
import { useRouter } from "../../router";
import { useSession } from "../../state/session";
import { ErrorState } from "../../components/ErrorState";
import { TopBar } from "../../components/TopBar";

// exact есть у всех вкладок: тогда уния объектов однообразна и деструктурируется без ошибок.
const ADMIN_TABS = [
  { path: "/admin", label: "Обзор", Icon: ChartBar, exact: true },
  { path: "/admin/orders", label: "Заказы", Icon: ClipboardText, exact: false },
  { path: "/admin/products", label: "Товары", Icon: Package, exact: false },
  { path: "/admin/categories", label: "Разделы", Icon: Tag, exact: false },
  { path: "/admin/payment-details", label: "Оплата", Icon: CreditCard, exact: false },
  { path: "/admin/settings", label: "Настройки", Icon: Sliders, exact: false },
] as const;

export function OwnerGate({ children }: { children: ReactNode }) {
  const { me, loading, error, reload } = useSession();
  if (loading)
    return (
      <div className="screen">
        <TopBar title="Управление" />
        <div className="screen__inner" style={{ paddingTop: 40, textAlign: "center" }}>
          <div className="muted">Проверяем доступ…</div>
        </div>
      </div>
    );
  if (error)
    return (
      <div className="screen">
        <TopBar title="Управление" />
        <ErrorState title={error.title} message={error.message} fatal={error.fatal} onRetry={reload} />
      </div>
    );
  if (!me || me.role !== "owner")
    return (
      <div className="screen">
        <TopBar title="Управление" />
        <ErrorState title="Нет доступа" message="Этот раздел доступен только владельцу." />
      </div>
    );
  return <>{children}</>;
}

export function AdminShell({
  title,
  children,
  right,
  back,
}: {
  title: string;
  children: ReactNode;
  right?: ReactNode;
  back?: boolean;
}) {
  const { path, navigate } = useRouter();
  return (
    <div className="screen screen--with-nav">
      <TopBar title={title} right={right} back={back} />
      <div className="screen__inner" style={{ paddingTop: 12 }}>
        {children}
      </div>
      <nav className="tabbar" aria-label="Управление">
        {ADMIN_TABS.map(({ path: tabPath, label, Icon, exact }) => {
          const active = exact
            ? path === tabPath
            : path === tabPath || path.startsWith(tabPath + "/");
          return (
            <button
              key={tabPath}
              type="button"
              className="tabbar__item"
              data-active={active}
              onClick={() => navigate(tabPath)}
              style={{ flex: "0 1 auto", minWidth: 0 }}
            >
              <Icon size={22} weight={active ? "fill" : "regular"} />
              <span style={{ fontSize: 10 }}>{label}</span>
            </button>
          );
        })}
        <button
          type="button"
          className="tabbar__item"
          aria-label="Витрина"
          onClick={() => navigate("/catalog")}
          style={{ flex: "0 0 48px" }}
        >
          <House size={22} weight="regular" />
          <span style={{ fontSize: 10 }}>Витрина</span>
        </button>
      </nav>
    </div>
  );
}
