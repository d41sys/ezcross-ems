'use client'

import { useState } from 'react'
import { Gauge } from '@/components/ui/solar-icons'
import { ApiError, apiFetch, type Asset } from '@/lib/api'
import { formatNumber } from '@/lib/formatters'
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'

interface Props {
  token: string
  environmentId: number
  existingAssets?: Asset[]
}

interface SizingRecommendation {
  asset_type: string
  recommended_capacity_kw: number
  unit: string
  rationale: string
}

interface SizingResponse {
  environment_id: number
  recommendations: SizingRecommendation[]
}

const ASSET_TYPE_LABELS: Record<string, string> = {
  SOLAR_PV: 'Solar PV',
  BATTERY: 'Battery',
  EV_CHARGER: 'EV charger',
  HEAT_PUMP: 'Heat pump',
  CHP: 'CHP',
  BOILER: 'Boiler',
  SOLAR_THERMAL: 'Solar thermal',
}

/** The API's `detail` when it is readable text, otherwise a generic message. */
function sizingErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    const detail = (err.body as { detail?: unknown } | null)?.detail
    if (typeof detail === 'string' && detail) return detail
    return `The sizing service responded with ${err.status}.`
  }
  return 'The sizing service could not be reached. Try again in a moment.'
}

export function SizingRecommendations({ token, environmentId, existingAssets = [] }: Props) {
  const [recommendations, setRecommendations] = useState<SizingRecommendation[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const existingTypes = new Set<string>(existingAssets.map((a) => a.asset_type))

  const fetchRecommendations = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await apiFetch<SizingResponse>(
        `/environments/${environmentId}/sizing/recommend`,
        { method: 'POST', token },
      )
      setRecommendations(data.recommendations)
    } catch (err) {
      setError(sizingErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Stack as="section" aria-labelledby="sizing-recommendations-title" gap={4}>
      <Stack direction="row" align="start" justify="between" gap={4} wrap>
        <Stack gap={1} className="min-w-0">
          <Text as="h2" variant="heading" leading="snug" id="sizing-recommendations-title">
            Sizing recommendations
          </Text>
          <Text size="sm" tone="soft" leading="relaxed">
            Suggested capacities from this environment&rsquo;s building demand.
          </Text>
        </Stack>
        <Button size="sm" onClick={fetchRecommendations} loading={loading}>
          {loading ? 'Analyzing…' : 'Get sizing recommendations'}
        </Button>
      </Stack>

      {error && (
        <Alert variant="danger" size="compact" title="Couldn’t get sizing recommendations" description={error} />
      )}

      {recommendations.length > 0 ? (
        <Table framed>
          <TableHeader>
            <TableRow>
              <TableHead>Asset type</TableHead>
              <TableHead numeric>Capacity</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Rationale</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {recommendations.map((rec) => (
              <TableRow key={rec.asset_type}>
                <TableCell>
                  <Text size="sm" weight="medium">
                    {ASSET_TYPE_LABELS[rec.asset_type] ?? rec.asset_type}
                  </Text>
                </TableCell>
                <TableCell numeric>
                  {formatNumber(rec.recommended_capacity_kw)}{' '}
                  <Text as="span" size="xs" tone="muted" mono>
                    {rec.unit}
                  </Text>
                </TableCell>
                <TableCell>
                  {existingTypes.has(rec.asset_type) ? (
                    <Badge variant="success" size="sm" dot>Covered</Badge>
                  ) : (
                    <Badge variant="warning" size="sm" dot>Missing</Badge>
                  )}
                </TableCell>
                <TableCell wrap>
                  <Text size="sm" tone="soft" leading="relaxed">
                    {rec.rationale}
                  </Text>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : (
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<Gauge />}
          title="No recommendations yet"
          description="Run the analysis to size PV, storage, heat pumps and EV charging for this environment."
        />
      )}
    </Stack>
  )
}
