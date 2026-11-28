import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { LetterFx } from './letter-fx'
import { Text } from './text'

const meta: Meta<typeof LetterFx> = {
  title: 'Effects/LetterFx',
  component: LetterFx,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof LetterFx>

export const HoverScramble: Story = {
  render: () => (
    <div className="p-8 max-w-md">
      <div className="p-6 rounded-lg border border-(--border-subtle) bg-(--surface-canvas)">
        <Text as="span" variant="eyebrow" className="block mb-2">Hover to decrypt</Text>
        <Text as="h3" variant="heading" weight="bold" mono tone="default" className="cursor-pointer select-none">
          <LetterFx trigger="hover" speed="medium">
            DISTRICT-FLEX-OPTIMIZER
          </LetterFx>
        </Text>
      </div>
    </div>
  ),
}

export const InstantReveal: Story = {
  render: () => (
    <div className="p-8 max-w-md">
      <div className="p-6 rounded-lg border border-(--border-subtle) bg-(--surface-canvas)">
        <Text as="span" variant="eyebrow" className="block mb-2">Autonomous convergence</Text>
        <Text as="h4" variant="subheading" weight="bold" mono tone="brand">
          <LetterFx trigger="instant" speed="fast">
            MILP_SOLVE_OK: 14.2s
          </LetterFx>
        </Text>
      </div>
    </div>
  ),
}
