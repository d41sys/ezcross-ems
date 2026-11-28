import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Schedules | DigiRES',
  description:
    'Recurring experiment runs dispatched automatically by the Celery beat worker.',
}

export default function SchedulesLayout({ children }: { children: React.ReactNode }) {
  return children
}
