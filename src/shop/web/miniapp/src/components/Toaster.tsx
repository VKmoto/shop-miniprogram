import { useEffect, useState } from "react";
import { subscribeToast } from "../lib/toast";

/** Плашка с подтверждением действия: появляется снизу и гаснет сама.
    pointerEvents: none — не перехватывает нажатия по интерфейсу под ней. */
export function Toaster() {
  const [text, setText] = useState<string | null>(null);

  useEffect(() => {
    const unsubscribe = subscribeToast(setText);
    return () => unsubscribe();
  }, []);

  if (!text) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      style={{
        position: "fixed",
        left: 0,
        right: 0,
        bottom: "calc(var(--safe-bottom) + 72px)",
        display: "flex",
        justifyContent: "center",
        zIndex: 300,
        pointerEvents: "none",
        padding: "0 16px",
      }}
    >
      <div
        style={{
          maxWidth: "86vw",
          padding: "10px 16px",
          borderRadius: 999,
          background: "var(--text)",
          color: "var(--bg)",
          fontSize: 14,
          fontWeight: 600,
          lineHeight: 1.3,
          boxShadow: "0 8px 24px rgba(0, 0, 0, 0.2)",
          textAlign: "center",
        }}
      >
        {text}
      </div>
    </div>
  );
}
