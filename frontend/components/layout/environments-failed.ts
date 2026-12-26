import { toast } from '@/components/ui'

/** For a page that still works on its sample data when the user's own records could not be loaded. */
export function showOnlySamples(records: 'environments' | 'experiments' | 'simulations') {
  toast.error(`Your ${records} could not be loaded`, {
    description: 'Only sample data can be chosen. Reload the page to try again.',
  })
}

export const showEnvironmentsFailed = () => showOnlySamples('environments')
