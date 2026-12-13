import type { Metadata } from 'next'

import { ConformalCalibrationWorkbench } from '@/components/conformal-calibration/conformal-calibration-workbench'

export const metadata: Metadata = {
  title: 'Conformal Calibration | DigiRES EMS',
  description:
    'Online drift-adaptive conformal intervals (ACI / EnbPI), probabilistic UQ scoring, and coherent hierarchical forecast reconciliation.',
}

export default function ConformalCalibrationPage() {
  return <ConformalCalibrationWorkbench />
}
