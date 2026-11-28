// Adapted from oh-my-pi collab-web packages/collab-web/src/components/shell/Composer.tsx (MIT, © Mario Zechner / Stencil Labs)

/** The parts of a keydown the Enter-to-send decision reads. */
export interface EnterKeyInput {
  key: string
  shiftKey: boolean
  /** `nativeEvent.isComposing`. */
  isComposing: boolean
  /** `nativeEvent.keyCode`; 229 marks a keystroke the IME consumed. */
  keyCode: number
}

/**
 * Whether an Enter keydown should commit the composer. False while an IME
 * composition is active (Vietnamese Telex/VNI, CJK…) so Enter confirms the
 * composition instead. `composing` bridges WebKit, which fires the confirming
 * Enter keydown after `compositionend`, when `isComposing` is already false.
 */
export function shouldSubmitOnEnter(e: EnterKeyInput, composing: boolean): boolean {
  if (e.key !== 'Enter' || e.shiftKey) return false
  return !(e.isComposing || e.keyCode === 229 || composing)
}

/** A follow-up typed while the agent works; sent FIFO after `agent_end`. */
export interface QueuedMessage {
  id: number
  text: string
}

let nextQueuedId = 1

export function enqueueMessage(queue: readonly QueuedMessage[], text: string): QueuedMessage[] {
  const content = text.trim()
  if (!content) return [...queue]
  return [...queue, { id: nextQueuedId++, text: content }]
}

export function removeQueuedMessage(queue: readonly QueuedMessage[], id: number): QueuedMessage[] {
  return queue.filter(m => m.id !== id)
}

/** Splits off the oldest queued message; `next` is null when the queue is empty. */
export function dequeueMessage(queue: readonly QueuedMessage[]): { next: QueuedMessage | null; rest: QueuedMessage[] } {
  if (queue.length === 0) return { next: null, rest: [] }
  return { next: queue[0], rest: queue.slice(1) }
}
