import { test, expect } from '@playwright/test'

test('landing page has hero heading', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toContainText(/district energy orchestration/i)
})

test('Get Started link goes to register', async ({ page }) => {
  await page.goto('/')
  // The marketing nav header has a "Get Started" link (href /auth/register).
  // The hero section also has "Get Started Free". Both link to /auth/register.
  const link = page.getByRole('link', { name: /get started/i }).first()
  await expect(link).toHaveAttribute('href', '/auth/register')
})

test('demo sites link is present', async ({ page }) => {
  await page.goto('/')
  // The marketing header nav contains a "Demo Sites" link pointing to /demos.
  await expect(page.getByRole('link', { name: /demo sites/i }).first()).toBeVisible()
})

test('capabilities panel lists the 4 platform capabilities', async ({ page }) => {
  await page.goto('/')
  const capabilities = [
    'Annual simulation',
    'Market qualification',
    'Country coverage',
    'Design system',
  ]

  for (const capability of capabilities) {
    await expect(page.getByText(new RegExp(`^${capability}`)).first()).toBeVisible()
  }
})
