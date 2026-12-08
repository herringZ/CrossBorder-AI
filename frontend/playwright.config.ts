import { defineConfig, devices } from '@playwright/test';

/**
 * P2.10-10 Web AI 工作台 · Playwright E2E 配置。
 *
 * - 使用 **vite dev**（开发模式默认允许 Mock）作为被测前端，Mock 演示登录即可跑通页面流程；
 * - 使用系统 **Microsoft Edge**（channel=msedge）避免下载 Chromium（离线/内网可跑）；
 * - 单 worker 串行，保证 Mock 内存数据确定性。
 *
 * 运行：`npm run e2e`（如无 Edge，可 `npx playwright install chromium` 后改用 chromium）。
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:5174',
    headless: true,
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'msedge',
      use: { ...devices['Desktop Chrome'], channel: 'msedge' },
    },
  ],
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --port 5174 --strictPort',
    url: 'http://127.0.0.1:5174',
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
