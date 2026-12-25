import type { AgentModel } from '@/lib/agent/frames'

const levels = [
  { id: 'low', name: 'Low', description: 'Fast responses with lighter reasoning' },
  { id: 'medium', name: 'Medium', description: 'Balances speed and reasoning depth for everyday tasks' },
  { id: 'high', name: 'High', description: 'Greater reasoning depth for complex problems' },
  { id: 'xhigh', name: 'Extra high', description: 'Extra high reasoning depth for complex problems' },
  { id: 'max', name: 'Max', description: 'Maximum reasoning depth for the hardest problems' },
]

/** What a host on Codex reports: more models than fit, and one without reasoning levels. */
export const codexModel: AgentModel = {
  id: 'gpt-6-sol',
  name: '6 Sol',
  provider: 'codex',
  level: 'medium',
  options: [
    { id: 'gpt-6-astra', name: '6 Astra', description: 'Our most capable and intuitive model.', levels },
    { id: 'gpt-6-sol', name: '6 Sol', description: 'Previous generation workhorse model for everyday work.', levels },
    { id: 'gpt-6-luna', name: '6 Luna', description: 'Fast and affordable model for easier tasks.', levels: [] },
    ...Array.from({ length: 9 }, (_, index) => ({
      id: `older-${index + 1}`,
      name: `Older ${index + 1}`,
      description: 'Legacy model.',
      levels,
    })),
  ],
}
