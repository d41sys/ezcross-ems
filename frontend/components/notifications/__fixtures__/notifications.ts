import type { Notification } from '@/lib/api'

export function notificationsFixture(now = new Date()): Notification[] {
  const minutesAgo = (minutes: number) => new Date(+now - minutes * 60_000).toISOString()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, 12)
  return [
    {
      id: 501,
      user_id: 1,
      workspace_id: 1,
      type: 'simulation.completed',
      title: 'Simulation finished — Leidsche Rijn 2030',
      body: '8,760 h dispatch solved in 42 s. Self-consumption 71.4 %, peak grid import 1,120 kW.',
      metadata: { environment_id: 42, href: '/environments/42/simulations' },
      read: false,
      created_at: new Date(Math.max(+today, +now - 4 * 60_000)).toISOString(),
    },
    {
      id: 502,
      user_id: 1,
      workspace_id: 1,
      type: 'forecast.completed',
      title: 'Day-ahead PV forecast ready',
      body: 'LightGBM run #318 — MAPE 6.8 % on 24 h horizon for 1.2 MWp rooftop portfolio.',
      metadata: { experiment_id: 318, href: '/experiments/318/results' },
      read: false,
      created_at: minutesAgo(52),
    },
    {
      id: 503,
      user_id: 1,
      workspace_id: 2,
      type: 'optimization.failed',
      title: 'Optimization run failed — Hyllie heat pumps',
      body: 'MILP infeasible: 3.5 MW heat pump cluster cannot meet SE4 peak demand with current tariff caps.',
      metadata: { run_id: 77 },
      read: false,
      created_at: minutesAgo(180),
    },
    {
      id: 504,
      user_id: 1,
      workspace_id: 3,
      type: 'workspace.invite',
      title: 'Lotte Peeters joined Gent Oude Dokken',
      body: null,
      metadata: {},
      read: true,
      created_at: yesterday.toISOString(),
    },
    {
      id: 505,
      user_id: 1,
      workspace_id: 1,
      type: 'dataset.uploaded',
      title: 'Dataset imported: ENTSO-E NL day-ahead prices 2025',
      body: '8,760 rows · mean €84.20/MWh · max €412.00/MWh.',
      metadata: { dataset_id: 12 },
      read: true,
      created_at: minutesAgo(60 * 24 * 3),
    },
  ]
}

/** mockApi entries for `useNotifications` — order matters (specific before generic). */
export function notificationsApi(items: Notification[] = notificationsFixture()) {
  return {
    '/notifications/unread-count': { count: items.filter((n) => !n.read).length },
    '/notifications/mark-all-read': { status: 204, body: null },
    '/notifications': (url: string, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        const id = Number(url.split('/notifications/')[1])
        const target = items.find((n) => n.id === id)
        return target ? { ...target, read: true } : { status: 404, body: { detail: 'Not found' } }
      }
      return items
    },
  }
}
