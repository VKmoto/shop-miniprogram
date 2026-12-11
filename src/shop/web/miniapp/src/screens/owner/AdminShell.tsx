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
import { t } from "../../lib/i18n";

// exact есть у всех вкладок: тогда уния объектов однообразна и деструктурируется без ошибок.
const ADMIN_TABS = [
  { path: "/admin", label: t("app.admin_dashboard_screen.214"), Icon: ChartBar, exact: true },
  { path: "/admin/orders", label: t("app.bottom_nav.7"), Icon: ClipboardText, exact: false },
  { path: "/admin/products", label: t("app.admin_new_order_screen.232"), Icon: Package, exact: false },
  { path: "/admin/categories", label: t("app.admin_categories_screen.193"), Icon: Tag, exact: false },
  { path: "/admin/payment-details", label: t("app.admin_shell.395"), Icon: CreditCard, exact: false },
  { path: "/admin/settings", label: t("app.admin_settings_screen.379"), Icon: Sliders, exact: false },
] as const;

export function OwnerGate({ children }: { children: ReactNode }) {
  const { me, loading, error, reload } = useSession();
  if (loading)
    return (
      <div className="screen">
        <TopBar title={t("app.admin_shell.396")} />
        <div className="screen__inner" style={{ paddingTop: 40, textAlign: "center" }}>
          <div className="muted">{t("app.admin_shell.397")}</div>
        </div>
      </div>
    );
  if (error)
    return (
      <div className="screen">
        <TopBar title={t("app.admin_shell.396")} />
        <ErrorState title={error.title} message={error.message} fatal={error.fatal} onRetry={reload} />
      </div>
    );
  if (!me || me.role !== "owner")
    return (
      <div className="screen">
        <TopBar title={t("app.admin_shell.396")} />
        <ErrorState title={t("app.api.46")} message={t("app.admin_shell.398")} />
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
      <nav className="tabbar" aria-label={t("app.admin_shell.396")}>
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
          aria-label={t("app.admin_shell.399")}
          onClick={() => navigate("/catalog")}
          style={{ flex: "0 0 48px" }}
        >
          <House size={22} weight="regular" />
          <span style={{ fontSize: 10 }}>{t("app.admin_shell.399")}</span>
        </button>
      </nav>
    </div>
  );
}
