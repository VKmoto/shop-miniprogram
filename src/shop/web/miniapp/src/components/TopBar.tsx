import { useEffect, type ReactNode } from "react";
import { CaretLeft } from "@phosphor-icons/react";
import { getBackButton, hapticImpact } from "../lib/host";
import { useRouter } from "../router";

interface TopBarProps {
  title: string;
  /** Show a back chevron (and hook the host back button to history). */
  back?: boolean;
  right?: ReactNode;
  subtitle?: ReactNode;
}

export function TopBar({ title, back, right, subtitle }: TopBarProps) {
  const router = useRouter();

  useEffect(() => {
    const bb = getBackButton();
    if (!back) {
      bb.hide();
      return;
    }
    bb.show();
    const off = bb.onClick(() => router.back());
    return () => {
      off();
      bb.hide();
    };
  }, [back, router]);

  return (
    <header className="appbar">
      <div className="appbar__inner">
        {back ? (
          <button
            type="button"
            className="pressable"
            aria-label="Назад"
            onClick={() => {
              hapticImpact("light");
              router.back();
            }}
            style={{
              width: 44,
              height: 44,
              border: 0,
              background: "transparent",
              color: "var(--text)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            <CaretLeft size={24} weight="bold" />
          </button>
        ) : null}
        <div style={{ minWidth: 0, flex: 1 }}>
          <h1 className="appbar__title">{title}</h1>
          {subtitle ? <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{subtitle}</div> : null}
        </div>
        {right}
      </div>
    </header>
  );
}
