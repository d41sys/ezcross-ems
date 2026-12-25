import { toast } from '@/components/ui'

/** For a page that still works on its sample data when the user's environments could not be loaded. */
export function showEnvironmentsFailed() {
  toast.error('Your environments could not be loaded', {
    description: 'Only sample data can be chosen. Reload the page to try again.',
  })
}
