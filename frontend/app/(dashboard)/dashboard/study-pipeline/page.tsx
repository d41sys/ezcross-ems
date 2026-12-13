import { type Metadata } from 'next'
import { StudyPipelineWorkbench } from '@/components/study-pipeline/study-pipeline-workbench'

export const metadata: Metadata = {
  title: 'Study Pipeline | DigiRES',
  description:
    'End-to-end district energy study workflow orchestrator with dual site validation, baseline-delta dispatch, 7-pillar MCDA portfolio scorecard, and HMAC-SHA256 replay verification.',
}

export default function StudyPipelinePage() {
  return <StudyPipelineWorkbench />
}
