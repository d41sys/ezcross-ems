import { expect, test } from '@playwright/test'

const uniqueEmail = () => `e2e-${Date.now()}@test.digires.eu`

test(
  'full user journey: register -> environment -> editor workflow',
  async ({ page }) => {
    test.setTimeout(90_000)
    const email = uniqueEmail()
    const password = 'E2eTest123!'

    await page.goto('/auth/register')
    await page.getByLabel(/full name/i).fill('E2E Test User')
    await page.getByLabel(/email/i).fill(email)
    await page.getByLabel('Password', { exact: true }).fill(password)
    await page.getByRole('button', { name: /create account/i }).click()
    await expect(page).toHaveURL(/\/dashboard/, { timeout: 15000 })

    await page.getByRole('link', { name: 'New environment' }).click()
    await expect(page).toHaveURL(/\/environments$/, { timeout: 15000 })
    await page.getByRole('button', { name: 'New environment' }).first().click()
    await page.getByLabel('Environment name').fill('E2E Grid Environment')
    await page.getByRole('button', { name: /create environment/i }).click()

    await expect(page).toHaveURL(/\/environments\/\d+/, { timeout: 15000 })
    await expect(page.getByRole('heading', { name: /e2e grid environment/i })).toBeVisible()
    await expect(page.getByRole('radiogroup', { name: 'Canvas view' })).toBeVisible()

    await page.getByRole('button', { name: 'New experiment' }).first().click()
    await expect(page.getByRole('heading', { name: 'Experiments', exact: true })).toBeVisible()
  },
)

