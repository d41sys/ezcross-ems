import type { MockApi } from '../../../.storybook/harness'
import { storybookSession } from '../../../.storybook/harness'

/** next-auth client endpoints hit by `signIn('credentials', { redirect: false })`. */
const nextAuthBase: MockApi = {
  '/api/auth/providers': {
    credentials: {
      id: 'credentials',
      name: 'Credentials',
      type: 'credentials',
      signinUrl: 'http://localhost:6006/api/auth/signin/credentials',
      callbackUrl: 'http://localhost:6006/api/auth/callback/credentials',
    },
  },
  '/api/auth/csrf': { csrfToken: 'storybook-csrf-token' },
  '/api/auth/session': storybookSession,
}

/** Credentials rejected: next-auth answers with an `?error=` redirect URL. */
export const signInRejectedApi: MockApi = {
  ...nextAuthBase,
  '/api/auth/callback/credentials': {
    status: 401,
    body: { url: 'http://localhost:6006/auth/login?error=CredentialsSignin' },
  },
}

/** Credentials accepted. */
export const signInAcceptedApi: MockApi = {
  ...nextAuthBase,
  '/api/auth/callback/credentials': { url: 'http://localhost:6006/dashboard' },
}
