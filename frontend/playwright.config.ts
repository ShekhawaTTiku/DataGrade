import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "@playwright/test";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, "..");
const sandbox = process.env.DQ_TEST_STORAGE ?? path.join(__dirname, "test-results", "isolated");
const python = process.platform === "win32" ? "py -3.11" : "python3.11";
const port = 18761;
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: ".",
  testMatch: ["e2e/**/*.spec.ts", "tests/**/*.spec.ts"],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 180_000,
  expect: {
    timeout: 20_000,
  },
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL,
    channel: "chrome",
    headless: true,
    viewport: { width: 1440, height: 900 },
    actionTimeout: 15_000,
    trace: "off",
    screenshot: "only-on-failure",
  },
  webServer: {
    command: `${python} -m uvicorn backend.main:app --host 127.0.0.1 --port ${port}`,
    env: {
      UPLOAD_DIR: sandbox,
      DATABASE_URL: "sqlite:///" + path.join(sandbox, "qa.db").replaceAll("\\", "/"),
      ...(process.env.DQ_LIVE === "1" ? {} : { GEMINI_API_KEY: "", GROQ_API_KEY: "" }),
    },
    cwd: ROOT_DIR,
    url: `${baseURL}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
