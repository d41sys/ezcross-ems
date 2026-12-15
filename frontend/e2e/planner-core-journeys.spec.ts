import { expect, test, type Page, type Response } from '@playwright/test'

const DEMO_EMAIL = process.env.E2E_DEMO_EMAIL || 'demo@digires.eu'
const DEMO_PASSWORD = process.env.E2E_DEMO_PASSWORD || 'demo1234'

interface RuntimeDiagnostics {
  pageErrors: string[]
  serverErrors: string[]
}

function attachDiagnostics(page: Page): RuntimeDiagnostics {
  const diagnostics: RuntimeDiagnostics = {
    pageErrors: [],
    serverErrors: [],
  }

  page.on('pageerror', (error: Error) => {
    diagnostics.pageErrors.push(error.message)
  })

  page.on('response', (response: Response) => {
    if (response.status() >= 500) {
      diagnostics.serverErrors.push(`${response.status()} ${response.url()}`)
    }
  })

  return diagnostics
}

async function signInAsDemoUser(page: Page): Promise<void> {
  await page.goto('/auth/login', { waitUntil: 'networkidle' })
  await expect(page.getByRole('heading', { name: /welcome back/i })).toBeVisible({ timeout: 20_000 })

  const emailInput = page.getByLabel('Email', { exact: true })
  const passwordInput = page.getByLabel('Password', { exact: true })
  await emailInput.fill(DEMO_EMAIL)
  await passwordInput.fill(DEMO_PASSWORD)
  await page.getByRole('button', { name: /sign in/i }).click()

  await expect(page).toHaveURL(/\/dashboard/, { timeout: 25_000 })
}

test.describe('Planner core journeys', () => {
  test.setTimeout(120_000)

  test('authenticates and navigates dashboard, environments, simulations, visualization, optimization, schedules, workspaces, and library without errors', async ({
    page,
  }) => {
    const diagnostics = attachDiagnostics(page)

    await signInAsDemoUser(page)

    // 1. Dashboard overview renders cleanly (either seeded environments or empty state)
    await expect(page.locator('main')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByText(/home did not load/i)).toHaveCount(0)

    // 2. Environments list -> open first visible seeded environment when available
    await page.goto('/environments', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Environments', exact: true })).toBeVisible({
      timeout: 25_000,
    })

    const firstEnvLink = page.locator('a[href^="/environments/"]').first()
    const emptyEnvsHeading = page.getByText('No environments yet')
    await expect(firstEnvLink.or(emptyEnvsHeading)).toBeVisible({ timeout: 25_000 })

    if ((await firstEnvLink.count()) > 0) {
      const envHref = await firstEnvLink.getAttribute('href')
      expect(envHref).toMatch(/^\/environments\/\d+/)
      const envIdMatch = envHref?.match(/^\/environments\/(\d+)/)
      expect(envIdMatch).not.toBeNull()
      const envId = envIdMatch![1]

      await firstEnvLink.click()
      await expect(page).toHaveURL(new RegExp(`/environments/${envId}`), { timeout: 25_000 })
      // Wait for environment toolbar/canvas shell to settle
      await expect(page.locator('main')).toBeVisible({ timeout: 25_000 })

      // 2a. Environment simulations view
      await page.goto(`/environments/${envId}/simulations`, { waitUntil: 'domcontentloaded' })
      await expect(page.getByRole('heading', { name: 'Experiments', exact: true })).toBeVisible({
        timeout: 25_000,
      })

      // 2b. Environment visualization view
      await page.goto(`/environments/${envId}/visualization`, { waitUntil: 'domcontentloaded' })
      await expect(page.locator('main')).toBeVisible({ timeout: 25_000 })
      await expect(page.getByText('Invalid experiment run ID')).toHaveCount(0)
    }

    // 3. Optimization runs overview (US spelling)
    await page.goto('/optimization', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Optimization', exact: true })).toBeVisible({
      timeout: 25_000,
    })

    // 4. Schedules page
    await page.goto('/schedules', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Schedules', exact: true })).toBeVisible({
      timeout: 25_000,
    })

    // 5. Workspaces page
    await page.goto('/workspaces', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Workspaces', exact: true })).toBeVisible({
      timeout: 25_000,
    })

    // 6. Resource library page
    await page.goto('/dashboard/library', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Library', exact: true })).toBeVisible({
      timeout: 25_000,
    })

    expect(diagnostics.pageErrors, `Uncaught page errors: ${diagnostics.pageErrors.join('; ')}`).toEqual([])
    expect(diagnostics.serverErrors, `HTTP 5xx responses: ${diagnostics.serverErrors.join('; ')}`).toEqual([])
  })
})
