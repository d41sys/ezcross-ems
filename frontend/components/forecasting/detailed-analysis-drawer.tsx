'use client'

import type { ReactNode } from 'react'
import { Activity, BarChart2, CalendarDays, Clock, Grid3x3, Layers, Sigma, Waves } from '@/components/ui/solar-icons'
import {
  Badge,
  BarList,
  CardStat,
  EmptyState,
  Separator,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { formatDate, formatNumber, formatPercent } from '@/lib/formatters'
import type { EDAAnalysis, EDAProfile } from '@/lib/api/forecast-tasks'
import { AcfChart, HistogramChart, HourlyProfileChart, WeeklyHeatmap } from './profile-analysis-charts'

interface DetailedAnalysisDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  profile: EDAProfile | null
  targetColumn?: string | null
  /** Unit of the target values (kW, EUR/MWh …). */
  unit?: string
}

function DrawerSection({
  icon,
  title,
  why,
  aside,
  children,
}: {
  icon: ReactNode
  title: string
  /** One line on what the section tells you for forecasting. */
  why?: ReactNode
  aside?: ReactNode
  children: ReactNode
}) {
  return (
    <Stack as="section" gap={3}>
      <Stack gap={1}>
        <Stack direction="row" align="center" justify="between" gap={2}>
          <Stack direction="row" align="center" gap={2} className="text-(--text-muted) [&_svg]:size-3.5">
            {icon}
            <Text variant="eyebrow">{title}</Text>
          </Stack>
          {aside}
        </Stack>
        {why && (
          <Text size="xs" tone="muted" leading="relaxed">
            {why}
          </Text>
        )}
      </Stack>
      {children}
    </Stack>
  )
}

const value = (v: number, unit: string) => (
  <Text as="span" className="tabular-nums">
    {formatNumber(v, Math.abs(v) >= 100 ? 0 : 2)}
    <Text as="span" size="xs" tone="muted">
      {' '}
      {unit}
    </Text>
  </Text>
)

/** Hour with the highest / lowest weekday mean, and how far weekends sit from weekdays. */
function dailyShape(rows: EDAAnalysis['hourly_profile']) {
  const weekday = rows.filter((r) => r.weekday_mean != null)
  if (weekday.length === 0) return null
  const peak = weekday.reduce((a, b) => ((b.weekday_mean ?? 0) > (a.weekday_mean ?? 0) ? b : a))
  const low = weekday.reduce((a, b) => ((b.weekday_mean ?? 0) < (a.weekday_mean ?? 0) ? b : a))
  const mean = (key: 'weekday_mean' | 'weekend_mean') => {
    const vals = rows.map((r) => r[key]).filter((v): v is number => v != null)
    return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null
  }
  const wd = mean('weekday_mean')
  const we = mean('weekend_mean')
  const weekendShift = wd && we != null && wd !== 0 ? ((we - wd) / Math.abs(wd)) * 100 : null
  return { peak: peak.hour, low: low.hour, weekendShift }
}

/** Timestamp as written in the data (the profile tags naive times as UTC; converting would shift them). */
const wallClock = (iso: string) => iso.slice(0, 16).replace('T', ' ')

const hour = (h: number) => `${String(h).padStart(2, '0')}:00`

/**
 * Forecasting EDA of the historical target: coverage, summary statistics and distribution, the average
 * day and weekly rhythm, autocorrelation (which lags carry signal), data quality with the longest gaps
 * and the outliers, and linear association with the other numeric columns.
 */
