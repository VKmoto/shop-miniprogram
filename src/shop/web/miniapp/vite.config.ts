import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Base "./" so the built bundle can be served from any sub-path (e.g. /app on the
// aiohttp backend). /api and /media are proxied to the Python backend in dev.
export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "dist",
    sourcemap: true,
  },
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8123",
        changeOrigin: true,
      },
      "/media": {
        target: "http://localhost:8123",
        changeOrigin: true,
      },
    },
  },
});
