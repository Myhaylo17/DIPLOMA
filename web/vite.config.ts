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
    // Another API (a second data set, a test run) without touching the default one.
    proxy: { "/api": process.env["KPITREE_API_URL"] ?? "http://127.0.0.1:8000" },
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
