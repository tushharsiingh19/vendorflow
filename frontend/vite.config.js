import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
// Dev only: /api is proxied to the local backend. In production set VITE_API_BASE_URL to the deployed backend URL.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: process.env.VITE_DEV_PROXY_TARGET || "http://localhost:8000", rewrite: p => p.replace(/^\/api/, "") } } },
});
