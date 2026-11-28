import { Suspense } from 'react'

import { Spinner, Stack } from '@/components/ui'
import { LoginForm } from '@/components/auth/login-form'

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <Stack align="center" justify="center" className="min-h-[20rem]">
          <Spinner size="m" aria-label="Loading sign-in" />
        </Stack>
      }
    >
      <LoginForm />
    </Suspense>
  )
}
