import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { applyHostTheme, markReady } from "./lib/host";
import { applyPalette } from "./lib/palette";
import "./styles/tokens.css";
import "./styles/global.css";

async function enableMocking(): Promise<void> {
  if (import.meta.env.VITE_MOCK !== "1") return;
  const { worker } = await import("./mocks/browser");
  await worker.start({ onUnhandledRequest: "bypass", quiet: true });
}

async function bootstrap(): Promise<void> {
  await enableMocking();
  // Порядок важен: сначала тема хоста (data-theme light/dark + bg/text),
  // потом палитра магазина (выставляет цвета из lib/palettes.ts поверх темы).
  // data-palette уже в <html> — сервер встроил её до первой отрисовки.
  applyHostTheme();
  applyPalette();
  markReady();
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void bootstrap();
