import { type Metadata } from 'next'
import { EnvironmentVisualizationClient } from '@/components/charts/environment-visualization-client'

interface IVisualizationPageProps {
  params: Promise<{ id: string }>
}

export const metadata: Metadata = {
  title: 'Visualization | DigiRES',
  description:
    'Visualise optimization experiment results and energy dispatch data for an environment.',
}

export default async function VisualizationPage({ params }: IVisualizationPageProps) {
  const { id } = await params

  return <EnvironmentVisualizationClient id={id} />
}
