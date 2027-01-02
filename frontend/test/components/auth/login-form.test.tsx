import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'

const pushMock = vi.fn()
const signInMock = vi.fn()

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('next-auth/react', () => ({ signIn: (...args: unknown[]) => signInMock(...args) }))

import { LoginForm } from '@/components/auth/login-form'

describe('LoginForm', () => {
  beforeEach(() => {
    pushMock.mockReset()
    signInMock.mockReset()
  })

  it('renders accessible fields with demo credentials prefilled', () => {
    render(<LoginForm />)
    const email = screen.getByLabelText('Email')
    const password = screen.getByLabelText('Password')
    expect(email).toHaveValue('demo@digires.eu')
    expect(email).toHaveAttribute('autocomplete', 'email')
    expect(password).toHaveAttribute('autocomplete', 'current-password')
    expect(screen.getByText('demo@digires.eu')).toBeInTheDocument()
    expect(screen.getByText('demo1234')).toBeInTheDocument()
  })

  it('announces invalid credentials with role alert', async () => {
    signInMock.mockResolvedValue({ error: 'CredentialsSignin' })
    render(<LoginForm />)
    fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }))
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/don't match an account/i)
    })
  })

  it.each([
    ['rate_limited', /too many sign-in attempts/i],
    ['unavailable', /unable to reach the sign-in service/i],
  ])('does not blame the password when sign-in fails as %s', async (code, message) => {
    signInMock.mockResolvedValue({ error: 'CredentialsSignin', code })
    render(<LoginForm />)
    fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(message)
    expect(alert).not.toHaveTextContent(/password/i)
  })

  it('navigates to dashboard on successful sign in', async () => {
    signInMock.mockResolvedValue({ ok: true })
    render(<LoginForm />)
    fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }))
    await waitFor(() => {
      expect(pushMock).toHaveBeenCalledWith('/dashboard')
    })
  })

  it('does not render social provider buttons', () => {
    render(<LoginForm />)
    expect(screen.queryByRole('button', { name: /apple|google|meta/i })).not.toBeInTheDocument()
  })
})
