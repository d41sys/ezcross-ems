import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Decorator } from '@storybook/nextjs-vite'
import { SessionProvider } from 'next-auth/react'
import type { Session } from 'next-auth'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ThemeProvider, useTheme } from 'next-themes'
import { useGlobals } from 'storybook/preview-api'
import { DesignSystemProvider } from '../components/providers/design-system-provider'
import { TooltipProvider } from '../components/ui/tooltip'
import { Toaster } from '../components/ui/sonner'
import '../lib/echarts-theme'

/**
 * Storybook app harness.
 *
 * Feature components render inside the same provider stack as the app
 * (session, theme, design-system settings, tooltips, react-query) and talk to
 * a stubbed `fetch`. Stories supply API fixtures through
 * `parameters.mockApi`: keys are URL substrings (first match wins), values are
 * JSON payloads, `{ status, body }` objects, functions of the request URL, or
 * `MOCK_PENDING` (the request never settles → loading state).
 * `parameters.apiPending: true` holds every API request open.
 * Unmatched requests resolve 503 so components show their real error state
 * instead of silently hitting a backend.
 */

export const MOCK_PENDING = Symbol('storybook-mock-pending')

type MockApiValue =
  | unknown
  | typeof MOCK_PENDING
  | { status: number; body: unknown }
  | ((url: string, init?: RequestInit) => unknown)

export type MockApi = Record<string, MockApiValue>

export const storybookSession: Session = {
  user: { id: '1', name: 'Demo Planner', email: 'demo@digires.eu', accessToken: 'storybook-token', role: 'admin' },
  expires: '2099-01-01T00:00:00.000Z',
}
function isStatusPayload(value: unknown): value is { status: number; body: unknown } {
  return typeof value === 'object' && value !== null && 'status' in value && 'body' in value
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function installFetchMock(mockApi: MockApi = {}, { pending = false } = {}): () => void {
  const realFetch = globalThis.fetch
  const mockFetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    // Let Storybook/Vite assets and fonts through untouched.
    if (url.startsWith('/') && !url.startsWith('/api')) return realFetch(input, init)
    if (/\.(css|js|mjs|woff2?|ttf|png|svg|jpg|webp|json|glb|gltf|bin|hdr|ktx2)(\?|$)/.test(url) && !url.includes('/api/')) {
      return realFetch(input, init)
    }
    if (pending) return new Promise<Response>(() => {})
    const key = Object.keys(mockApi).find(pattern => url.includes(pattern))
    if (key === undefined) {
      return jsonResponse(503, { detail: `Storybook: no fixture for ${url}` })
    }
    const entry = mockApi[key]
    const value = typeof entry === 'function' ? (entry as (u: string, i?: RequestInit) => unknown)(url, init) : entry
    if (value === MOCK_PENDING) return new Promise<Response>(() => {})
    if (isStatusPayload(value)) return jsonResponse(value.status, value.body)
    return jsonResponse(200, value)
  }
  // Bun's `typeof fetch` adds `preconnect`; the browser global has no such member.
  globalThis.fetch = mockFetch as unknown as typeof fetch
  return () => {
    globalThis.fetch = realFetch
  }
}

function QueryHarness({ children }: { children: ReactNode }) {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } }),
  )
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

/**
 * The toolbar global forces the theme, so in-story theme switches (ThemeToggle, the app's
 * shortcut) would be ignored. Mirror next-themes' own (unforced) value back into the global:
 * a switch inside the story becomes a toolbar change, and a toolbar change resets the value.
 */
function ThemeGlobalsBridge({ onChange }: { onChange: (theme: string) => void }) {
  const { theme, forcedTheme, setTheme } = useTheme()
  const lastForced = useRef(forcedTheme)
  const ready = useRef(false)
  useEffect(() => {
    if (!forcedTheme) return
    if (!ready.current || forcedTheme !== lastForced.current) {
      lastForced.current = forcedTheme
      if (theme !== forcedTheme) setTheme(forcedTheme)
      else ready.current = true
      return
    }
    if ((theme === 'light' || theme === 'dark') && theme !== forcedTheme) onChange(theme)
  }, [theme, forcedTheme, setTheme, onChange])
  return null
}

export const withAppProviders: Decorator = (Story, context) => {
  const theme = (context.globals.theme as string | undefined) ?? 'dark'
  // eslint-disable-next-line react-hooks/rules-of-hooks -- Storybook preview hook; valid inside decorators.
  const [, updateGlobals] = useGlobals()
  // `parameters.session: null` renders the signed-out state; omitting it uses the demo session.
  const session =
    'session' in context.parameters ? (context.parameters.session as Session | null) : storybookSession
  return (
    <ThemeProvider attribute="class" forcedTheme={theme} enableSystem={false} disableTransitionOnChange>
      <ThemeGlobalsBridge onChange={(next) => updateGlobals({ theme: next })} />
      <SessionProvider session={session} refetchOnWindowFocus={false} refetchInterval={0}>
        <QueryHarness>
          <DesignSystemProvider>
            <TooltipProvider delayDuration={200}>
              <Story />
              <Toaster />
            </TooltipProvider>
          </DesignSystemProvider>
        </QueryHarness>
      </SessionProvider>
    </ThemeProvider>
  )
}
