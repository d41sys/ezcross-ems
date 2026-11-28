import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from '@/components/ui/card'

describe('Card (settings section anatomy)', () => {
  it('renders consistent settings section anatomy', () => {
    render(
      <Card role="region" aria-label="Profile">
        <CardHeader action={<button type="button">Save</button>}>
          <CardTitle>Profile</CardTitle>
          <CardDescription>Account identity and contact details</CardDescription>
        </CardHeader>
        <CardContent>
          <label htmlFor="name">Name</label>
          <input id="name" />
        </CardContent>
      </Card>,
    )

    expect(screen.getByRole('region', { name: 'Profile' })).toBeInTheDocument()
    expect(screen.getByText('Account identity and contact details')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument()
    expect(screen.getByLabelText('Name')).toBeInTheDocument()
  })
})
