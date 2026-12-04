'use client'

import { Plus } from '@/components/ui/solar-icons'
import { Button, Text } from '@/components/ui'

interface CreateLecButtonProps {
  onCreateLec: () => void
}

export function CreateLecButton({ onCreateLec }: CreateLecButtonProps) {
  return (
    <div className="pointer-events-auto fixed right-4 z-30" style={{ top: '140px' }}>
      <Button
        size="sm"
        onClick={onCreateLec}
        className="rounded-full shadow-float"
        aria-label="Create energy community"
      >
        <Plus className="h-4 w-4" />
        <Text as="span" size="sm" className="ml-1.5">Add LEC</Text>
      </Button>
    </div>
  )
}
