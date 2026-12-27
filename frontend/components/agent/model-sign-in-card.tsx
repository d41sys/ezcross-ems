'use client'

import { useState } from 'react'
import { Button, Collapse, ProviderMark, Text } from '@/components/ui'
import type { ModelSignInState } from '@/lib/agent/generated/ezc-wire.js'

interface ModelSignInCardProps {
  /** `null` when the model needs no sign-in; the card then closes. */
  signIn: ModelSignInState | null
  onSignIn: () => void
}

/** Asks the user to sign in to the account the agent's model runs on. The sign-in page opens in their browser. */
export function ModelSignInCard({ signIn, onSignIn }: ModelSignInCardProps) {
  // The last request stays on screen while the card closes.
  const [shown, setShown] = useState(signIn)
  if (signIn && signIn !== shown) setShown(signIn)

  const pending = shown?.status === 'pending'
  return (
    <Collapse open={signIn !== null} lazy>
      {shown && (
        <div className="pb-2">
          <section
            data-slot="model-sign-in"
            aria-label={`${shown.account} sign-in`}
            className="flex flex-col gap-3 rounded-2xl border border-(--border-default) bg-(--surface-bg) p-[11px]"
          >
            <div className="flex flex-col gap-1 px-1 pt-0.5" aria-live="polite">
              <Text as="h3" variant="body" weight="medium">
                {pending ? 'Continue in your browser' : `Sign in with ${shown.account} to use the agent`}
              </Text>
              <Text as="p" variant="caption">
                {pending
                  ? 'Sign in on the page that opens. The first time it can take a minute, while Codex is downloaded.'
                  : `The agent runs on your ${shown.account} plan through Codex. Your login stays on this computer.`}
              </Text>
              {shown.error && !pending && (
                <Text as="p" variant="caption" tone="danger" role="alert" className="break-words">
                  {`Sign-in did not finish: ${shown.error}`}
                </Text>
              )}
            </div>
            <Button type="button" variant={pending ? 'secondary' : 'default'} className="w-full" onClick={onSignIn}>
              <ProviderMark provider="openai" />
              {pending ? 'Open the page again' : `Continue with ${shown.account}`}
            </Button>
          </section>
        </div>
      )}
    </Collapse>
  )
}
