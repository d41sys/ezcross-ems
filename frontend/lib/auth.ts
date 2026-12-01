import NextAuth from 'next-auth'
import Credentials from 'next-auth/providers/credentials'
import { buildApiUrl, getServerApiBaseUrl } from '@/lib/api-url'

const BACKEND_URL = getServerApiBaseUrl()
const USE_SECURE_COOKIES = process.env.NODE_ENV === 'production'
const SESSION_COOKIE_NAME = `${USE_SECURE_COOKIES ? '__Secure-' : ''}digires.authjs.session-token`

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
      async authorize(credentials) {
        try {
          const res = await fetch(buildApiUrl('/auth/login', BACKEND_URL), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              email: credentials.email,
              password: credentials.password,
            }),
          })
          if (!res.ok) return null
          const { access_token } = (await res.json()) as { access_token: string }

          const meRes = await fetch(buildApiUrl('/auth/me', BACKEND_URL), {
            headers: { Authorization: `Bearer ${access_token}` },
          })
          if (!meRes.ok) return null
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
        } catch {
          return null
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
