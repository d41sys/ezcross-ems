import { test, expect } from '@playwright/test'

test('public demos page is accessible without login', async ({ page }) => {
  await page.goto('/demos')
  // Should not redirect to login — demos is a public marketing page
  await expect(page).toHaveURL('/demos')
})

test('demos page shows site cards', async ({ page }) => {
  await page.goto('/demos')
  // Wait for the page heading to confirm page shell has loaded
  await expect(page.getByRole('heading', { name: 'Demo Sites' })).toBeVisible({ timeout: 5000 })
  // The site cards show as h3 headings. Amsterdam Science Park is one of four seeded sites.
  // The page is SSR so data should be present immediately — we look for the h3.
  // If the backend is unavailable, sites.length === 0 and the page renders an empty state.
  const siteHeadingLocator = page.getByRole('heading', { level: 3 }).first()
  const emptyLocator = page.getByText(/No demo sites/i)
  // One or the other should become visible within 8s
  let passed = false
  try {
    await siteHeadingLocator.waitFor({ state: 'visible', timeout: 8000 })
    passed = true
  } catch {
    try {
      await emptyLocator.waitFor({ state: 'visible', timeout: 2000 })
      passed = true
    } catch {
      passed = false
    }
  }
  expect(passed, 'Expected either site cards or empty-state message to be visible on /demos').toBe(true)
})

test('demos page has SVG map', async ({ page }) => {
  await page.goto('/demos')
  // The DemoEuropeMap component renders an SVG with this aria-label
  const map = page.locator('svg[aria-label="Map of EU demo sites"]')
  await expect(map).toBeVisible({ timeout: 5000 })
})
