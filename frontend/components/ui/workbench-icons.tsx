'use client'

import { createLucideIcon, type LucideIcon } from 'lucide-react'
import { cn } from '@/lib/utils'

/**
 * Workbench icon family modeled directly on `d41sys/ours` (`ShelfIcons.ts` & `ComposerIcons.ts`):
 *  - Drawn on one 24px grid with consistent rounded joins and optical weight.
 *  - Navigation / toggle marks carry an `.ez-shelf-fill` body that fills at 16% of `currentColor`
 *    when their parent link/button is active (`aria-current="page"`, `aria-pressed="true"`, `data-state="open"`).
 *  - Composer / domain marks are two-tone: `.ez-duo` gives a 16% wash to the body and `.ez-duo-solid`
 *    accents the focal point, so 14–16px marks read as crisp shapes rather than thin wire scribbles.
 */
const shelfFill = 'ez-shelf-fill'
const duo = 'ez-duo'
const solid = 'ez-duo-solid'

// ── Topbar & Chrome Marks (active-tinted via .ez-shelf-fill) ──────────────────

/** Home tab mark (ported from d41sys/ours HomeShelfIcon). */
export const HomeWorkbenchIcon: LucideIcon = createLucideIcon('home-workbench', [
  [
    'path',
    {
      d: 'M4 10.4a2 2 0 0 1 .74-1.55l6-4.9a2 2 0 0 1 2.52 0l6 4.9A2 2 0 0 1 20 10.4V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z',
      className: shelfFill,
      key: 'house',
    },
  ],
  ['path', { d: 'M9.75 20v-4.25a2.25 2.25 0 0 1 4.5 0V20', key: 'door' }],
])

/** Workspace inventory / resources mark (ported from d41sys/ours ResourcesShelfIcon). */
export const InventoryWorkbenchIcon: LucideIcon = createLucideIcon('inventory-workbench', [
  [
    'path',
    {
      d: 'M3.75 7.25a2 2 0 0 1 2-2h3.2a2 2 0 0 1 1.52.7l1.06 1.25a2 2 0 0 0 1.52.7h5.2a2 2 0 0 1 2 2v7.85a2 2 0 0 1-2 2H5.75a2 2 0 0 1-2-2z',
      className: shelfFill,
      key: 'folder',
    },
  ],
  ['path', { d: 'M3.75 10.4h16.5', key: 'lip' }],
])

/** Command search lens (ported from d41sys/ours ResearchLensIcon). */
export const SearchWorkbenchIcon: LucideIcon = createLucideIcon('search-workbench', [
  ['circle', { cx: '10.5', cy: '10.5', r: '6.75', className: shelfFill, key: 'lens' }],
  ['path', { d: 'm15.6 15.6 4.65 4.65', key: 'handle' }],
])

/** AI Agent mark: two-tone four-point spark + satellite dot. */
export const AgentWorkbenchIcon: LucideIcon = createLucideIcon('agent-workbench', [
  [
    'path',
    {
      d: 'M11.2 3.5c.85 4.1 2.9 6.15 7 7-4.1.85-6.15 2.9-7 7-.85-4.1-2.9-6.15-7-7 4.1-.85 6.15-2.9 7-7z',
      className: duo,
      key: 'star',
    },
  ],
  ['circle', { cx: '18.75', cy: '5.5', r: '1.35', className: solid, stroke: 'none', key: 'orb' }],
])

/** Dispatch calendar mark: body tints softly when the calendar popover is open. */
export const CalendarWorkbenchIcon: LucideIcon = createLucideIcon('calendar-workbench', [
  ['rect', { x: '3.5', y: '5.25', width: '17', height: '15.25', rx: '2.5', className: shelfFill, key: 'body' }],
  ['path', { d: 'M3.5 9.75h17', key: 'rule' }],
  ['path', { d: 'M8 3.25v3.25M16 3.25v3.25', key: 'pins' }],
  ['rect', { x: '7.5', y: '13', width: '3', height: '3', rx: '0.75', className: solid, stroke: 'none', key: 'active' }],
])

// ── Home Composer & Domain Two-Tone Marks (d41sys/ours ComposerIcons style) ───

/** Ask anything scope mark (ported from d41sys/ours PlainVoiceIcon). */
export const AskScopeIcon: LucideIcon = createLucideIcon('ask-scope', [
  [
    'path',
    {
      d: 'M12 4c4.42 0 8 2.95 8 6.6s-3.58 6.6-8 6.6c-.93 0-1.82-.13-2.65-.37L5.1 18.75l1.05-3.35C4.8 14.2 4 12.5 4 10.6 4 6.95 7.58 4 12 4z',
      className: duo,
      key: 'bubble',
    },
  ],
  ['path', { d: 'M8.75 9.35h6.5M8.75 12.35h3.75', key: 'lines' }],
])

