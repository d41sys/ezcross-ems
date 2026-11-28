/** What the host offers for one `ask_user` question besides free text. */
export interface QuestionChoices {
  options: readonly { label: string; description?: string }[]
  /** Zero-based index of the option the model recommends. */
  recommended?: number
  /** Pre-flight `confirm` issues the user is asked to accept (options are then Accept / Don't accept). */
  confirmIssues?: readonly { id: string; message: string }[]
}

/** One open question and the user's reply to it. */
export interface QuestionAnswer {
  question: string
  answer: string
}

/**
 * Formats answered questions as one message that keeps each answer next to its
 * question: `Q: …` / `A: …` blocks separated by a blank line. Pairs with an
 * empty answer are omitted. Sources talking to a model use this.
 */
export function formatAnswers(pairs: readonly QuestionAnswer[]): string {
  return answered(pairs)
    .map(p => `Q: ${p.question.trim()}\nA: ${p.answer}`)
    .join('\n\n')
}

/** Answers only, one per line in question order; pairs with an empty answer are omitted. */
export function formatAnswersOnly(pairs: readonly QuestionAnswer[]): string {
  return answered(pairs)
    .map(p => p.answer)
    .join('\n')
}

function answered(pairs: readonly QuestionAnswer[]): QuestionAnswer[] {
  return pairs.map(p => ({ question: p.question, answer: p.answer.trim() })).filter(p => p.answer.length > 0)
}
