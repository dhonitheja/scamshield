import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// app/*.js holds JSX (Next.js allows it); tell Vite's transformer to parse .js as JSX.
export default defineConfig({
  plugins: [react({ include: /\.(js|jsx)$/ })],
  oxc: { include: /\.(js|jsx)$/, lang: "jsx", jsx: { runtime: "automatic" } },
  test: { environment: "jsdom" },
});
