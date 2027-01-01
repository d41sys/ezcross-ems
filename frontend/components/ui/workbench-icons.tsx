'use client'

import type { Icon as SolarIcon } from '@solar-icons/react/lib/types'
import { AddIcon } from '@solar-icons/react/linear/add'
import { AddSquareIcon } from '@solar-icons/react/linear/add-square'
import { AlignHorizontalSpacingIcon } from '@solar-icons/react/linear/align-horizontal-spacing'
import { AltArrowDownIcon } from '@solar-icons/react/linear/alt-arrow-down'
import { AltArrowLeftIcon } from '@solar-icons/react/linear/alt-arrow-left'
import { AltArrowRightIcon } from '@solar-icons/react/linear/alt-arrow-right'
import { AltArrowUpIcon } from '@solar-icons/react/linear/alt-arrow-up'
import { ArchiveDownMinimalisticIcon } from '@solar-icons/react/linear/archive-down-minimalistic'
import { ArchiveUpMinimalisticIcon } from '@solar-icons/react/linear/archive-up-minimalistic'
import { ArrowLeftIcon } from '@solar-icons/react/linear/arrow-left'
import { ArrowRightIcon } from '@solar-icons/react/linear/arrow-right'
import { ArrowRightUpIcon } from '@solar-icons/react/linear/arrow-right-up'
import { ArrowUpIcon } from '@solar-icons/react/linear/arrow-up'
import { BatteryChargeIcon } from '@solar-icons/react/linear/battery-charge'
import { BellIcon } from '@solar-icons/react/linear/bell'
import { BillListIcon } from '@solar-icons/react/linear/bill-list'
import { BoltIcon } from '@solar-icons/react/linear/bolt'
import { Book2Icon } from '@solar-icons/react/linear/book-2'
import { BookmarkSquareMinimalisticIcon } from '@solar-icons/react/linear/bookmark-square-minimalistic'
import { BoxIcon } from '@solar-icons/react/linear/box'
import { BranchingPathsUpIcon } from '@solar-icons/react/linear/branching-paths-up'
import { Buildings2Icon } from '@solar-icons/react/linear/buildings-2'
import { CalendarMarkIcon } from '@solar-icons/react/linear/calendar-mark'
import { CarIcon } from '@solar-icons/react/linear/car'
import { Chart2Icon } from '@solar-icons/react/linear/chart-2'
import { ChatRoundDotsIcon } from '@solar-icons/react/linear/chat-round-dots'
import { CheckIcon } from '@solar-icons/react/linear/check'
import { CloseIcon } from '@solar-icons/react/linear/close'
import { CopyIcon } from '@solar-icons/react/linear/copy'
import { CpuBoltIcon } from '@solar-icons/react/linear/cpu-bolt'
import { DangerTriangleIcon } from '@solar-icons/react/linear/danger-triangle'
import { DatabaseIcon } from '@solar-icons/react/linear/database'
import { DocumentTextIcon } from '@solar-icons/react/linear/document-text'
import { DownloadMinimalisticIcon } from '@solar-icons/react/linear/download-minimalistic'
import { FlameIcon } from '@solar-icons/react/linear/flame'
import { FolderWithFilesIcon } from '@solar-icons/react/linear/folder-with-files'
import { GraphNewUpIcon } from '@solar-icons/react/linear/graph-new-up'
import { GraphUpIcon } from '@solar-icons/react/linear/graph-up'
import { HistoryIcon } from '@solar-icons/react/linear/history'
import { Home2Icon } from '@solar-icons/react/linear/home-2'
import { LayersIcon } from '@solar-icons/react/linear/layers'
import { LightbulbBoltIcon } from '@solar-icons/react/linear/lightbulb-bolt'
import { Logout2Icon } from '@solar-icons/react/linear/logout-2'
import { MapIcon } from '@solar-icons/react/linear/map'
import { MaximizeIcon } from '@solar-icons/react/linear/maximize'
import { MaximizeSquareMinimalisticIcon } from '@solar-icons/react/linear/maximize-square-minimalistic'
import { MenuDotsIcon } from '@solar-icons/react/linear/menu-dots'
import { Microphone2Icon } from '@solar-icons/react/linear/microphone-2'
import { Microphone2OffIcon } from '@solar-icons/react/linear/microphone-2-off'
import { MinimalisticMagnifierIcon } from '@solar-icons/react/linear/minimalistic-magnifier'
import { MinusIcon } from '@solar-icons/react/linear/minus'
import { MonitorIcon } from '@solar-icons/react/linear/monitor'
import { MoonIcon } from '@solar-icons/react/linear/moon'
import { PaperclipIcon } from '@solar-icons/react/linear/paperclip'
import { Pen2Icon } from '@solar-icons/react/linear/pen-2'
import { PenNewSquareIcon } from '@solar-icons/react/linear/pen-new-square'
import { PlugCircleIcon } from '@solar-icons/react/linear/plug-circle'
import { PowerIcon } from '@solar-icons/react/linear/power'
import { Pulse2Icon } from '@solar-icons/react/linear/pulse-2'
import { QuestionCircleIcon } from '@solar-icons/react/linear/question-circle'
import { RulerCrossPenIcon } from '@solar-icons/react/linear/ruler-cross-pen'
import { SendSquareIcon } from '@solar-icons/react/linear/send-square'
import { SettingsIcon } from '@solar-icons/react/linear/settings'
import { PanelLeftCloseIcon } from '@solar-icons/react/linear/panel-left-close'
import { PanelLeftOpenIcon } from '@solar-icons/react/linear/panel-left-open'
import { SidebarMinimalisticIcon } from '@solar-icons/react/linear/sidebar-minimalistic'
import { SpeedometerMiddleIcon } from '@solar-icons/react/linear/speedometer-middle'
import { StarsMinimalisticIcon } from '@solar-icons/react/linear/stars-minimalistic'
import { StopIcon } from '@solar-icons/react/linear/stop'
import { Sun2Icon } from '@solar-icons/react/linear/sun-2'
import { TextFieldIcon } from '@solar-icons/react/linear/text-field'
import { ThermometerIcon } from '@solar-icons/react/linear/thermometer'
import { TransferHorizontalIcon } from '@solar-icons/react/linear/transfer-horizontal'
import { TrashBinMinimalisticIcon } from '@solar-icons/react/linear/trash-bin-minimalistic'
import { Tuning2Icon } from '@solar-icons/react/linear/tuning-2'
import { UndoLeftRoundIcon } from '@solar-icons/react/linear/undo-left-round'
import { UndoRightRoundIcon } from '@solar-icons/react/linear/undo-right-round'
import { UploadMinimalisticIcon } from '@solar-icons/react/linear/upload-minimalistic'
import { UsersGroupRoundedIcon } from '@solar-icons/react/linear/users-group-rounded'
import { Widget2Icon } from '@solar-icons/react/linear/widget-2'
import { Widget4Icon } from '@solar-icons/react/linear/widget-4'

