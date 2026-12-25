import { test, expect } from '@playwright/test'

test('protected /dashboard redirects to login', async ({ page }) => {
  await page.goto('/dashboard')
  await expect(page).toHaveURL(/\/auth\/login/)
})

test('login with valid credentials redirects to dashboard', async ({ page }) => {
  // Register a fresh user first so we don't depend on any pre-seeded demo user
  const email = `e2e-login-${Date.now()}@test.digires.eu`
  const password = 'LoginTest123!'

  await page.goto('/auth/register')
  await page.getByLabel(/full name/i).fill('E2E Login Test')
  await page.getByLabel(/email/i).fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /create account/i }).click()
  // After registration, should land on dashboard
  await expect(page).toHaveURL(/\/dashboard/, { timeout: 15000 })

  // Now sign out and log back in
  // Navigate directly to login page and log in with credentials
  await page.goto('/auth/login')
  await page.getByLabel(/email/i).fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL(/\/dashboard/, { timeout: 10000 })
})

test('login with invalid credentials shows error', async ({ page }) => {
  await page.goto('/auth/login')
  await page.getByLabel(/email/i).fill('wrong@example.com')
  await page.getByLabel('Password', { exact: true }).fill('wrongpassword')
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page.getByText(/don.t match an account/i)).toBeVisible({ timeout: 5000 })
})
