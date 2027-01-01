'use client'

import { useState } from 'react'
import { useRouter } from 'next/navigation'
import {
  Alert,
  Button,
  CopyWorkbenchIcon,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Form,
  Input,
} from '@/components/ui'
import { copyEnvironment } from '@/lib/api'

const NAME_LIMIT = 200

interface CopyEnvironmentDialogProps {
  environment: { id: number; name: string }
  token: string
  /** Saves what the page still holds; the copy is made from what the server has. */
  beforeCopy?: () => Promise<void>
  onClose: () => void
}

/** Names a copy of an environment, makes it and opens it. */
export function CopyEnvironmentDialog({ environment, token, beforeCopy, onClose }: CopyEnvironmentDialogProps) {
  const router = useRouter()
  const [name, setName] = useState(`Copy of ${environment.name}`.slice(0, NAME_LIMIT))
  const [error, setError] = useState('')
  const [copying, setCopying] = useState(false)
  const trimmed = name.trim()

  async function handleSubmit() {
    if (!trimmed || copying) return
    setError('')
    setCopying(true)
    try {
      await beforeCopy?.()
      const copy = await copyEnvironment(token, environment.id, trimmed)
      router.push(`/environments/${copy.id}`)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The copy could not be made. Try again.')
      setCopying(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !copying && onClose()}>
      <DialogContent size="sm">
        <DialogHeader icon={<CopyWorkbenchIcon />}>
          <DialogTitle>Make a copy</DialogTitle>
          <DialogDescription className="text-pretty">
            Change the copy as you like. The original stays as it is.
          </DialogDescription>
        </DialogHeader>

        <DialogBody>
          <Form id="copy-env-form" onSubmit={() => void handleSubmit()} className="gap-4">
            <Input
              label="Name of the copy"
              hint="Copies the site, its parameters, files and run settings. Experiments, scenarios, results, alerts and schedules stay with the original."
              inputSize="sm"
              value={name}
              onChange={(event) => setName(event.target.value)}
              onFocus={(event) => event.target.select()}
              autoComplete="off"
              autoFocus
              required
              maxLength={NAME_LIMIT}
            />
            {error ? <Alert variant="danger" size="compact" description={error} /> : null}
          </Form>
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={copying}>
            Cancel
          </Button>
          <Button type="submit" form="copy-env-form" size="sm" disabled={!trimmed} loading={copying}>
            {copying ? null : <CopyWorkbenchIcon aria-hidden="true" />}
            Make a copy
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
