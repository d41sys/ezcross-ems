'use client'

import { useState, type FormEvent } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Layers, Plus } from '@/components/ui/solar-icons'
import { apiFetch, ApiError, type Environment } from '@/lib/api'
import {
  Alert,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Form,
  Input,
  Textarea,
} from '@/components/ui'

export interface CreateProjectEnvModalProps {
  onClose: () => void
  token?: string
}

/** Dialog for creating a new (LEC grid) environment: name, optional description, submit error. */
export function CreateProjectEnvModal({ onClose, token: tokenProp }: CreateProjectEnvModalProps) {
  const router = useRouter()
  const { data: session } = useSession()
  const token = tokenProp ?? session?.user?.accessToken ?? ''

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [nameError, setNameError] = useState('')
  const [submitError, setSubmitError] = useState('')
  const [loading, setLoading] = useState(false)

  function validate(): boolean {
    const trimmed = name.trim()
    if (!trimmed) { setNameError('Name is required.'); return false }
    if (trimmed.length < 2) { setNameError('Name must be at least 2 characters.'); return false }
    if (trimmed.length > 200) { setNameError('Name must be 200 characters or fewer.'); return false }
    setNameError('')
    return true
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!validate()) return
    setSubmitError('')
    setLoading(true)
    try {
      const env = await apiFetch<Environment>('/environments', {
        method: 'POST',
        token,
        body: JSON.stringify({
          name: name.trim(),
          description: description.trim() || null,
          environment_type: 'LEC',
          country: 'NL',
        }),
      })
      router.push(`/environments/${env.id}`)
    } catch (err: unknown) {
      let msg = 'An unexpected error occurred. Please try again.'
      if (err instanceof ApiError) {
        const detail =
          typeof err.body === 'object' && err.body !== null && 'detail' in err.body
            ? String((err.body as Record<string, unknown>).detail)
            : JSON.stringify(err.body)
        msg = `Error ${err.status}: ${detail}`
      } else if (err instanceof Error) {
        msg = err.message
      }
      setSubmitError(msg)
      setLoading(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !loading) onClose() }}>
      <DialogContent size="md">
        <DialogHeader icon={<Layers />}>
          <DialogTitle>New environment</DialogTitle>
          <DialogDescription className="text-pretty">
            A low-voltage grid for energy communities, buildings and assets.
          </DialogDescription>
        </DialogHeader>

        <DialogBody>
          <Form id="create-env-form" onSubmit={handleSubmit} className="gap-4">
            <Input
              label="Name"
              aria-label="Environment name"
              aria-required="true"
              inputSize="sm"
              value={name}
              onChange={(e) => { setName(e.target.value); if (nameError) setNameError('') }}
              error={nameError || undefined}
              placeholder="e.g. Eindhoven North"
              autoComplete="off"
              autoFocus
              maxLength={200}
            />
            <Textarea
              label="Description"
              aria-label="Environment description"
              hint="Optional. Scope, location or goals of the study."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="e.g. 320 households with rooftop PV and a community battery"
              rows={3}
              maxLength={2000}
              className="resize-none text-xs"
            />
            {submitError ? <Alert variant="danger" size="compact" description={submitError} /> : null}
          </Form>
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={loading}>
            Cancel
          </Button>
          <Button type="submit" form="create-env-form" size="sm" loading={loading}>
            {loading ? null : <Plus aria-hidden="true" />}
            Create environment
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
