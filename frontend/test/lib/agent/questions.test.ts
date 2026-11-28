import { describe, expect, it } from 'vitest'
import { formatAnswers, formatAnswersOnly } from '@/lib/agent/questions'

const pairs = [
  { question: 'Which month?', answer: ' July ' },
  { question: 'Which site?', answer: '' },
  { question: 'Battery size?', answer: '200 kWh' },
]

describe('formatAnswers', () => {
  it('keeps each answer next to its question and drops empty answers', () => {
    expect(formatAnswers(pairs)).toBe('Q: Which month?\nA: July\n\nQ: Battery size?\nA: 200 kWh')
  })

  it('returns an empty string when nothing is answered', () => {
    expect(formatAnswers([{ question: 'Which month?', answer: '  ' }])).toBe('')
  })
})

describe('formatAnswersOnly', () => {
  it('sends only the answers, one per line, in question order', () => {
    expect(formatAnswersOnly(pairs)).toBe('July\n200 kWh')
  })

  it('never echoes the question text', () => {
    expect(formatAnswersOnly([{ question: 'Run forecasting or optimisation?', answer: 'optimisation' }])).toBe('optimisation')
  })
})
