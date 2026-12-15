import { type Metadata } from 'next'

import { SystemAdequacyWorkbench } from '@/components/system-adequacy/system-adequacy-workbench'

export const metadata: Metadata = {
  title: 'System Adequacy Studio | DigiRES',
  description:
    'ENTSO-E ERAA ELCC portfolio synergy, multi-week Dunkelflaute LDES dispatch, IEC 61400 wind yield, and IEC 62351 pre-study meter telemetry integrity.',
}

export default function SystemAdequacyPage() {
  return <SystemAdequacyWorkbench />
}
