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
    // dist коммитится в repo (Amvera крутит python-toolchain и npm не запускает) —
    // source maps на 2+ МБ в прод-бандле не нужны
    sourcemap: false,
    rollupOptions: {
      output: {
        // Библиотеки в отдельный чанк: при обновлении приложения меняется только
        // наш код, а React+иконки остаются в кэше браузера (у них год immutable).
        manualChunks: {
          vendor: ["react", "react-dom"],
          icons: ["@phosphor-icons/react"],
        },
      },
    },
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
