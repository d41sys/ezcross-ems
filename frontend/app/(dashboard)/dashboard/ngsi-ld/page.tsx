import { Suspense } from 'react'
import { type Metadata } from 'next'

import { NgsiLdLoading } from '@/components/ngsi-ld/ngsi-ld-loading'
import { NgsiLdWorkbench } from '@/components/ngsi-ld/ngsi-ld-workbench'

export const metadata: Metadata = {
  title: 'NGSI-LD Interoperability | DigiRES',
  description:
    'Export, validate, import, and query ETSI GS CIM 009 NGSI-LD v1.8 digital twins and IoE Context Brokers.',
}

export default function NgsiLdPage() {
  return (
    <Suspense fallback={<NgsiLdLoading />}>
      <NgsiLdWorkbench />
    </Suspense>
  )
}
