import { defineConfig, devices } from '@playwright/test'

const baseURL = process.env.E2E_BASE_URL || 'http://localhost:3000'

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: 'html',
  use: {
    baseURL,
    trace: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command: 'pnpm dev',
    // e2e/agent.spec.ts covers the Python agent.
    env: { NEXT_PUBLIC_EZC_WIRE_SOURCE: '0' },
    url: baseURL,
    reuseExistingServer: !process.env.CI || Boolean(process.env.E2E_BASE_URL),
  },
})
