import { test, expect } from '@playwright/test'

const BASE = 'http://localhost:3000'
const API = 'http://localhost:8000'

test.describe('Explanation Lab E2E flow', () => {
  test('dashboard shows scheduled runs and experiments', async ({ page }) => {
    // Login with demo credentials
    await page.goto(`${BASE}/auth/login`)
    await page.fill('input[type="email"]', 'demo@digires.eu')
    await page.fill('input[type="password"]', 'demo1234')
    await page.click('button[type="submit"]')
    await page.waitForURL('**/dashboard', { timeout: 10000 })

    // Verify dashboard loaded with greeting
    const heading = page.locator('h1').first()
    await expect(heading).toBeVisible()

    // Verify scheduled runs card is visible
    const scheduleSection = page.getByText('Scheduled runs')
    await expect(scheduleSection).toBeVisible()

    // Verify experiments card is visible
    const experimentSection = page.getByText('Experiments')
    await expect(experimentSection).toBeVisible()
  })

  test('schedule card shows result metrics and view button', async ({ page }) => {
    // Login
    await page.goto(`${BASE}/auth/login`)
    await page.fill('input[type="email"]', 'demo@digires.eu')
    await page.fill('input[type="password"]', 'demo1234')
    await page.click('button[type="submit"]')
    await page.waitForURL('**/dashboard', { timeout: 10000 })

    // Wait for schedule card to appear
    await expect(page.getByText('Daily TiDE Forecast')).toBeVisible({ timeout: 10000 })

    // Verify metric is shown (RMSE from the TiDE experiment)
    await expect(page.getByText('12.34')).toBeVisible()

    // Verify view button exists
    const viewBtn = page.getByRole('link', { name: /view result/i }).first()
    await expect(viewBtn).toBeVisible()
  })

  test('view button navigates to experiment results page', async ({ page }) => {
    // Login
    await page.goto(`${BASE}/auth/login`)
    await page.fill('input[type="email"]', 'demo@digires.eu')
    await page.fill('input[type="password"]', 'demo1234')
    await page.click('button[type="submit"]')
    await page.waitForURL('**/dashboard', { timeout: 10000 })

    // Click view on first schedule
    await expect(page.getByText('Daily TiDE Forecast')).toBeVisible({ timeout: 10000 })
    const viewBtn = page.getByRole('link', { name: /view result/i }).first()
    await viewBtn.click()

    // Should navigate to experiments results page
    await page.waitForURL(/\/experiments\/\d+\/results/, { timeout: 10000 })
  })

  test('schedules page shows all schedules with results', async ({ page }) => {
    // Login
    await page.goto(`${BASE}/auth/login`)
    await page.fill('input[type="email"]', 'demo@digires.eu')
    await page.fill('input[type="password"]', 'demo1234')
    await page.click('button[type="submit"]')
    await page.waitForURL('**/dashboard', { timeout: 10000 })

    // Navigate to schedules page
    await page.goto(`${BASE}/schedules`)

    // Verify schedule cards with real metrics appear
    await expect(page.getByText('Daily TiDE Forecast')).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Weekly Battery Optimisation')).toBeVisible()
    await expect(page.getByText('Monthly LSTM Backtest')).toBeVisible()

    // Verify success rate and metrics shown
    await expect(page.getByText('Completed').first()).toBeVisible()
  })

  test('experiment results page shows explanation lab tab', async ({ page }) => {
    // Login
    await page.goto(`${BASE}/auth/login`)
    await page.fill('input[type="email"]', 'demo@digires.eu')
    await page.fill('input[type="password"]', 'demo1234')
    await page.click('button[type="submit"]')
    await page.waitForURL('**/dashboard', { timeout: 10000 })

    // Navigate to schedules and click view on first schedule
    await page.goto(`${BASE}/schedules`)
    await expect(page.getByText('Daily TiDE Forecast')).toBeVisible({ timeout: 10000 })
    await page.getByRole('link', { name: /view result/i }).first().click()

    // Wait for results page
    await page.waitForURL(/\/experiments\/\d+\/results/, { timeout: 10000 })

    // Verify Result and Explanation Lab tabs exist
    await expect(page.getByRole('tab', { name: /Result/i })).toBeVisible()
    await expect(page.getByRole('tab', { name: /Explanation Lab/i })).toBeVisible()
  })

  test('switching to explanation lab shows explanation content', async ({ page }) => {
    // Login
    await page.goto(`${BASE}/auth/login`)
    await page.fill('input[type="email"]', 'demo@digires.eu')
    await page.fill('input[type="password"]', 'demo1234')
    await page.click('button[type="submit"]')
    await page.waitForURL('**/dashboard', { timeout: 10000 })

    // Navigate to schedules and click view
    await page.goto(`${BASE}/schedules`)
    await expect(page.getByText('Daily TiDE Forecast')).toBeVisible({ timeout: 10000 })
    await page.getByRole('link', { name: /view result/i }).first().click()
    await page.waitForURL(/\/experiments\/\d+\/results/, { timeout: 10000 })

    // Switch to Explanation Lab tab
    await page.getByRole('tab', { name: /Explanation Lab/i }).click()

    // Verify explanation lab content appears
    await expect(page.getByRole('region', { name: /Explanation Lab/i })).toBeVisible()
  })
})