/** Explain dispatch: energy curve inside a washed chart frame. */
export const DispatchWaveIcon: LucideIcon = createLucideIcon('dispatch-wave', [
  ['rect', { x: '3', y: '4.5', width: '18', height: '15', rx: '2.75', className: duo, key: 'frame' }],
  ['path', { d: 'M6 13.5c1.5-4 3-4 4.5 0s3 4 4.5 0c.8-2 1.8-2 3-2', key: 'wave' }],
  ['circle', { cx: '18', cy: '11.5', r: '1.1', className: solid, stroke: 'none', key: 'tip' }],
])

/** Cost & margin drivers (ported from d41sys/ours VisualizeRingIcon). */
export const DriversChartIcon: LucideIcon = createLucideIcon('drivers-chart', [
  ['path', { d: 'M11 5a8 8 0 1 0 8 8h-8z', className: duo, key: 'rest' }],
  ['path', { d: 'M13 3v8h8a8 8 0 0 0-8-8z', className: solid, key: 'share' }],
])

/** Compare runs: stacked experiment cards with lit front card (d41sys/ours SkillDeckIcon family). */
export const CompareRunsIcon: LucideIcon = createLucideIcon('compare-runs', [
  ['path', { d: 'M8.75 6.5V5.25a2 2 0 0 1 2-2h7.5a2 2 0 0 1 2 2V15.5a2 2 0 0 1-2 2h-1.5', key: 'back' }],
  ['rect', { x: '3.75', y: '6.5', width: '12.75', height: '14.25', rx: '2.25', className: duo, key: 'front' }],
  ['path', { d: 'M7 16v-3.5M10.1 16v-5.5M13.2 16v-2', key: 'bars' }],
])

/** Peak shaving & battery savings: washed battery body + solid lightning charge. */
export const PeakBatteryIcon: LucideIcon = createLucideIcon('peak-battery', [
  ['rect', { x: '3', y: '6.5', width: '16', height: '11', rx: '2.25', className: duo, key: 'cell' }],
  ['path', { d: 'M21 10v4', key: 'cap' }],
  ['path', { d: 'M11.6 9.2 9.4 12.4h2.1l-.9 2.6 2.9-3.6h-2.1z', className: solid, stroke: 'none', key: 'bolt' }],
])

/** Energy community (LEC) environment mark: hub + connected homes (d41sys/ours ConnectorHubIcon family). */
export const CommunityEnvIcon: LucideIcon = createLucideIcon('community-env', [
  ['circle', { cx: '12', cy: '12.6', r: '2.1', className: solid, key: 'hub' }],
  ['circle', { cx: '12', cy: '4.4', r: '2.2', className: duo, key: 'a' }],
  ['circle', { cx: '4.8', cy: '16.8', r: '2.2', className: duo, key: 'b' }],
  ['circle', { cx: '19.2', cy: '16.8', r: '2.2', className: duo, key: 'c' }],
  ['path', { d: 'M12 10.2V7.1M9.9 13.85l-3 1.75M14.1 13.85l3 1.75', key: 'spokes' }],
])

/** Commercial office building mark: two-tone facade with lit windows. */
export const BuildingEnvIcon: LucideIcon = createLucideIcon('building-env', [
  ['rect', { x: '4.5', y: '3.5', width: '15', height: '17', rx: '2.25', className: duo, key: 'tower' }],
  ['path', { d: 'M9 8h2M13 8h2M9 12h2M13 12h2', key: 'windows' }],
  ['path', { d: 'M10 20.5v-4.25a1.5 1.5 0 0 1 1.5-1.5h1a1.5 1.5 0 0 1 1.5 1.5v4.25', key: 'door' }],
])

/** Industrial microgrid mark: washed grid frame + solid power node. */
export const MicrogridEnvIcon: LucideIcon = createLucideIcon('microgrid-env', [
  ['rect', { x: '3.5', y: '3.5', width: '7', height: '7', rx: '1.75', className: duo, key: 'tl' }],
  ['rect', { x: '13.5', y: '3.5', width: '7', height: '7', rx: '1.75', className: duo, key: 'tr' }],
  ['rect', { x: '3.5', y: '13.5', width: '7', height: '7', rx: '1.75', className: duo, key: 'bl' }],
  ['rect', { x: '13.5', y: '13.5', width: '7', height: '7', rx: '1.75', className: solid, key: 'br' }],
])