import { cn } from '@/lib/utils'

/**
 * Solar Icons (`@solar-icons/react`, https://solar-icons.dev/) workbench icon barrel.
 * Uniform `Linear` style with global `strokeWidth={1.8}` configured in `<SolarProvider />`.
 * Granular per-icon imports keep Turbopack HMR fast and production bundles minimal.
 */
export type WorkbenchIcon = SolarIcon

// ── Topbar, Tabs & Shell Chrome ───────────────────────────────────────────────
export const HomeWorkbenchIcon = Home2Icon
export const SearchWorkbenchIcon = MinimalisticMagnifierIcon
export const AgentWorkbenchIcon = StarsMinimalisticIcon
export const BellWorkbenchIcon = BellIcon
export const InventoryWorkbenchIcon = FolderWithFilesIcon
export const CalendarWorkbenchIcon = CalendarMarkIcon

// ── Resource & Workspace Marks ────────────────────────────────────────────────
export const EnvironmentsIcon = BoxIcon
export const DatasetsIcon = DatabaseIcon
export const DocumentsIcon = Book2Icon
export const ForecastingAlgorithmsIcon = GraphNewUpIcon
export const OptimizationAlgorithmsIcon = Tuning2Icon
export const SettingsWorkbenchIcon = SettingsIcon
export const SunWorkbenchIcon = Sun2Icon
export const MoonWorkbenchIcon = MoonIcon
export const SystemThemeIcon = MonitorIcon
export const LogoutWorkbenchIcon = Logout2Icon
export const SwitchWorkspaceIcon = TransferHorizontalIcon

