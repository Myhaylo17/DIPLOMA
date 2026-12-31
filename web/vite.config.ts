import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "src") } },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        // Another API (a second data set, a test run) without touching the default one.
        target: process.env["KPITREE_API_URL"] ?? "http://127.0.0.1:8000",
        // The API compares the address of the page with the one it is asked at. With a changed one
        // it would refuse every POST from another port than 5173 (403 cross_site_request).
        changeOrigin: false,
      },
    },
  },
  // One bundle (about 570 kB gzipped): the application is served from the same machine only.
  build: { chunkSizeWarningLimit: 2000 },
  test: {
    restoreMocks: true,
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
