import { useRef, useState } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useFocusTrap, type UseFocusTrapOptions } from '@/hooks/use-focus-trap'

function flushAnimationFrames() {
  act(() => {
    vi.advanceTimersByTime(32)
  })
}

function pressTab(target: Element | Document = document.activeElement ?? document, shiftKey = false) {
  const event = new KeyboardEvent('keydown', {
    key: 'Tab',
    shiftKey,
    bubbles: true,
    cancelable: true,
  })
  target.dispatchEvent(event)
  return event
}

interface TestDialogProps {
  open: boolean
  options?: UseFocusTrapOptions
  children?: React.ReactNode
}

function TestDialog({ open, options, children }: TestDialogProps) {
  const trapRef = useFocusTrap<HTMLDivElement>(open, options)
  return (
    <div ref={trapRef} data-testid="dialog" role="dialog">
      {children}
    </div>
  )
}

describe('useFocusTrap', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  describe('initial focus', () => {
    it('focuses the first visible focusable element on open', () => {
      render(
        <TestDialog open={true}>
          <button hidden type="button">Hidden attr</button>
          <button style={{ display: 'none' }} type="button">Hidden style</button>
          <div aria-hidden="true">
            <button type="button">Aria hidden</button>
          </div>
          <button type="button">First visible</button>
          <input aria-label="Name" />
        </TestDialog>,
      )

      flushAnimationFrames()
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'First visible' }))
    })

    it('focuses the element specified via options.initialFocus ref', () => {
      function RefDialog() {
        const closeRef = useRef<HTMLButtonElement>(null)
        const trapRef = useFocusTrap<HTMLDivElement>(true, { initialFocus: closeRef })
        return (
          <div ref={trapRef}>
            <button type="button">First</button>
            <button ref={closeRef} type="button">Close</button>
          </div>
        )
      }

      render(<RefDialog />)
      flushAnimationFrames()
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))
    })

    it('focuses the element returned by options.initialFocus callback', () => {
      function CallbackDialog() {
        const inputRef = useRef<HTMLInputElement>(null)
        const trapRef = useFocusTrap<HTMLDivElement>(true, {
          initialFocus: () => inputRef.current,
        })
        return (
          <div ref={trapRef}>
            <button type="button">First</button>
            <input ref={inputRef} aria-label="Target input" />
          </div>
        )
      }

      render(<CallbackDialog />)
      flushAnimationFrames()
      expect(document.activeElement).toBe(screen.getByLabelText('Target input'))
    })
  })

  describe('Tab and Shift+Tab trapping across form controls', () => {
    it('wraps Tab from <input> at end and Shift+Tab from <input> at start', () => {
      render(
        <TestDialog open={true}>
          <input aria-label="First input" />
          <textarea aria-label="Notes" />
          <select aria-label="Category">
            <option value="a">A</option>
          </select>
          <input aria-label="Last input" />
        </TestDialog>,
      )

      const firstInput = screen.getByLabelText('First input')
      const lastInput = screen.getByLabelText('Last input')

      lastInput.focus()
      const forwardEvent = pressTab(lastInput, false)
      expect(forwardEvent.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(firstInput)

      const backwardEvent = pressTab(firstInput, true)
      expect(backwardEvent.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(lastInput)
    })

    it('traps Tab and Shift+Tab on <textarea> and <select> boundaries', () => {
      render(
        <TestDialog open={true}>
          <textarea aria-label="Description" />
          <select aria-label="Mode">
            <option value="1">One</option>
          </select>
        </TestDialog>,
      )

      const textarea = screen.getByLabelText('Description')
      const select = screen.getByLabelText('Mode')

      select.focus()
      const tabFromSelect = pressTab(select, false)
      expect(tabFromSelect.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(textarea)

      const shiftTabFromTextarea = pressTab(textarea, true)
      expect(shiftTabFromTextarea.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(select)
    })

    it('wraps Tab and Shift+Tab on <button> boundaries', () => {
      render(
        <TestDialog open={true}>
          <button type="button">Cancel</button>
          <button type="button">Save</button>
        </TestDialog>,
      )

      const cancel = screen.getByRole('button', { name: 'Cancel' })
      const save = screen.getByRole('button', { name: 'Save' })

      save.focus()
      const forward = pressTab(save, false)
      expect(forward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(cancel)

      const backward = pressTab(cancel, true)
      expect(backward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(save)
    })

    it('pulls focus back inside the container when activeElement is outside', () => {
      render(
        <>
          <button type="button">Outside trigger</button>
          <TestDialog open={true}>
            <button type="button">Inside first</button>
            <button type="button">Inside last</button>
          </TestDialog>
        </>,
      )

      const outside = screen.getByRole('button', { name: 'Outside trigger' })
      const first = screen.getByRole('button', { name: 'Inside first' })
      const last = screen.getByRole('button', { name: 'Inside last' })

      outside.focus()
      const forward = pressTab(outside, false)
      expect(forward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(first)

      outside.focus()
      const backward = pressTab(outside, true)
      expect(backward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(last)
    })

    it('skips hidden, inert, aria-hidden, display:none, and visibility:hidden elements', () => {
      render(
        <TestDialog open={true}>
          <button hidden type="button">Hidden</button>
          <div inert>
            <button type="button">Inert child</button>
          </div>
          <div aria-hidden="true">
            <button type="button">Aria-hidden child</button>
          </div>
          <button type="button">Visible first</button>
          <button type="button">Visible last</button>
          <button style={{ display: 'none' }} type="button">Display none</button>
          <button style={{ visibility: 'hidden' }} type="button">Visibility hidden</button>
          <div style={{ display: 'none' }}>
            <button type="button">Hidden ancestor child</button>
          </div>
        </TestDialog>,
      )

      const visibleFirst = screen.getByRole('button', { name: 'Visible first' })
      const visibleLast = screen.getByRole('button', { name: 'Visible last' })

      visibleLast.focus()
      pressTab(visibleLast, false)
      expect(document.activeElement).toBe(visibleFirst)

      pressTab(visibleFirst, true)
      expect(document.activeElement).toBe(visibleLast)
    })

    it('keeps focus trapped in a single-focusable-element container', () => {
      render(
        <TestDialog open={true}>
          <input aria-label="Only field" />
        </TestDialog>,
      )

      const onlyField = screen.getByLabelText('Only field')
      onlyField.focus()

      const forward = pressTab(onlyField, false)
      expect(forward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(onlyField)

      const backward = pressTab(onlyField, true)
      expect(backward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(onlyField)
    })

    it('prevents Tab escape cleanly when container has zero focusable elements', () => {
      render(
        <TestDialog open={true}>
          <p>Read-only notice</p>
        </TestDialog>,
      )

      flushAnimationFrames()
      const event = pressTab(document.body, false)
      expect(event.defaultPrevented).toBe(true)
    })

    it('wraps Shift+Tab to last focusable when the container itself is focused', () => {
      function FocusableContainerDialog() {
        const trapRef = useFocusTrap<HTMLDivElement>(true)
        return (
          <div ref={trapRef} tabIndex={-1} data-testid="focusable-dialog">
            <button type="button">First</button>
            <button type="button">Last</button>
          </div>
        )
      }

      render(<FocusableContainerDialog />)
      const dialog = screen.getByTestId('focusable-dialog')
      dialog.focus()
      expect(document.activeElement).toBe(dialog)

      const backward = pressTab(dialog, true)
      expect(backward.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Last' }))
    })

    it('does not intercept Tab when open is false', () => {
      render(
        <TestDialog open={false}>
          <button type="button">Only</button>
        </TestDialog>,
      )

      const btn = screen.getByRole('button', { name: 'Only' })
      btn.focus()
      const event = pressTab(btn, false)
      expect(event.defaultPrevented).toBe(false)
    })
  })

  describe('inline options stability', () => {
    it('does not steal focus on re-renders with a fresh inline options object', () => {
      function InlineOptionsDialog() {
        const [count, setCount] = useState(0)
        const closeRef = useRef<HTMLButtonElement>(null)
        // Fresh inline object on every render (mirrors experiment-wizard.tsx)
        const trapRef = useFocusTrap<HTMLDivElement>(true, { initialFocus: closeRef })
        return (
          <div ref={trapRef}>
            <button ref={closeRef} type="button">Close</button>
            <input aria-label="Search" />
            <button type="button" onClick={() => setCount(c => c + 1)}>
              Count {count}
            </button>
          </div>
        )
      }

      render(<InlineOptionsDialog />)
      flushAnimationFrames()
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))

      const searchInput = screen.getByLabelText('Search')
      searchInput.focus()
      expect(document.activeElement).toBe(searchInput)

      // Trigger re-render with a brand-new inline options object
      fireEvent.click(screen.getByRole('button', { name: 'Count 0' }))
      searchInput.focus()
      fireEvent.click(screen.getByRole('button', { name: 'Count 1' }))
      searchInput.focus()
      flushAnimationFrames()

      expect(document.activeElement).toBe(searchInput)
    })
  })

  describe('focus restoration', () => {
    it('restores focus to previous element when open transitions true -> false while mounted', () => {
      const { rerender } = render(
        <>
          <button type="button">Open modal</button>
          <TestDialog open={false}>
            <input aria-label="Dialog input" />
          </TestDialog>
        </>,
      )

      const trigger = screen.getByRole('button', { name: 'Open modal' })
      trigger.focus()
      expect(document.activeElement).toBe(trigger)

      rerender(
        <>
          <button type="button">Open modal</button>
          <TestDialog open={true}>
            <input aria-label="Dialog input" />
          </TestDialog>
        </>,
      )
      flushAnimationFrames()
      expect(document.activeElement).toBe(screen.getByLabelText('Dialog input'))

      rerender(
        <>
          <button type="button">Open modal</button>
          <TestDialog open={false}>
            <input aria-label="Dialog input" />
          </TestDialog>
        </>,
      )
      flushAnimationFrames()
      expect(document.activeElement).toBe(trigger)

      // Subsequent unmount while already closed must not double-restore focus
      const focusSpy = vi.spyOn(trigger, 'focus')
      rerender(<button type="button">Open modal</button>)
      flushAnimationFrames()
      expect(focusSpy).not.toHaveBeenCalled()
    })

    it('restores focus to previous element when dialog unmounts while open', () => {
      const trigger = document.createElement('button')
      trigger.textContent = 'External trigger'
      document.body.appendChild(trigger)
      trigger.focus()
      expect(document.activeElement).toBe(trigger)

      const { unmount } = render(
        <TestDialog open={true}>
          <button type="button">Confirm</button>
        </TestDialog>,
      )
      flushAnimationFrames()
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Confirm' }))

      unmount()
      flushAnimationFrames()
      expect(document.activeElement).toBe(trigger)

      trigger.remove()
    })

    it('cancels pending open rAF if closed before initial focus frame fires', () => {
      const { rerender } = render(
        <>
          <button type="button">Trigger</button>
          <TestDialog open={false}>
            <button type="button">Inside</button>
          </TestDialog>
        </>,
      )

      const trigger = screen.getByRole('button', { name: 'Trigger' })
      trigger.focus()

      rerender(
        <>
          <button type="button">Trigger</button>
          <TestDialog open={true}>
            <button type="button">Inside</button>
          </TestDialog>
        </>,
      )

      // Close before rAF fires
      rerender(
        <>
          <button type="button">Trigger</button>
          <TestDialog open={false}>
            <button type="button">Inside</button>
          </TestDialog>
        </>,
      )

      flushAnimationFrames()
      expect(document.activeElement).toBe(trigger)
    })

    it('handles a detached previous trigger (isConnected === false) safely', () => {
      const trigger = document.createElement('button')
      trigger.textContent = 'Ephemeral trigger'
      const focusSpy = vi.spyOn(trigger, 'focus')
      document.body.appendChild(trigger)
      trigger.focus()
      focusSpy.mockClear()

      const { unmount } = render(
        <TestDialog open={true}>
          <button type="button">Inside</button>
        </TestDialog>,
      )
      flushAnimationFrames()

      // Detach trigger before dialog closes
      trigger.remove()
      expect(trigger.isConnected).toBe(false)

      expect(() => {
        unmount()
        flushAnimationFrames()
      }).not.toThrow()
      expect(focusSpy).not.toHaveBeenCalled()
    })
  })
})
