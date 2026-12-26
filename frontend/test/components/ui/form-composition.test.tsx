import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FileUpload } from '@/components/ui/file-upload'
import { FormControl, FormItem, FormLabel } from '@/components/ui/form'
import { parseLocalDateString, toLocalDateString } from '@/components/ui/date-picker'
import { Input } from '@/components/ui/input'
import { Slider } from '@/components/ui/slider'

describe('Input with stepper', () => {
  it('uses DS button controls and respects min/max bounds', () => {
    const onChange = vi.fn()
    render(<Input type="number" stepper defaultValue={2} min={1} max={3} onValueChange={onChange} label="Peak export" unit="kW" />)

    const decrease = screen.getByRole('button', { name: /decrease/i })
    const increase = screen.getByRole('button', { name: /increase/i })

    expect(decrease).toHaveAttribute('data-slot', 'button')
    expect(increase).toHaveAttribute('data-slot', 'button')

    fireEvent.click(increase)
    fireEvent.click(increase)
    expect(onChange).toHaveBeenLastCalledWith(3)
  })
})

describe('Slider', () => {
  it('reports updated values', () => {
    const onChange = vi.fn()
    render(<Slider value={58} onChange={onChange} max={100} label="Capacity" showValue />)

    const slider = screen.getByRole('slider', { name: /capacity/i })
    slider.focus()
    fireEvent.keyDown(slider, { key: 'ArrowRight' })
    expect(onChange).toHaveBeenCalledWith(59)
  })
})

describe('FileUpload', () => {
  it('keeps file input internals inside the DS and forwards selected files', () => {
    const onSelect = vi.fn()
    render(<FileUpload variant="button" onSelect={onSelect}>Upload metadata</FileUpload>)

    const trigger = screen.getByRole('button', { name: /upload metadata/i })
    expect(trigger).toHaveAttribute('data-slot', 'button')

    const file = new File(['{}'], 'metadata.json', { type: 'application/json' })
    const input = document.querySelector('input[type="file"]') as HTMLInputElement

    fireEvent.change(input, { target: { files: [file] } })
    expect(onSelect).toHaveBeenCalledWith(file)
  })
})

describe('FormItem anatomy', () => {
  it('associates FormLabel with the control without manual ids', () => {
    render(
      <FormItem>
        <FormLabel>Year</FormLabel>
        <FormControl>
          <Input type="number" />
        </FormControl>
      </FormItem>,
    )
    expect(screen.getByLabelText('Year')).toHaveAttribute('type', 'number')
  })

  it('adopts the control id when the child sets its own', () => {
    render(
      <FormItem>
        <FormLabel>Battery capacity</FormLabel>
        <FormControl>
          <Input id="battery-capacity" />
        </FormControl>
      </FormItem>,
    )
    expect(screen.getByLabelText('Battery capacity')).toHaveAttribute('id', 'battery-capacity')
  })
})

describe('local date strings', () => {
  it('round-trips a picked calendar day without a UTC shift', () => {
    const picked = new Date(2026, 8, 25) // local midnight, 25 Sep
    expect(toLocalDateString(picked)).toBe('2026-09-25')
    expect(parseLocalDateString('2026-09-25')?.getDate()).toBe(25)
    expect(parseLocalDateString('not-a-date')).toBeUndefined()
  })
})
