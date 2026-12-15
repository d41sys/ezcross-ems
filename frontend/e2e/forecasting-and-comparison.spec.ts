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

  await page.getByLabel('Email', { exact: true }).fill(DEMO_EMAIL)
  await page.getByLabel('Password', { exact: true }).fill(DEMO_PASSWORD)
  await page.getByRole('button', { name: /sign in/i }).click()

  await expect(page).toHaveURL(/\/dashboard/, { timeout: 25_000 })
}

test.describe('Forecasting and comparison journeys', () => {
  test.setTimeout(120_000)

  test('renders forecasting workbench, experiments list, experiment comparison, and optimization comparison with real data or honest empty states', async ({
    page,
  }) => {
    const diagnostics = attachDiagnostics(page)

    await signInAsDemoUser(page)

    // 1. Forecasting workbench (/forecasting)
    await page.goto('/forecasting', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Forecasting workbench', exact: true })).toBeVisible({
      timeout: 25_000,
    })
    await expect(
      page.locator('table').first().or(page.getByText('No forecast configurations yet')),
    ).toBeVisible({ timeout: 25_000 })

    // 2. Experiments list (/experiments)
    await page.goto('/experiments', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Experiments', exact: true })).toBeVisible({
      timeout: 25_000,
    })
    await expect(page.getByRole('button', { name: /new experiment/i })).toBeVisible({
      timeout: 25_000,
    })

    // 3. Compare experiments (/experiments/compare)
    await page.goto('/experiments/compare', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Compare experiments', exact: true })).toBeVisible({
      timeout: 25_000,
    })
    await expect(page.locator('main')).toBeVisible({ timeout: 20_000 })

    // 4. Optimization run comparison (/optimization/compare)
    await page.goto('/optimization/compare', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: 'Compare runs', exact: true })).toBeVisible({
      timeout: 25_000,
    })

    const runToggleGroup = page.getByRole('group', { name: /toggle runs in comparison/i })
    const noRunsEmptyState = page.getByText('No completed runs to compare yet.')
    await expect(runToggleGroup.or(noRunsEmptyState)).toBeVisible({ timeout: 25_000 })

    if ((await runToggleGroup.count()) > 0) {
      const runButtons = runToggleGroup.getByRole('button')
      const buttonCount = await runButtons.count()
      if (buttonCount >= 2) {
        await runButtons.nth(0).click()
        await runButtons.nth(1).click()
        await expect(page.locator('table').first()).toBeVisible({ timeout: 25_000 })
      }
    }

    expect(diagnostics.pageErrors, `Uncaught page errors: ${diagnostics.pageErrors.join('; ')}`).toEqual([])
    expect(diagnostics.serverErrors, `HTTP 5xx responses: ${diagnostics.serverErrors.join('; ')}`).toEqual([])
  })
})
