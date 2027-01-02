import NextAuth, { CredentialsSignin } from 'next-auth'
import Credentials from 'next-auth/providers/credentials'
import { buildApiUrl, getServerApiBaseUrl } from '@/lib/api-url'

const BACKEND_URL = getServerApiBaseUrl()
const USE_SECURE_COOKIES = process.env.NODE_ENV === 'production'
const SESSION_COOKIE_NAME = `${USE_SECURE_COOKIES ? '__Secure-' : ''}digires.authjs.session-token`

/** Sign-in failed for a reason other than the credentials. The login form reads `code`. */
class SignInProblem extends CredentialsSignin {
  constructor(code: 'rate_limited' | 'unavailable') {
    super()
    this.code = code
  }
}

/** The backend counts sign-ins per client, and only this server sees the client's address. */
function clientAddressHeader(request: Request): Record<string, string> {
  const address = request.headers.get('x-forwarded-for')
  return address ? { 'X-Forwarded-For': address } : {}
}

export const { auth, handlers, signIn, signOut } = NextAuth({
  useSecureCookies: USE_SECURE_COOKIES,
  cookies: {
    sessionToken: {
      name: SESSION_COOKIE_NAME,
    },
  },
  providers: [
    Credentials({
      credentials: {
        email: { label: 'Email', type: 'email' },
        password: { label: 'Password', type: 'password' },
      },
      async authorize(credentials, request) {
        const client = clientAddressHeader(request)
        try {
          const res = await fetch(buildApiUrl('/auth/login', BACKEND_URL), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...client },
            body: JSON.stringify({
              email: credentials.email,
              password: credentials.password,
            }),
          })
          // 422: not a valid email address, so no account has it either.
          if (res.status === 401 || res.status === 422) return null
          if (res.status === 429) throw new SignInProblem('rate_limited')
          if (!res.ok) throw new SignInProblem('unavailable')
          const { access_token } = (await res.json()) as { access_token: string }

          const meRes = await fetch(buildApiUrl('/auth/me', BACKEND_URL), {
            headers: { Authorization: `Bearer ${access_token}`, ...client },
          })
          if (!meRes.ok) throw new SignInProblem('unavailable')
          const user = (await meRes.json()) as {
            id: number
            email: string
            name: string
            role: string
          }

          return {
            id: String(user.id),
            email: user.email,
            name: user.name,
            role: user.role,
            accessToken: access_token,
          }
        } catch (error) {
          if (error instanceof SignInProblem) throw error
          throw new SignInProblem('unavailable')
        }
      },
    }),
  ],
  callbacks: {
    jwt({ token, user }) {
      if (user) {
        token.accessToken = (user as { accessToken: string }).accessToken
        token.role = (user as { role: string }).role
      }
      // The backend token expires before Auth.js's cookie. Do not keep a signed-in
      // session that can only receive 401s. FastAPI still verifies the signature.
      try {
        const { exp } = JSON.parse(
          Buffer.from(token.accessToken.split('.')[1], 'base64url').toString('utf8'),
        ) as { exp?: number }
        if (typeof exp !== 'number' || !Number.isFinite(exp) || exp * 1000 <= Date.now()) return null
      } catch {
        return null
      }
      return token
    },
    session({ session, token }) {
      // Auth.js keeps the id in the token only; the environment tabs need it to tell accounts apart.
      if (token.sub) session.user.id = token.sub
      session.user.accessToken = token.accessToken as string
      session.user.role = token.role as string
      return session
    },
  },
  pages: {
    signIn: '/auth/login',
  },
  session: { strategy: 'jwt' },
})
