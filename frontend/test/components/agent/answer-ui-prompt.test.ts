import { expect, it } from 'vitest'
import { answerLibrary, answerPromptOptions } from '@/components/agent/answer-ui/library'

// The agent server cannot import React components, so it reads this file. After a change of the library:
// pnpm exec vitest run --project unit answer-ui-prompt -u
it('the agent is told about the components the chat can draw', async () => {
  await expect(`${answerLibrary.prompt(answerPromptOptions)}\n`).toMatchFileSnapshot(
    '../../../../harness/packages/ezc-server/src/answer-ui.md',
  )
})
