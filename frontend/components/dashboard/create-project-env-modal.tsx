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
      <DialogContent
        size="md"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <Layers className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">New environment</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted) text-pretty">
              A low-voltage grid for energy communities, buildings and assets.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 px-5 py-4">
          <Form id="create-env-form" onSubmit={handleSubmit} className="gap-4">
            <Input
              label="Name"
              aria-label="Environment name"
              aria-required="true"
              value={name}
              onChange={(e) => { setName(e.target.value); if (nameError) setNameError('') }}
              error={nameError || undefined}
              placeholder="e.g. Eindhoven North"
              autoComplete="off"
              autoFocus
              maxLength={200}
              className="h-8 rounded-[7px] text-xs"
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
              className="resize-none rounded-[7px] text-xs"
            />
            {submitError ? <Alert variant="danger" size="compact" description={submitError} /> : null}
          </Form>
        </DialogBody>

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={loading} className="h-8 rounded-[7px] px-3 text-xs">
            Cancel
          </Button>
          <Button type="submit" form="create-env-form" size="sm" loading={loading} className="h-8 gap-1.5 rounded-[7px] px-3.5 text-xs [&_svg]:size-3.5">
            {loading ? null : <Plus aria-hidden="true" />}
            Create environment
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
