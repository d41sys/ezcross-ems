import { expect, test } from '@playwright/test'

const uniqueEmail = () => `e2e-${Date.now()}@test.digires.eu`

test(
  'full user journey: register -> environment -> editor workflow',
  async ({ page }) => {
    const email = uniqueEmail()
    const password = 'E2eTest123!'

    await page.goto('/auth/register')
    await page.getByLabel(/full name/i).fill('E2E Test User')
    await page.getByLabel(/email/i).fill(email)
    await page.getByLabel(/password/i).fill(password)
    await page.getByRole('button', { name: /create account/i }).click()
    await expect(page).toHaveURL(/\/dashboard/, { timeout: 15000 })

    await page.getByRole('button', { name: /new environment/i }).click()
    await page.getByLabel(/^name$/i).fill('E2E Grid Environment')
    await page.getByLabel(/description/i).fill('E2E low-voltage grid workflow')
    await page.getByRole('button', { name: /create environment/i }).click()

    await expect(page).toHaveURL(/\/environments\/\d+/, { timeout: 15000 })
    await expect(page.getByRole('heading', { name: /e2e grid environment/i })).toBeVisible()
    await expect(page.getByRole('tab', { name: /design/i })).toBeVisible()
    await expect(page.getByRole('tab', { name: /simulate/i })).toBeVisible()

    await page.getByRole('tab', { name: /simulate/i }).click()
    await expect(page.getByRole('button', { name: /create new simulation/i })).toBeVisible()
  },
  { timeout: 90000 },
)

