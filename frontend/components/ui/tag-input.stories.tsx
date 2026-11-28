import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { TagInput } from './tag-input'

const meta: Meta<typeof TagInput> = {
  title: 'Components/TagInput',
  component: TagInput,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof TagInput>

export const Default: Story = {
  render: () => {
    const [tags, setTags] = useState(['pv-rooftop-150kw', 'bess-lithium-200kwh', 'cop-3.8'])
    return (
      <div className="w-96 p-4">
        <TagInput
          value={tags}
          onChange={setTags}
          label="Simulation Scenario Tags"
          placeholder="Add energy asset tag…"
        />
      </div>
    )
  },
}

export const MaxTagsLimit: Story = {
  render: () => {
    const [tags, setTags] = useState(['market-dam', 'tariff-nl', 'co2-optimized'])
    return (
      <div className="w-96 p-4">
        <TagInput
          value={tags}
          onChange={setTags}
          maxTags={4}
          label="Market Service Tags (Max 4)"
          placeholder="Add tag…"
        />
      </div>
    )
  },
}

export const WithSuggestionsAndHint: Story = {
  render: () => {
    const [tags, setTags] = useState(['nl-epex'])
    return (
      <div className="w-96 p-4">
        <TagInput
          value={tags}
          onChange={setTags}
          label="Dataset tags"
          hint="Press Enter or comma to add. Duplicates are highlighted."
          suggestions={['15-min', 'smart-meter', 'pv', 'heat-pump', 'nl-epex']}
        />
      </div>
    )
  },
}

export const Invalid: Story = {
  render: () => {
    const [tags, setTags] = useState<string[]>([])
    return (
      <div className="w-96 p-4">
        <TagInput value={tags} onChange={setTags} label="Required tags" error="Add at least one tag to publish the scenario." />
      </div>
    )
  },
}
