const demoOrigin =
  process.env.ISOLATED_DEMO === "1"
    ? "http://127.0.0.1:18765"
    : "http://127.0.0.1:8765";
import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "qa",
  workers: 1,
  timeout: 130000,
  use: {
    baseURL: demoOrigin,
    serviceWorkers: "block",
    trace: "off",
    screenshot: "off",
    actionTimeout: 8000,
  },
});