// ── Home Composer, Dispatch & Domain Marks ────────────────────────────────────
export const AskScopeIcon = ChatRoundDotsIcon
export const DispatchWaveIcon = GraphUpIcon
export const DriversChartIcon = Chart2Icon
export const CompareRunsIcon = LayersIcon
export const PeakBatteryIcon = BatteryChargeIcon
export const CommunityEnvIcon = UsersGroupRoundedIcon
export const BuildingEnvIcon = Buildings2Icon
export const MicrogridEnvIcon = Widget4Icon
export const CustomPromptEnvIcon = AddSquareIcon
export const LayersScopeIcon = LayersIcon
export const AttachFileIcon = PaperclipIcon
export const MicOnIcon = Microphone2Icon
export const MicOffIcon = Microphone2OffIcon
export const ExamplesIdeaIcon = LightbulbBoltIcon
export const UsageMeterIcon = SpeedometerMiddleIcon
export const FileChipIcon = DocumentTextIcon
export const HistoryWorkbenchIcon = HistoryIcon
export const NewChatWorkbenchIcon = PenNewSquareIcon
export const MaximizeWorkbenchIcon = MaximizeSquareMinimalisticIcon
export const SidePanelWorkbenchIcon = SidebarMinimalisticIcon
export const ThreadMessageIcon = ChatRoundDotsIcon

// ── Crisp Directional & Micro Actions (Solar Linear) ──────────────────────────
export const ChevronLeftIcon = AltArrowLeftIcon
export const ChevronRightIcon = AltArrowRightIcon
export const ChevronDownIcon = AltArrowDownIcon
export const ChevronUpIcon = AltArrowUpIcon
export const ArrowLeftWorkbenchIcon = ArrowLeftIcon
export const ArrowRightWorkbenchIcon = ArrowRightIcon
export const ArrowUpWorkbenchIcon = ArrowUpIcon
export const ArrowUpRightWorkbenchIcon = ArrowRightUpIcon
export const PlusWorkbenchIcon = AddIcon
export const MinusWorkbenchIcon = MinusIcon
export const CloseWorkbenchIcon = CloseIcon
export const CheckWorkbenchIcon = CheckIcon
export const MoreDotsIcon = MenuDotsIcon
export const ArchiveWorkbenchIcon = ArchiveDownMinimalisticIcon
export const UnarchiveWorkbenchIcon = ArchiveUpMinimalisticIcon
export const TrashWorkbenchIcon = TrashBinMinimalisticIcon

// ── Environment Navigation, Canvas & Energy Asset Marks (Solar Linear) ───────
export const SidebarCloseWorkbenchIcon = PanelLeftCloseIcon
export const SidebarOpenWorkbenchIcon = PanelLeftOpenIcon
export const MonitoringWorkbenchIcon = Pulse2Icon
export const LogsWorkbenchIcon = BillListIcon
export const HelpWorkbenchIcon = QuestionCircleIcon
export const DiagramViewIcon = RulerCrossPenIcon
export const MapViewIcon = MapIcon
export const NetworkViewIcon = BranchingPathsUpIcon
export const ComponentsPaletteIcon = Widget2Icon
export const TemplatesWorkbenchIcon = BookmarkSquareMinimalisticIcon
export const EditWorkbenchIcon = Pen2Icon
export const CopyWorkbenchIcon = CopyIcon
export const UploadWorkbenchIcon = UploadMinimalisticIcon
export const DownloadWorkbenchIcon = DownloadMinimalisticIcon
export const PublishWorkbenchIcon = SendSquareIcon
export const UndoWorkbenchIcon = UndoLeftRoundIcon
export const RedoWorkbenchIcon = UndoRightRoundIcon
export const GridLayoutIcon = Widget2Icon
export const DistributeIcon = AlignHorizontalSpacingIcon
export const FitCanvasIcon = MaximizeIcon
export const BoltWorkbenchIcon = BoltIcon
export const TransformerWorkbenchIcon = CpuBoltIcon
export const HeatPumpWorkbenchIcon = ThermometerIcon
export const FlameWorkbenchIcon = FlameIcon
export const EvChargerWorkbenchIcon = CarIcon
export const PlugWorkbenchIcon = PlugCircleIcon
export const WarningWorkbenchIcon = DangerTriangleIcon
export const PowerWorkbenchIcon = PowerIcon
export const TextNoteWorkbenchIcon = TextFieldIcon
export const ZoneSquareWorkbenchIcon = StopIcon

// ── Bundled Monochrome LLM Provider Marks ─────────────────────────────────────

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
