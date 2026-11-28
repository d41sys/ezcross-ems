import { test, expect } from '@playwright/test'

test('agent question answering, service input extraction, and conversation restoration', async ({ page }) => {
  test.setTimeout(60000)

  // Track console errors to ensure no React 'same key' warnings occur
  const sameKeyErrors: string[] = []
  page.on('console', msg => {
    if (msg.type() === 'error' && msg.text().includes('same key')) {
      sameKeyErrors.push(msg.text())
    }
  })

  // 1. Login as demo user
  await page.goto('/auth/login')
  await page.getByLabel('Email', { exact: true }).fill('demo@digires.eu')
  await page.getByLabel('Password', { exact: true }).fill('demo1234')
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL(/\/dashboard/, { timeout: 15000 })

  // 2. Open the AI agent drawer
  await page.getByRole('button', { name: 'Open AI agent' }).click()
  const drawer = page.getByRole('dialog', { name: 'AI Agent' })
  await expect(drawer).toBeVisible({ timeout: 5000 })

  // 3. Send prompt to the agent
  const composerInput = page.getByLabel('Agent message input')
  await composerInput.fill('Compare MILP and rule-based dispatch for July')
  await composerInput.press('Enter')

  // 4. The Questions card appears
  const questionsCard = page.getByRole('region', { name: 'Questions' })
  await expect(questionsCard).toBeVisible({ timeout: 15000 })

  // 5. Answer 'optimisation' via the card (Enter -> Review -> Send answers)
  const answerInput = questionsCard.getByPlaceholder('Your answer')
  await expect(answerInput).toBeVisible()
  await answerInput.fill('optimisation')
  await answerInput.press('Enter')

  // Review tab should now be visible with the 'Send answers' button
  const sendAnswersButton = questionsCard.getByRole('button', { name: 'Send answers' })
  await expect(sendAnswersButton).toBeVisible()
  await sendAnswersButton.click()

  // 6. The user bubble shows only 'optimisation'
  const userTurns = drawer.locator('[data-role="user"]')
  await expect(userTurns).toHaveCount(2, { timeout: 15000 })
  const secondUserTurn = userTurns.nth(1)
  await expect(secondUserTurn).toHaveText('optimisation')
  await expect(secondUserTurn).not.toContainText('Should I run a forecasting or optimisation experiment?')

  // 7. The service input card shows Optimisation
  const serviceInputCard = drawer.getByRole('listitem', { name: 'service input' })
  await expect(serviceInputCard).toBeVisible({ timeout: 10000 })
  await expect(serviceInputCard).toContainText('Optimisation')

  // 8. No duplicate transcript rows (count assistant rows with the same text <= 1)
  const assistantTurns = drawer.locator('[data-role="assistant"]')
  const assistantCount = await assistantTurns.count()
  expect(assistantCount).toBeGreaterThan(0)
  const assistantTexts: string[] = []
  for (let i = 0; i < assistantCount; i++) {
    const text = (await assistantTurns.nth(i).innerText()).trim()
    assistantTexts.push(text)
  }
  const textFrequencies: Record<string, number> = {}
  for (const t of assistantTexts) {
    textFrequencies[t] = (textFrequencies[t] ?? 0) + 1
  }
  for (const [text, count] of Object.entries(textFrequencies)) {
    expect(count, `Duplicate assistant row found: "${text}"`).toBeLessThanOrEqual(1)
  }

  // 9. Reload, open Conversation history, select the conversation, cards are restored
  await page.reload()
  await expect(page).toHaveURL(/\/dashboard/)

  // Re-open drawer
  await page.getByRole('button', { name: 'Open AI agent' }).click()
  await expect(drawer).toBeVisible({ timeout: 5000 })

  // Open Conversation history
  await drawer.getByRole('button', { name: 'Conversation history' }).click()
  const historySection = drawer.getByRole('region', { name: 'Conversation history' })
  await expect(historySection).toBeVisible()

  // Select the most recent conversation in history
  const conversationItem = historySection.getByRole('listitem').first().getByRole('button')
  await conversationItem.click()

  // Verify cards are restored
  const restoredServiceCard = drawer.getByRole('listitem', { name: 'service input' })
  await expect(restoredServiceCard).toBeVisible({ timeout: 10000 })
  await expect(restoredServiceCard).toContainText('Optimisation')

  // 10. Verify no console errors with 'same key'
  expect(sameKeyErrors).toHaveLength(0)

  // 11. Cancel flow note:
  // In the live backend stack, proposing a plan requires confirmed inputs for `service`,
  // `algorithm_ids`, and `kpi_ids`. The Python agent chat turn only extracts `service`
  // via keyword fallback; `algorithm_ids` and `kpi_ids` are only extracted from LLM gateway
  // StructuredOutput events, and there is no REST endpoint to upsert inputs directly
  // without direct DB session access (see `backend/tests/integration/test_agent_run_cancel.py::_approved_run`,
  // which uses `upsert_input(db, ...)`).
  //
  // Because there is no API-only path to reach a proposed/approved plan without DB access,
  // end-to-end approve and run-cancellation cannot be driven against the live server via REST alone.
  // Full run cancellation is thoroughly covered in:
  // - Backend integration test: `backend/tests/integration/test_agent_run_cancel.py`
  // - Frontend Storybook interaction tests: `DrawerRunPolling`, `RunProgressCard`, etc.
})
