'use client'

import { type FormEvent, useState } from 'react'
import { useRouter } from 'next/navigation'
import { signIn } from 'next-auth/react'

import {
  Alert,
  Button,
  Form,
  Input,
  Link,
  Text,
} from '@/components/ui'
import { ApiError, registerUser } from '@/lib/api'
import { AuthShell } from '@/components/auth/auth-shell'

function getAuthErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { detail?: unknown }
    return typeof body.detail === 'string' ? body.detail : 'Registration failed. Please try again.'
  }
  return 'Unable to reach the registration service. Try again in a moment.'
}

export function RegisterForm() {
  const router = useRouter()
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)

  async function handleSubmit(_event: FormEvent<HTMLFormElement>) {
    setError('')
    setIsSubmitting(true)
    try {
      await registerUser({ name, email, password })
      const result = await signIn('credentials', { email, password, redirect: false })
      if (result?.error) {
        setError('Your account was created, but automatic sign-in failed. Try signing in directly.')
        return
      }
      router.push('/dashboard')
    } catch (submitError) {
      console.error('Registration failed', submitError)
      setError(getAuthErrorMessage(submitError))
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <AuthShell
      title="Create account"
      description="Start planning district flexibility."
      banner={error ? <Alert variant="danger" description={error} /> : undefined}
      footer={
        <Text size="sm" tone="soft" align="center">
          Already have an account?{' '}
          <Link href="/auth/login" size="sm">
            Sign in
          </Link>
        </Text>
      }
    >
      <Form onSubmit={handleSubmit} className="flex flex-col gap-4">
        <Input
          id="register-name"
          name="name"
          type="text"
          label="Full name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          required
          autoComplete="name"
        />

        <Input
          id="register-email"
          name="email"
          type="email"
          label="Email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          placeholder="you@example.com"
          required
          autoComplete="email"
        />

        <Input
          id="register-password"
          name="password"
          type="password"
          label="Password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          required
          autoComplete="new-password"
          hint="Must be at least 8 characters with letters and numbers."
        />

        <Button type="submit" size="lg" className="mt-2 w-full" loading={isSubmitting} disabled={isSubmitting}>
          {isSubmitting ? 'Creating account…' : 'Create account'}
        </Button>
      </Form>
    </AuthShell>
  )
}
