import { redirect } from 'next/navigation'

// proxy.ts sends signed-out visitors from /dashboard to /auth/login.
export default function RootPage() {
  redirect('/dashboard')
}