export function DetailedAnalysisDrawer({ open, onOpenChange, profile, targetColumn, unit = 'kW' }: DetailedAnalysisDrawerProps) {
  if (!profile) return null

  const q = profile.quality
  const target = targetColumn || profile.target_column || 'target'
  const analysis = profile.analysis ?? null
  const qualityRows: { check: string; value: string; clean: boolean; flagged: string }[] = [
    {
      check: 'Missing values',
      value: `${formatNumber(q.missing_values)} (${formatPercent(profile.missing_percentage, 1)})`,
      clean: q.missing_values === 0,
      flagged: 'Review',
    },
    { check: 'Duplicate timestamps', value: formatNumber(q.duplicates), clean: q.duplicates === 0, flagged: 'Review' },
    { check: 'Irregular time gaps', value: formatNumber(q.gaps), clean: q.gaps === 0, flagged: 'Review' },
    { check: 'Outliers (IQR 1.5×)', value: formatNumber(q.outliers), clean: q.outliers === 0, flagged: 'Tolerated' },
  ]
  const acfAt = (lag: number) => analysis?.acf.find((p) => Math.abs(p.lag_hours - lag) < 0.01)?.value ?? null
  const cycles = [
    { cycle: 'Daily 24h cycle', r: acfAt(24), detected: profile.daily_seasonality },
    { cycle: 'Weekly 7d cycle', r: acfAt(168), detected: profile.weekly_seasonality },
  ]
  const shape = analysis ? dailyShape(analysis.hourly_profile) : null

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-4xl">
        <SheetHeader className="gap-1.5 space-y-0 border-b border-(--border-subtle) p-6 pr-14 text-left">
          <SheetTitle>Detailed data analysis</SheetTitle>
          <SheetDescription>
            What the history of{' '}
            <Text as="span" mono tone="default">
              {target}
            </Text>{' '}
            says before a model is trained: scale, rhythm, memory and quality.
          </SheetDescription>
        </SheetHeader>

        <Stack gap={8} className="min-h-0 flex-1 overflow-y-auto p-6">
          <DrawerSection icon={<Layers />} title="Dataset overview">
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <CardStat label="Resolution" value={profile.resolution} />
              <CardStat label="Duration" value={profile.duration} />
              <CardStat label="Total rows" value={formatNumber(profile.row_count)} />
              <CardStat label="Series" value={formatNumber(profile.series_count)} />
            </div>
            {profile.time_coverage.start && profile.time_coverage.end && (
              <Text size="xs" tone="soft">
                Coverage{' '}
                <Text as="span" tone="default" className="tabular-nums">
                  {formatDate(profile.time_coverage.start)} – {formatDate(profile.time_coverage.end)}
                </Text>{' '}
                ·{' '}
                <Text as="span" tone="default" className="tabular-nums">
                  {formatNumber(profile.time_coverage.span_hours)} h
                </Text>
              </Text>
            )}
          </DrawerSection>

          {analysis && (
            <>
              <Separator />
              <DrawerSection
                icon={<Sigma />}
                title="Summary statistics"
                why="Scale and skew of the target. A long right tail favours MAE over RMSE; many exact zeros make percentage errors unstable."
              >
                <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                  <CardStat label="Mean" value={value(analysis.summary.mean, unit)} />
                  <CardStat label="Median" value={value(analysis.summary.p50, unit)} />
                  <CardStat label="Std dev" value={value(analysis.summary.std, unit)} />
                  <CardStat label="Zero values" value={formatPercent(analysis.summary.zero_share * 100, 1)} />
                  <CardStat label="Min" value={value(analysis.summary.min, unit)} />
                  <CardStat label="P5" value={value(analysis.summary.p05, unit)} />
                  <CardStat label="P95" value={value(analysis.summary.p95, unit)} />
                  <CardStat label="Max" value={value(analysis.summary.max, unit)} />
                </div>
                {analysis.summary.negative_count > 0 && (
                  <Text size="xs" tone="soft">
                    <Text as="span" tone="default" className="tabular-nums">{formatNumber(analysis.summary.negative_count)}</Text> negative values
                    (export or net metering).
                  </Text>
                )}
              </DrawerSection>

              <Separator />
              <DrawerSection
                icon={<BarChart2 />}
                title="Distribution"
                why="How often each level occurs; the highlighted bin holds the median. Two humps usually mean two operating regimes (e.g. occupied vs closed)."
              >
                <HistogramChart histogram={analysis.histogram} median={analysis.summary.p50} unit={unit} />
              </DrawerSection>

              <Separator />
              <DrawerSection
                icon={<Clock />}
                title="Average day"
                why="Mean per hour on weekdays and weekends, with the P10–P90 spread of all days. A tight band is easy to forecast; a wide one needs covariates."
                aside={
                  shape ? (
                    <Text size="xs" tone="soft">
                      Peak <Text as="span" tone="default" className="tabular-nums">{hour(shape.peak)}</Text> · low{' '}
                      <Text as="span" tone="default" className="tabular-nums">{hour(shape.low)}</Text>
                      {shape.weekendShift != null && (
                        <>
                          {' '}· weekend{' '}
                          <Text as="span" tone="default" className="tabular-nums">
                            {shape.weekendShift >= 0 ? '+' : ''}
                            {formatPercent(shape.weekendShift, 0)}
                          </Text>
                        </>
                      )}
                    </Text>
                  ) : null
                }
              >
                <HourlyProfileChart rows={analysis.hourly_profile} unit={unit} />
              </DrawerSection>

              <Separator />
              <DrawerSection
                icon={<Grid3x3 />}
                title="Weekly pattern"
                why="Mean by weekday and hour. Distinct weekday and weekend blocks are what the weekday / holiday features and a weekly season capture."
              >
                <WeeklyHeatmap cells={analysis.weekly_heatmap} unit={unit} />
              </DrawerSection>

              <Separator />
              <DrawerSection
                icon={<Waves />}
                title="Autocorrelation"
                why="How much the value resembles itself N hours earlier. Peaks at 24 h and 168 h set the season length and the useful lookback; slow decay means a trend."
              >
                {analysis.acf.length > 0 ? (
                  <AcfChart acf={analysis.acf} />
                ) : (
                  <EmptyState variant="dashed" size="compact" icon={<Waves />} description="The series is shorter than two days, too short for autocorrelation." />
                )}
                <Table framed scrollable={false}>
                  <TableBody>
                    {cycles.map((row) => (
                      <TableRow key={row.cycle}>
                        <TableCell>
                          <Text size="xs" weight="medium">
                            {row.cycle}
                          </Text>
                        </TableCell>
                        <TableCell numeric>
                          <Text as="span" size="xs" className="tabular-nums">{row.r == null ? '—' : `r = ${row.r.toFixed(2)}`}</Text>
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge size="sm" variant={row.detected ? 'success' : 'neutral'}>
                            {row.detected ? 'Detected' : 'Not strong'}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </DrawerSection>
            </>
          )}

          {!analysis && (
            <>
              <Separator />
              <DrawerSection icon={<Clock />} title="Detected seasonality">
                <Table framed scrollable={false}>
                  <TableBody>
                    {cycles.map((row) => (
                      <TableRow key={row.cycle}>
                        <TableCell>
                          <Text size="xs" weight="medium">
                            {row.cycle}
                          </Text>
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge size="sm" variant={row.detected ? 'success' : 'neutral'}>
                            {row.detected ? 'Detected' : 'Not strong'}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <Text size="xs" tone="muted">
                  Profile the dataset again for the distribution, average day, weekly pattern and autocorrelation.
                </Text>
              </DrawerSection>
            </>
          )}

          <Separator />

          <DrawerSection
            icon={<Activity />}
            title="Quality & cleansing"
            why="Gaps and duplicates shift the season alignment; long gaps inside the validation window distort the metrics."
          >
            <Table framed scrollable={false}>
              <TableHeader>
                <TableRow>
                  <TableHead>Check</TableHead>
                  <TableHead numeric>Count</TableHead>
                  <TableHead className="text-right">Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {qualityRows.map((row) => (
                  <TableRow key={row.check}>
                    <TableCell>{row.check}</TableCell>
                    <TableCell numeric>{row.value}</TableCell>
                    <TableCell className="text-right">
                      <Badge size="sm" variant={row.clean ? 'success' : 'warning'} dot>
                        {row.clean ? 'Clean' : row.flagged}
                      </Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {q.constant_columns.length > 0 && (
              <Stack direction="row" align="center" gap={1.5} wrap>
                <Text size="xs" tone="soft">
                  Constant columns
                </Text>
                {q.constant_columns.map((column) => (
                  <Badge key={column} variant="outline" size="sm">
                    <Text as="span" mono>{column}</Text>
                  </Badge>
                ))}
              </Stack>
            )}
          </DrawerSection>

          {analysis && (analysis.gaps.longest.length > 0 || analysis.outliers.samples.length > 0) && (
            <>
              <Separator />
              <DrawerSection
                icon={<CalendarDays />}
                title="Gaps & outliers"
                why="Where the history breaks off and which readings sit far outside the usual range; check them before training."
              >
                <div className="grid gap-4 lg:grid-cols-2">
                  {analysis.gaps.longest.length > 0 && (
                    <Stack gap={2}>
                      <Text size="xs" weight="medium">Longest gaps</Text>
                      <Table framed scrollable={false} aria-label="Longest gaps">
                        <TableHeader>
                          <TableRow>
                            <TableHead>From</TableHead>
                            <TableHead numeric>Length</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {analysis.gaps.longest.map((gap) => (
                            <TableRow key={gap.start}>
                              <TableCell className="tabular-nums">{wallClock(gap.start)}</TableCell>
                              <TableCell numeric>{formatNumber(gap.hours, gap.hours >= 10 ? 0 : 1)} h</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </Stack>
                  )}
                  {analysis.outliers.samples.length > 0 && (
                    <Stack gap={2}>
                      <Text size="xs" weight="medium">Largest outliers</Text>
                      <Table framed scrollable={false} aria-label="Largest outliers">
                        <TableHeader>
                          <TableRow>
                            <TableHead>When</TableHead>
                            <TableHead numeric>Value</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {analysis.outliers.samples.slice(0, 5).map((sample) => (
                            <TableRow key={sample.timestamp}>
                              <TableCell className="tabular-nums">{wallClock(sample.timestamp)}</TableCell>
                              <TableCell numeric>{formatNumber(sample.value, 2)}</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                      <Text size="xs" tone="muted">
                        Outside{' '}
                        <Text as="span" className="tabular-nums">
                          {formatNumber(analysis.outliers.low_bound, 2)} – {formatNumber(analysis.outliers.high_bound, 2)}
                        </Text>{' '}
                        {unit}
                      </Text>
                    </Stack>
                  )}
                </div>
              </DrawerSection>
            </>
          )}

          <Separator />

          <DrawerSection
            icon={<BarChart2 />}
            title="Feature correlations"
            why={
              <>
                Linear association with{' '}
                <Text as="span" mono>
                  {target}
                </Text>
                , not causal influence. Strong columns are candidates for multivariate covariates.
              </>
            }
            aside={<Text variant="eyebrow">Pearson |r|</Text>}
          >
            {profile.correlations.length === 0 ? (
              <EmptyState
                variant="dashed"
                size="compact"
                icon={<BarChart2 />}
                description="No additional numeric features detected for correlation."
              />
            ) : (
              <BarList
                max={1}
                valueFormatter={(v) => v.toFixed(2)}
                data={profile.correlations.map((c) => ({
                  name: c.feature,
                  value: Math.abs(c.correlation),
                  subtitle: c.correlation >= 0 ? 'positive' : 'negative',
                }))}
              />
            )}
          </DrawerSection>
        </Stack>
      </SheetContent>
    </Sheet>
  )
}
