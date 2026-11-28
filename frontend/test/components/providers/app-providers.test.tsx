import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const sessionProviderSpy = vi.fn(({ children }: { children: ReactNode }) => <div data-testid="session-provider">{children}</div>)

vi.mock('next-auth/react', () => ({
  SessionProvider: (props: { children: ReactNode }) => sessionProviderSpy(props),
}))

import { Providers } from '@/components/providers'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui'

describe('Providers', () => {
  beforeEach(() => {
    const store = new Map<string, string>()
    Object.defineProperty(window, 'localStorage', {
      value: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => store.set(key, value),
        removeItem: (key: string) => store.delete(key),
      },
      configurable: true,
    })
  })

  it('does not mount SessionProvider at the app root', () => {
    render(
      <Providers>
        <div>App content</div>
      </Providers>,
    )

    expect(sessionProviderSpy).not.toHaveBeenCalled()
    expect(screen.queryByTestId('session-provider')).toBeNull()
  })

  it('provides tooltip context globally', () => {
    render(
      <Providers>
        <Tooltip>
          <TooltipTrigger asChild>
            <button type="button">Trigger</button>
          </TooltipTrigger>
          <TooltipContent>Tooltip copy</TooltipContent>
        </Tooltip>
      </Providers>,
    )

    expect(screen.getByRole('button', { name: 'Trigger' })).toBeInTheDocument()
  })
})
