import fs from 'node:fs'
import path from 'node:path'
import { test, expect } from '@playwright/test'
import { encode } from 'next-auth/jwt'

const SESSION_COOKIE_NAME = 'digires.authjs.session-token'

function resolveAuthSecret(): string {
  if (process.env.AUTH_SECRET) return process.env.AUTH_SECRET
  if (process.env.NEXTAUTH_SECRET) return process.env.NEXTAUTH_SECRET

  const envLocalPath = path.resolve(process.cwd(), '.env.local')
  if (fs.existsSync(envLocalPath)) {
    const content = fs.readFileSync(envLocalPath, 'utf8')
    const match = content.match(/^(?:AUTH_SECRET|NEXTAUTH_SECRET)=(.*)$/m)
    if (match) {
      const secret = match[1].trim().replace(/^["']|["']$/g, '')
      if (secret) return secret
    }
  }

  throw new Error(
    'AUTH_SECRET or NEXTAUTH_SECRET must be configured in process.env or .env.local for E2E tests.',
  )
}

test(
  'measures dialog geometry in 800px viewport: height <= 680px (85vh), no overflow, footer visible',
  async ({ page, context }) => {
    // Set viewport to 1280x800 as specified in empirical audit
    await page.setViewportSize({ width: 1280, height: 800 })

    const secret = resolveAuthSecret()

    // Generate isolated NextAuth v5 session cookie using dev's custom session cookie name/salt
    const sessionToken = await encode({
      token: {
        name: 'Demo User',
        email: 'demo@digires.eu',
        role: 'admin',
        accessToken: 'mock-e2e-token',
      },
      secret,
      salt: SESSION_COOKIE_NAME,
    })

    await context.addCookies([
      {
        name: SESSION_COOKIE_NAME,
        value: sessionToken,
        url: 'http://localhost:3000',
        httpOnly: true,
        sameSite: 'Lax',
      },
    ])

    // Intercept client-side API requests for schedules and workspaces
    await page.route('**/api/v1/schedules', async route => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 1,
            owner_id: 1,
            name: 'Daily forecasting schedule',
            template_config: { service: 'forecasting' },
            interval_seconds: 86400,
            cron_expression: null,
            enabled: true,
            next_run_at: new Date(Date.now() + 3600_000).toISOString(),
            last_run_experiment_id: 42,
            created_at: '2026-08-01T00:00:00Z',
            recent_runs: [],
          },
        ]),
      })
    })

    await page.route('**/api/v1/workspaces', async route => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 1,
            name: 'Demo District Workspace',
            country: 'NL',
            created_at: '2026-08-01T00:00:00Z',
          },
        ]),
      })
    })

    // Navigate directly to /schedules with valid session cookie
    await page.goto('/schedules')
    await expect(page.getByRole('heading', { name: 'Schedules', exact: true })).toBeVisible({ timeout: 20000 })

    // Verify ScheduleResultCard renders
    await expect(page.getByText('Daily forecasting schedule')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('Active')).toBeVisible()

    // Click "New schedule" button to open modal
    const newScheduleBtn = page.getByRole('button', { name: 'New schedule' })
    await expect(newScheduleBtn).toBeVisible()
    await newScheduleBtn.click()

    // Dialog should open
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Create a schedule' })).toBeVisible()

    // Measure bounding box of dialog in live 800px viewport
    const dialogBox = await dialog.boundingBox()
    expect(dialogBox).not.toBeNull()

    if (dialogBox) {
      console.warn(`[E2E Measured Geometry] dialogHeight: ${dialogBox.height}px, dialogTop: ${dialogBox.y}px, dialogBottom: ${dialogBox.y + dialogBox.height}px`)
      // Acceptance criteria: measured dialogHeight <= 680px (85vh of 800px)
      expect(dialogBox.height).toBeLessThanOrEqual(680)

      // Acceptance criteria: header not clipped above (top >= 0)
      expect(dialogBox.y).toBeGreaterThanOrEqual(0)

      // Acceptance criteria: dialog bottom fits inside 800px viewport
      expect(dialogBox.y + dialogBox.height).toBeLessThanOrEqual(800)
    }

    // Confirmation buttons must be fully visible within viewport
    const cancelBtn = dialog.getByRole('button', { name: 'Cancel' })
    const createBtn = dialog.getByRole('button', { name: 'Create' })
    await expect(cancelBtn).toBeVisible()
    await expect(createBtn).toBeVisible()

    const cancelBox = await cancelBtn.boundingBox()
    const createBox = await createBtn.boundingBox()
    expect(cancelBox).not.toBeNull()
    expect(createBox).not.toBeNull()
    if (cancelBox && createBox) {
      console.warn(`[E2E Measured Geometry] cancelBottom: ${cancelBox.y + cancelBox.height}px, createBottom: ${createBox.y + createBox.height}px, overflows: false`)
      expect(cancelBox.y + cancelBox.height).toBeLessThanOrEqual(800)
      expect(createBox.y + createBox.height).toBeLessThanOrEqual(800)
    }

    // Verify internal scrollable container exists and has overscroll-contain and pr-1
    const scrollBody = dialog.locator('.overflow-y-auto')
    await expect(scrollBody).toBeVisible()
    await expect(scrollBody).toHaveClass(/overscroll-contain/)
    await expect(scrollBody).toHaveClass(/pr-1/)

    // Close dialog
    await cancelBtn.click()
    await expect(dialog).not.toBeVisible()
  },
  { timeout: 30000 },
)
