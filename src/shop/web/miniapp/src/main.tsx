import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { applyHostTheme, markReady } from "./lib/host";
import "./styles/tokens.css";
import "./styles/global.css";

async function enableMocking(): Promise<void> {
  if (import.meta.env.VITE_MOCK !== "1") return;
  const { worker } = await import("./mocks/browser");
  await worker.start({ onUnhandledRequest: "bypass", quiet: true });
}

async function bootstrap(): Promise<void> {
  await enableMocking();
  applyHostTheme();
  markReady();
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void bootstrap();
