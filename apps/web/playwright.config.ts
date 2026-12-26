import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:3108",
    headless: true,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
      },
    },
  ],
  webServer: [
    {
      command: "C:\\dev\\KISHAAN\\.venv\\Scripts\\python.exe e2e/run_e2e_api.py --port 8108",
      url: "http://127.0.0.1:8108/health/live",
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: "npx next start -p 3108 -H 127.0.0.1",
      url: "http://127.0.0.1:3108/api/health",
      reuseExistingServer: false,
      timeout: 30_000,
      env: {
        NODE_ENV: "production",
        INTERNAL_API_BASE_URL: "http://127.0.0.1:8108",
        NEXT_PUBLIC_OBJECT_STORAGE_ORIGIN: "https://r2-e2e.kishaan.test",
      },
    },
  ],
});
