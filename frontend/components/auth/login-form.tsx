'use client'

import { type FormEvent, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { signIn } from 'next-auth/react'

import {
  Alert,
  Button,
  Form,
  Input,
  Link,
  Text,
} from '@/components/ui'
import { AuthShell } from '@/components/auth/auth-shell'

const DEMO_EMAIL = 'demo@digires.eu'
const DEMO_PASSWORD = 'demo1234'

const UNAVAILABLE = 'Unable to reach the sign-in service. Try again in a moment.'

function signInErrorMessage(code: string | undefined): string {
  if (code === 'rate_limited') return 'Too many sign-in attempts. Wait a minute and try again.'
  if (code === 'unavailable') return UNAVAILABLE
  return "That email and password don't match an account. Check both and try again."
}

export function LoginForm() {
  const router = useRouter()
  const searchParams = useSearchParams()
  // HARDCODED demo credentials — DO NOT REMOVE (see AGENTS.md)
  const [email, setEmail] = useState(DEMO_EMAIL)
  const [password, setPassword] = useState(DEMO_PASSWORD)
  const [error, setError] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)

  async function handleSubmit(_event: FormEvent<HTMLFormElement>) {
    setError('')
    setIsSubmitting(true)
    try {
      const result = await signIn('credentials', { email, password, redirect: false })
      if (result?.error) {
        setError(signInErrorMessage(result.code))
        return
      }
      router.push('/dashboard')
    } catch (submitError) {
      console.error('Login failed', submitError)
      setError(UNAVAILABLE)
    } finally {
      setIsSubmitting(false)
    }
  }

  const callbackError = searchParams?.get('error')
  const visibleError =
    error || (callbackError ? 'Authentication failed before it reached us. Try signing in again.' : '')

  return (
    <AuthShell
      title="Welcome back"
      description="Sign in to continue to your workspace"
      banner={
        visibleError ? (
          <div id="login-error">
            <Alert variant="danger" description={visibleError} />
          </div>
        ) : undefined
      }
      aside={
        <div className="text-center">
          <Text size="xs" tone="muted">
            Demo:{' '}
            <Text as="span" size="xs" weight="medium" tone="default" mono>
              {DEMO_EMAIL}
            </Text>
            <Text as="span" size="xs" tone="muted" aria-hidden="true">
              {' / '}
            </Text>
            <Text as="span" size="xs" weight="medium" tone="default" mono>
              {DEMO_PASSWORD}
            </Text>
          </Text>
        </div>
      }
      footer={
        <Text size="sm" tone="soft" align="center">
          New to DigiRES?{' '}
          <Link href="/auth/register" size="sm">
            Sign up
          </Link>
        </Text>
      }
    >
      <Form onSubmit={handleSubmit} className="flex flex-col gap-4">
        <Input
          id="field-email"
          name="email"
          type="email"
          label="Email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          placeholder="demo@digires.eu"
          required
          aria-required="true"
          aria-invalid={Boolean(visibleError)}
          aria-describedby={visibleError ? 'login-error' : undefined}
          autoComplete="email"
        />

        <Input
          id="password"
          name="password"
          type="password"
          label="Password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          required
          aria-required="true"
          aria-invalid={Boolean(visibleError)}
          aria-describedby={visibleError ? 'login-error' : undefined}
          autoComplete="current-password"
        />

        <Button type="submit" size="lg" className="mt-2 w-full" loading={isSubmitting} disabled={isSubmitting}>
          {isSubmitting ? 'Signing in…' : 'Sign in'}
        </Button>
      </Form>
    </AuthShell>
  )
}
