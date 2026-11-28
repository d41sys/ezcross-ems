import type { ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { userEvent, within } from 'storybook/test'
import { Alert, Button, Form, Input, Link, Text } from '@/components/ui'
import { AuthShell } from './auth-shell'
import { LoginForm } from './login-form'
import { RegisterForm } from './register-form'
import { signInAcceptedApi, signInRejectedApi } from './__fixtures__/next-auth'

const registeredUser = { id: 118, email: 'sanne@energiecooperatie-utrecht.nl', name: 'Sanne de Vries' }

/* ── AuthShell sample content (password reset screen) ── */

function ResetForm() {
  return (
    <Form className="flex flex-col gap-4" onSubmit={(event) => event.preventDefault()}>
      <Input id="reset-email" type="email" label="Email" defaultValue="planner@stadsverwarming-malmo.se" />
      <Button type="submit" size="lg" className="w-full">
        Send reset link
      </Button>
    </Form>
  )
}

function ResetShell({ banner, aside }: { banner?: ReactNode; aside?: ReactNode }) {
  return (
    <AuthShell
      title="Reset password"
      description="We will email a reset link to the address on your DigiRES account."
      banner={banner}
      aside={aside}
      footer={
        <Text size="sm" tone="soft" align="center">
          Remembered it?{' '}
          <Link href="/auth/login" size="sm">
            Sign in
          </Link>
        </Text>
      }
    >
      <ResetForm />
    </AuthShell>
  )
}

/* ── Page scaffolding ── */

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">{title}</Text>
        <Text size="sm" tone="soft">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function Tile({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Text variant="eyebrow" tone="muted">
        {label}
      </Text>
      <div className="flex justify-center rounded-lg border border-(--border-default) bg-(--surface-canvas) p-6">
        {children}
      </div>
    </div>
  )
}

function OverviewPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-12 p-6 md:p-10">
      <div className="flex flex-col gap-2">
        <Text variant="eyebrow" tone="brand">
          Features / Auth
        </Text>
        <Text as="h1" variant="display">
          Sign-in &amp; account screens
        </Text>
        <Text tone="soft" className="max-w-[70ch]">
          Login and registration forms share one AuthShell card: brand mark, title, optional error banner,
          form, optional aside and a cross-link footer.
        </Text>
      </div>

      <Section
        title="01 / Forms"
        description="Login is prefilled with the demo credentials (demo@digires.eu / demo1234); register starts empty."
      >
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Tile label="Login">
            <LoginForm />
          </Tile>
          <Tile label="Register">
            <RegisterForm />
          </Tile>
        </div>
      </Section>

      <Section
        title="02 / AuthShell"
        description="The shared card around every auth screen, shown with a password-reset form: plain, with an error banner, and with an aside hint."
      >
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
          <Tile label="Default">
            <ResetShell />
          </Tile>
          <Tile label="Error banner">
            <ResetShell banner={<Alert variant="danger" description="No DigiRES account uses that email address." />} />
          </Tile>
          <Tile label="With aside">
            <ResetShell
              aside={
                <div className="rounded-md border border-(--border-default) px-3 py-2 text-center">
                  <Text size="xs" tone="muted">
                    Reset links expire after{' '}
                    <Text as="span" size="xs" weight="medium" tone="default" mono>
                      30 min
                    </Text>
                    .
                  </Text>
                </div>
              }
            />
          </Tile>
        </div>
      </Section>
    </div>
  )
}

/** Single-screen frame for the interactive and full-width stories. */
function Screen({ children }: { children: ReactNode }) {
  return <div className="flex min-h-[640px] w-full items-center justify-center p-4">{children}</div>
}

async function fillRegistration(canvasElement: HTMLElement) {
  const canvas = within(canvasElement)
  await userEvent.type(canvas.getByLabelText('Full name'), 'Sanne de Vries')
  await userEvent.type(canvas.getByLabelText('Email'), 'sanne@energiecooperatie-utrecht.nl')
  await userEvent.type(canvas.getByLabelText('Password'), 'kwh-flex-2026')
  await userEvent.click(canvas.getByRole('button', { name: /create account/i }))
}

const meta: Meta = {
  title: 'Features/Auth',
  parameters: {
    layout: 'fullscreen',
    session: null,
    nextjs: { appDirectory: true, navigation: { pathname: '/auth/login' } },
    mockApi: { '/api/v1/auth/register': registeredUser, ...signInAcceptedApi },
  },
}

export default meta
type Story = StoryObj

export const Overview: Story = {
  render: () => <OverviewPage />,
}

/** Overview pinned to the light theme. */
export const Light: Story = {
  globals: { theme: 'light' },
  render: () => <OverviewPage />,
}

/** Overview pinned to the dark theme. */
export const Dark: Story = {
  globals: { theme: 'dark' },
  render: () => <OverviewPage />,
}

/** Login card at mobile width. */
export const Mobile: Story = {
  globals: { viewport: { value: 'mobile2', isRotated: false } },
  render: () => (
    <Screen>
      <LoginForm />
    </Screen>
  ),
}

/** Login: callback error forwarded by next-auth via `?error=`. */
export const LoginCallbackError: Story = {
  parameters: {
    nextjs: {
      appDirectory: true,
      navigation: { pathname: '/auth/login', query: { error: 'CredentialsSignin' } },
    },
  },
  render: () => (
    <Screen>
      <LoginForm />
    </Screen>
  ),
}

/** Login: wrong password, the credentials provider rejects the sign-in. */
export const LoginInvalidCredentials: Story = {
  parameters: { mockApi: signInRejectedApi },
  render: () => (
    <Screen>
      <LoginForm />
    </Screen>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const password = canvasElement.querySelector<HTMLInputElement>('#password')
    if (password) {
      await userEvent.clear(password)
      await userEvent.type(password, 'wrong-password')
    }
    await userEvent.click(canvas.getByRole('button', { name: /sign in/i }))
    await canvas.findByText(/don't match an account/i)
  },
}

/** Register: backend rejects the email, its `detail` is shown in the banner. */
export const RegisterEmailTaken: Story = {
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/auth/register' } },
    mockApi: {
      '/api/v1/auth/register': { status: 409, body: { detail: 'An account with this email already exists.' } },
    },
  },
  render: () => (
    <Screen>
      <RegisterForm />
    </Screen>
  ),
  play: async ({ canvasElement }) => {
    await fillRegistration(canvasElement)
    await within(canvasElement).findByText(/already exists/i)
  },
}

/** Register: account created, but the follow-up credentials sign-in fails. */
export const RegisterAutoSignInFailed: Story = {
  parameters: {
    nextjs: { appDirectory: true, navigation: { pathname: '/auth/register' } },
    mockApi: { '/api/v1/auth/register': registeredUser, ...signInRejectedApi },
  },
  render: () => (
    <Screen>
      <RegisterForm />
    </Screen>
  ),
  play: async ({ canvasElement }) => {
    await fillRegistration(canvasElement)
    await within(canvasElement).findByText(/automatic sign-in failed/i)
  },
}
