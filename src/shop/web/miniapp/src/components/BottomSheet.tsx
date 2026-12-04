import { useEffect, type ReactNode } from "react";

interface BottomSheetProps {
  open: boolean;
  onClose: () => void;
  title?: string;
  children: ReactNode;
}

export function BottomSheet({ open, onClose, title, children }: BottomSheetProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.4)",
        display: "flex",
        flexDirection: "column",
        justifyContent: "flex-end",
        zIndex: 100,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        style={{
          borderTopLeftRadius: "var(--radius-lg)",
          borderTopRightRadius: "var(--radius-lg)",
          maxHeight: "75vh",
          overflowY: "auto",
          padding: "16px",
          paddingBottom: "calc(16px + var(--safe-bottom))",
        }}
      >
        {/* Handle bar */}
        <div
          aria-hidden
          style={{
            width: 40,
            height: 4,
            background: "var(--border)",
            borderRadius: 2,
            margin: "0 auto 12px",
          }}
        />
        {title ? (
          <h2 className="section-title" style={{ marginBottom: 12 }}>
            {title}
          </h2>
        ) : null}
        {children}
      </div>
    </div>
  );
}
