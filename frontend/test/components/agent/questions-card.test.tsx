import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QuestionsCard } from '@/components/agent/questions-card'

const questions = ['Which month should the study cover?', 'Which site?', 'Battery size?']

describe('QuestionsCard', () => {
  it('lists what an approval will run with, and Allow answers it at once', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn(async () => {})
    const question =
      'Allow create_forecast_task? Arguments: {"name":"Load Eindhoven. Q1?","horizon_hours":40}. Reply "approve" to run it or "deny" to block it.'
    render(<QuestionsCard questions={[question]} onSubmit={onSubmit} />)

    expect(screen.getByText('Allow create forecast task?')).toBeInTheDocument()
    expect(screen.getByText('Load Eindhoven. Q1?')).toBeInTheDocument()
    expect(screen.getByText('horizon hours').nextElementSibling).toHaveTextContent('40')
    await user.click(screen.getByRole('button', { name: 'Allow create_forecast_task' }))
    expect(onSubmit).toHaveBeenCalledWith([{ question, answer: 'approve' }])
  })

  it('Enter steps through the tabs to Review and sends answered pairs in one call', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn(async () => {})
    render(<QuestionsCard questions={questions} onSubmit={onSubmit} />)

    await user.type(screen.getByRole('textbox', { name: questions[0] }), 'July{Enter}')
    expect(screen.getByRole('tab', { name: 'Q2' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('textbox', { name: questions[1] })).toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'Skip' }))
    await user.type(screen.getByRole('textbox', { name: questions[2] }), '200 kWh{Enter}')
    expect(screen.getByRole('tab', { name: 'Review' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('Skipped')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Send answers' }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(onSubmit).toHaveBeenCalledWith([
      { question: questions[0], answer: 'July' },
      { question: questions[2], answer: '200 kWh' },
    ])
    expect(await screen.findByText('2/3 answered')).toBeInTheDocument()
    expect(screen.queryByRole('tablist')).toBeNull()
  })

  it('Review rows jump back to edit; Back is hidden on Q1', async () => {
    const user = userEvent.setup()
    render(<QuestionsCard questions={questions} onSubmit={async () => {}} initialTab="review" initialAnswers={['July']} />)
    await user.click(screen.getByRole('button', { name: `Edit answer to: ${questions[0]}` }))
    expect(screen.getByRole('textbox', { name: questions[0] })).toHaveValue('July')
    expect(screen.queryByRole('button', { name: 'Back' })).toBeNull()
  })

  it('keeps the review on failure and Dismiss hides the card', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn(async () => {
      throw new Error('offline')
    })
    render(<QuestionsCard questions={questions} onSubmit={onSubmit} initialTab="review" />)

    expect(screen.getByRole('button', { name: 'Send answers' })).toBeDisabled()
    await user.click(screen.getByRole('tab', { name: 'Q2' }))
    await user.type(screen.getByRole('textbox', { name: questions[1] }), 'Uppsala{Enter}')
    await user.click(screen.getByRole('tab', { name: 'Review' }))
    await user.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(onSubmit).toHaveBeenCalledWith([{ question: questions[1], answer: 'Uppsala' }])
    expect(await screen.findByRole('alert')).toHaveTextContent(/could not be sent/)
    expect(screen.getByRole('tab', { name: 'Review' })).toHaveAttribute('aria-selected', 'true')

    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('region', { name: 'Questions' })).toBeNull()
  })
})