/** Custom prompt builder mark: washed card with plus accent. */
export const CustomPromptEnvIcon: LucideIcon = createLucideIcon('custom-prompt-env', [
  ['rect', { x: '3.75', y: '3.75', width: '16.5', height: '16.5', rx: '3.25', className: duo, key: 'card' }],
  ['path', { d: 'M12 8.25v7.5M8.25 12h7.5', key: 'plus' }],
])

// ── Bundled Monochrome Provider Marks (inline CC0/LobeHub paths from d41sys/ours) ──

export type ModelProvider = 'anthropic' | 'openai' | 'ollama'

const PROVIDER_PATHS: Record<ModelProvider, { title: string; path: string }> = {
  anthropic: {
    title: 'Anthropic',
    path: 'M13.827 3.52h3.603L24 20h-3.603l-6.57-16.48zm-7.258 0h3.767L16.906 20h-3.674l-1.343-3.461H5.017l-1.344 3.46H0L6.57 3.522zm4.132 9.959L8.453 7.687 6.205 13.48H10.7z',
  },
  openai: {
    title: 'OpenAI',
    path: 'M9.205 8.658v-2.26c0-.19.072-.333.238-.428l4.543-2.616c.619-.357 1.356-.523 2.117-.523 2.854 0 4.662 2.212 4.662 4.566 0 .167 0 .357-.024.547l-4.71-2.759a.797.797 0 00-.856 0l-5.97 3.473zm10.609 8.8V12.06c0-.333-.143-.57-.429-.737l-5.97-3.473 1.95-1.118a.433.433 0 01.476 0l4.543 2.617c1.309.76 2.189 2.378 2.189 3.948 0 1.808-1.07 3.473-2.76 4.163zM7.802 12.703l-1.95-1.142c-.167-.095-.239-.238-.239-.428V5.899c0-2.545 1.95-4.472 4.591-4.472 1 0 1.927.333 2.712.928L8.23 5.067c-.285.166-.428.404-.428.737v6.898zM12 15.128l-2.795-1.57v-3.33L12 8.658l2.795 1.57v3.33L12 15.128zm1.796 7.23c-1 0-1.927-.332-2.712-.927l4.686-2.712c.285-.166.428-.404.428-.737v-6.898l1.974 1.142c.167.095.238.238.238.428v5.233c0 2.545-1.974 4.472-4.614 4.472zm-5.637-5.303l-4.544-2.617c-1.308-.761-2.188-2.378-2.188-3.948A4.482 4.482 0 014.21 6.327v5.423c0 .333.143.571.428.738l5.947 3.449-1.95 1.118a.432.432 0 01-.476 0zm-.262 3.9c-2.688 0-4.662-2.021-4.662-4.519 0-.19.024-.38.047-.57l4.686 2.71c.286.167.571.167.856 0l5.97-3.448v2.26c0 .19-.07.333-.237.428l-4.543 2.616c-.619.357-1.356.523-2.117.523zm5.899 2.83a5.947 5.947 0 005.827-4.756C22.287 18.339 24 15.84 24 13.296c0-1.665-.713-3.282-1.998-4.448.119-.5.19-.999.19-1.498 0-3.401-2.759-5.947-5.946-5.947-.642 0-1.26.095-1.88.31A5.962 5.962 0 0010.205 0a5.947 5.947 0 00-5.827 4.757C1.713 5.447 0 7.945 0 10.49c0 1.666.713 3.283 1.998 4.448-.119.5-.19 1-.19 1.499 0 3.401 2.759 5.946 5.946 5.946.642 0 1.26-.095 1.88-.309a5.96 5.96 0 004.162 1.713z',
  },
  ollama: {
    title: 'Ollama',
    path: 'M7.905 1.09c.216.085.411.225.588.41.295.306.544.744.734 1.263.191.522.315 1.1.362 1.68a5.054 5.054 0 012.049-.636l.051-.004c.87-.07 1.73.087 2.48.474.101.053.2.11.297.17.05-.569.172-1.134.36-1.644.19-.52.439-.957.733-1.264a1.67 1.67 0 01.589-.41c.257-.1.53-.118.796-.042.401.114.745.368 1.016.737.248.337.434.769.561 1.287.23.934.27 2.163.115 3.645l.053.04.026.019c.757.576 1.284 1.397 1.563 2.35.435 1.487.216 3.155-.534 4.088l-.018.021.002.003c.417.762.67 1.567.724 2.4l.002.03c.064 1.065-.2 2.137-.814 3.19l-.007.01.01.024c.472 1.157.62 2.322.438 3.486l-.006.039a.651.651 0 01-.747.536.648.648 0 01-.54-.742c.167-1.033.01-2.069-.48-3.123a.643.643 0 01.04-.617l.004-.006c.604-.924.854-1.83.8-2.72-.046-.779-.325-1.544-.8-2.273a.644.644 0 01.18-.886l.009-.006c.243-.159.467-.565.58-1.12a4.229 4.229 0 00-.095-1.974c-.205-.7-.58-1.284-1.105-1.683-.595-.454-1.383-.673-2.38-.61a.653.653 0 01-.632-.371c-.314-.665-.772-1.141-1.343-1.436a3.288 3.288 0 00-1.772-.332c-1.245.099-2.343.801-2.67 1.686a.652.652 0 01-.61.425c-1.067.002-1.893.252-2.497.703-.522.39-.878.935-1.066 1.588a4.07 4.07 0 00-.068 1.886c.112.558.331 1.02.582 1.269l.008.007c.212.207.257.53.109.785-.36.622-.629 1.549-.673 2.44-.05 1.018.186 1.902.719 2.536l.016.019a.643.643 0 01.095.69c-.576 1.236-.753 2.252-.562 3.052a.652.652 0 01-1.269.298c-.243-1.018-.078-2.184.473-3.498l.014-.035-.008-.012a4.339 4.339 0 01-.598-1.309l-.005-.019a5.764 5.764 0 01-.177-1.785c.044-.91.278-1.842.622-2.59l.012-.026-.002-.002c-.293-.418-.51-.953-.63-1.545l-.005-.024a5.352 5.352 0 01.093-2.49c.262-.915.777-1.701 1.536-2.269.06-.045.123-.09.186-.132-.159-1.493-.119-2.73.112-3.67.127-.518.314-.95.562-1.287.27-.368.614-.622 1.015-.737.266-.076.54-.059.797.042zm4.116 9.09c.936 0 1.8.313 2.446.855.63.527 1.005 1.235 1.005 1.94 0 .888-.406 1.58-1.133 2.022-.62.375-1.451.557-2.403.557-1.009 0-1.871-.259-2.493-.734-.617-.47-.963-1.13-.963-1.845 0-.707.398-1.417 1.056-1.946.668-.537 1.55-.849 2.485-.849zm0 .896a3.07 3.07 0 00-1.916.65c-.461.37-.722.835-.722 1.25 0 .428.21.829.61 1.134.455.347 1.124.548 1.943.548.799 0 1.473-.147 1.932-.426.463-.28.7-.686.7-1.257 0-.423-.246-.89-.683-1.256-.484-.405-1.14-.643-1.864-.643zm.662 1.21l.004.004c.12.151.095.37-.056.49l-.292.23v.446a.375.375 0 01-.376.373.375.375 0 01-.376-.373v-.46l-.271-.218a.347.347 0 01-.052-.49.353.353 0 01.494-.051l.215.172.22-.174a.353.353 0 01.49.051zm-5.04-1.919c.478 0 .867.39.867.871a.87.87 0 01-.868.871.87.87 0 01-.867-.87.87.87 0 01.867-.872zm8.706 0c.48 0 .868.39.868.871a.87.87 0 01-.868.871.87.87 0 01-.867-.87.87.87 0 01.867-.872zM7.44 2.3l-.003.002a.659.659 0 00-.285.238l-.005.006c-.138.189-.258.467-.348.832-.17.692-.216 1.631-.124 2.782.43-.128.899-.208 1.404-.237l.01-.001.019-.034c.046-.082.095-.161.148-.239.123-.771.022-1.692-.253-2.444-.134-.364-.297-.65-.453-.813a.628.628 0 00-.107-.09L7.44 2.3zm9.174.04l-.002.001a.628.628 0 00-.107.09c-.156.163-.32.45-.453.814-.29.794-.387 1.776-.23 2.572l.058.097.008.014h.03a5.184 5.184 0 011.466.212c.086-1.124.038-2.043-.128-2.722-.09-.365-.21-.643-.349-.832l-.004-.006a.659.659 0 00-.285-.239h-.004z',
  },
}

/** Monochrome inline provider mark (zero network requests; adapts to Light/Dark via `currentColor`). */
export function ProviderMark({
  provider,
  className,
}: {
  provider: ModelProvider
  className?: string
}) {
  const spec = PROVIDER_PATHS[provider]
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      fillRule="evenodd"
      aria-hidden="true"
      focusable="false"
      className={cn('size-3.5 shrink-0', className)}
    >
      <path d={spec.path} />
    </svg>
  )
}
