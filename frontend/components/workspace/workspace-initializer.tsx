'use client'

import { useEffect } from 'react'
import { useSession } from 'next-auth/react'
import { useWorkspaceStore } from '@/stores/workspace-store'
import { getWorkspaces } from '@/lib/api'

export function WorkspaceInitializer() {
  const { data: session } = useSession()
  const { setWorkspaces, setActiveWorkspace, activeWorkspaceId } = useWorkspaceStore()

  useEffect(() => {
    const token = session?.user?.accessToken
    if (!token) return

    getWorkspaces(token)
      .then((workspaces) => {
        setWorkspaces(workspaces)
        // Auto-select first workspace if none selected or stored ID is stale
        const storedIdValid = workspaces.some((w) => w.id === activeWorkspaceId)
        if ((!activeWorkspaceId || !storedIdValid) && workspaces.length > 0) {
          setActiveWorkspace(workspaces[0].id)
        }
      })
      .catch(console.error)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.user?.accessToken])

  return null
}
