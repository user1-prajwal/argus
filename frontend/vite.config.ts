import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// ARGUS API layer runs on :8000 by default (uvicorn app.api.main:app).
// The dev server proxies /api/* to it so the frontend never needs a
// hardcoded absolute origin, and CORS is a non-issue in development.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
