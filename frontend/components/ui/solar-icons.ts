'use client'

/**
 * Project-wide Solar Icons barrel (`@solar-icons/react`, https://solar-icons.dev/).
 * Every icon uses the Linear style with global `strokeWidth={1.8}` configured in `<SolarProvider />`.
 * Granular subpath imports keep Turbopack HMR fast and production bundles minimal.
 */
import type { Icon as SolarIcon } from '@solar-icons/react/lib/types'
import { AddIcon } from '@solar-icons/react/linear/add'
import { AlignLeftIcon } from '@solar-icons/react/linear/align-left'
import { AltArrowDownIcon } from '@solar-icons/react/linear/alt-arrow-down'
import { AltArrowLeftIcon } from '@solar-icons/react/linear/alt-arrow-left'
import { AltArrowRightIcon } from '@solar-icons/react/linear/alt-arrow-right'
import { AltArrowUpIcon } from '@solar-icons/react/linear/alt-arrow-up'
import { ArrowDownIcon } from '@solar-icons/react/linear/arrow-down'
import { ArrowLeftIcon } from '@solar-icons/react/linear/arrow-left'
import { ArrowRightIcon } from '@solar-icons/react/linear/arrow-right'
import { ArrowRightUpIcon } from '@solar-icons/react/linear/arrow-right-up'
import { ArrowUpIcon } from '@solar-icons/react/linear/arrow-up'
import { BatteryChargeIcon } from '@solar-icons/react/linear/battery-charge'
import { BatteryFullMinimalisticIcon } from '@solar-icons/react/linear/battery-full-minimalistic'
import { BatteryHalfMinimalisticIcon } from '@solar-icons/react/linear/battery-half-minimalistic'
import { BellIcon } from '@solar-icons/react/linear/bell'
import { BellOffIcon } from '@solar-icons/react/linear/bell-off'
import { BillListIcon } from '@solar-icons/react/linear/bill-list'
import { BoltIcon } from '@solar-icons/react/linear/bolt'
import { Book2Icon } from '@solar-icons/react/linear/book-2'
import { BookMinimalisticIcon } from '@solar-icons/react/linear/book-minimalistic'
import { BookmarkSquareMinimalisticIcon } from '@solar-icons/react/linear/bookmark-square-minimalistic'
import { BotIcon } from '@solar-icons/react/linear/bot'
import { BranchingPathsUpIcon } from '@solar-icons/react/linear/branching-paths-up'
import { Buildings2Icon } from '@solar-icons/react/linear/buildings-2'
import { CalculatorMinimalisticIcon } from '@solar-icons/react/linear/calculator-minimalistic'
import { CalendarIcon } from '@solar-icons/react/linear/calendar'
import { CalendarDateIcon } from '@solar-icons/react/linear/calendar-date'
import { CalendarMarkIcon } from '@solar-icons/react/linear/calendar-mark'
import { CarIcon } from '@solar-icons/react/linear/car'
import { Chart2Icon } from '@solar-icons/react/linear/chart-2'
import { ChartSquareIcon } from '@solar-icons/react/linear/chart-square'
import { ChatRoundDotsIcon } from '@solar-icons/react/linear/chat-round-dots'
import { CheckIcon } from '@solar-icons/react/linear/check'
import { CheckCircleIcon } from '@solar-icons/react/linear/check-circle'
import { CheckReadIcon } from '@solar-icons/react/linear/check-read'
import { ChevronsUpDownIcon } from '@solar-icons/react/linear/chevrons-up-down'
import { CircleIcon } from '@solar-icons/react/linear/circle'
import { CircleDotIcon } from '@solar-icons/react/linear/circle-dot'
import { ClockCircleIcon } from '@solar-icons/react/linear/clock-circle'
import { CloseIcon } from '@solar-icons/react/linear/close'
import { CloudUploadIcon } from '@solar-icons/react/linear/cloud-upload'
import { CodeIcon } from '@solar-icons/react/linear/code'
import { CodeFileIcon } from '@solar-icons/react/linear/code-file'
import { Columns3Icon } from '@solar-icons/react/linear/columns-3'
import { CopyIcon } from '@solar-icons/react/linear/copy'
import { CpuIcon } from '@solar-icons/react/linear/cpu'
import { CpuBoltIcon } from '@solar-icons/react/linear/cpu-bolt'
import { CupStarIcon } from '@solar-icons/react/linear/cup-star'
import { DangerCircleIcon } from '@solar-icons/react/linear/danger-circle'
import { DangerTriangleIcon } from '@solar-icons/react/linear/danger-triangle'
import { DatabaseIcon } from '@solar-icons/react/linear/database'
import { DocumentTextIcon } from '@solar-icons/react/linear/document-text'
import { DollarIcon } from '@solar-icons/react/linear/dollar'
import { DownloadMinimalisticIcon } from '@solar-icons/react/linear/download-minimalistic'
import { EuroIcon } from '@solar-icons/react/linear/euro'
import { EyeIcon } from '@solar-icons/react/linear/eye'
import { EyeOffIcon } from '@solar-icons/react/linear/eye-off'
import { FileBracesIcon } from '@solar-icons/react/linear/file-braces'
import { FileChartIcon } from '@solar-icons/react/linear/file-chart'
import { FileCodeIcon } from '@solar-icons/react/linear/file-code'
import { FileDownloadIcon } from '@solar-icons/react/linear/file-download'
import { FileTextIcon } from '@solar-icons/react/linear/file-text'
import { FilterIcon } from '@solar-icons/react/linear/filter'
import { FireIcon } from '@solar-icons/react/linear/fire'
import { FlameIcon } from '@solar-icons/react/linear/flame'
import { FlaskIcon } from '@solar-icons/react/linear/flask'
import { FolderOpenIcon } from '@solar-icons/react/linear/folder-open'
import { ForbiddenCircleIcon } from '@solar-icons/react/linear/forbidden-circle'
import { GalleryDownloadIcon } from '@solar-icons/react/linear/gallery-download'
import { GlobeIcon } from '@solar-icons/react/linear/globe'
import { GraphDownIcon } from '@solar-icons/react/linear/graph-down'
import { GraphNewUpIcon } from '@solar-icons/react/linear/graph-new-up'
import { GraphUpIcon } from '@solar-icons/react/linear/graph-up'
import { HistoryIcon } from '@solar-icons/react/linear/history'
import { InfoCircleIcon } from '@solar-icons/react/linear/info-circle'
import { LayersIcon } from '@solar-icons/react/linear/layers'
import { LeafIcon } from '@solar-icons/react/linear/leaf'
import { LetterIcon } from '@solar-icons/react/linear/letter'
import { LetterUnreadIcon } from '@solar-icons/react/linear/letter-unread'
import { LightbulbBoltIcon } from '@solar-icons/react/linear/lightbulb-bolt'
import { LinkMinimalistic2Icon } from '@solar-icons/react/linear/link-minimalistic-2'
import { ListIcon } from '@solar-icons/react/linear/list'
import { ListCheckMinimalisticIcon } from '@solar-icons/react/linear/list-check-minimalistic'
import { ListOrderedMinimalisticIcon } from '@solar-icons/react/linear/list-ordered-minimalistic'
import { ListPlusIcon } from '@solar-icons/react/linear/list-plus'
import { Logout2Icon } from '@solar-icons/react/linear/logout-2'
import { MapPointIcon } from '@solar-icons/react/linear/map-point'
import { MaximizeIcon } from '@solar-icons/react/linear/maximize'
import { MinimalisticMagnifierIcon } from '@solar-icons/react/linear/minimalistic-magnifier'
import { MinusIcon } from '@solar-icons/react/linear/minus'
import { MonitorIcon } from '@solar-icons/react/linear/monitor'
import { MoonIcon } from '@solar-icons/react/linear/moon'
import { NotebookIcon } from '@solar-icons/react/linear/notebook'
import { PaletteIcon } from '@solar-icons/react/linear/palette'
import { PanelBottomOpenIcon } from '@solar-icons/react/linear/panel-bottom-open'
import { PauseIcon } from '@solar-icons/react/linear/pause'
import { Pen2Icon } from '@solar-icons/react/linear/pen-2'
import { PercentIcon } from '@solar-icons/react/linear/percent'
import { PipetteIcon } from '@solar-icons/react/linear/pipette'
import { PlayIcon } from '@solar-icons/react/linear/play'
import { PlayCircleIcon } from '@solar-icons/react/linear/play-circle'
import { PlugCircleIcon } from '@solar-icons/react/linear/plug-circle'
import { Pulse2Icon } from '@solar-icons/react/linear/pulse-2'
import { QuestionCircleIcon } from '@solar-icons/react/linear/question-circle'
import { RefreshIcon } from '@solar-icons/react/linear/refresh'
import { ReplyIcon } from '@solar-icons/react/linear/reply'
import { RestartIcon } from '@solar-icons/react/linear/restart'
import { Rows3Icon } from '@solar-icons/react/linear/rows-3'
import { ScaleIcon } from '@solar-icons/react/linear/scale'
import { SettingsIcon } from '@solar-icons/react/linear/settings'
import { ShieldIcon } from '@solar-icons/react/linear/shield'
import { ShieldCheckIcon } from '@solar-icons/react/linear/shield-check'
import { SortVerticalIcon } from '@solar-icons/react/linear/sort-vertical'
import { SoundwaveIcon } from '@solar-icons/react/linear/soundwave'
import { SpeedometerMiddleIcon } from '@solar-icons/react/linear/speedometer-middle'
import { StarIcon } from '@solar-icons/react/linear/star'
import { StarsMinimalisticIcon } from '@solar-icons/react/linear/stars-minimalistic'
import { StopIcon } from '@solar-icons/react/linear/stop'
import { StopwatchIcon } from '@solar-icons/react/linear/stopwatch'
import { Sun2Icon } from '@solar-icons/react/linear/sun-2'
import { TargetIcon } from '@solar-icons/react/linear/target'
import { ThermometerIcon } from '@solar-icons/react/linear/thermometer'
import { TransferHorizontalIcon } from '@solar-icons/react/linear/transfer-horizontal'
import { TrashBinMinimalisticIcon } from '@solar-icons/react/linear/trash-bin-minimalistic'
import { Tuning2Icon } from '@solar-icons/react/linear/tuning-2'
import { UploadMinimalisticIcon } from '@solar-icons/react/linear/upload-minimalistic'
import { UserIcon } from '@solar-icons/react/linear/user'
import { UserPlusIcon } from '@solar-icons/react/linear/user-plus'
import { UsersGroupRoundedIcon } from '@solar-icons/react/linear/users-group-rounded'
import { Widget2Icon } from '@solar-icons/react/linear/widget-2'
import { Widget4Icon } from '@solar-icons/react/linear/widget-4'

export type { SolarIcon }
export type LucideIcon = SolarIcon

export const Activity = Pulse2Icon
export const AlertCircle = DangerCircleIcon
export const AlertTriangle = DangerTriangleIcon
export const AlignLeft = AlignLeftIcon
export const ArrowBigUp = ArrowUpIcon
export const ArrowDown = ArrowDownIcon
export const ArrowLeft = ArrowLeftIcon
export const ArrowRight = ArrowRightIcon
export const ArrowUp = ArrowUpIcon
export const ArrowUpDown = SortVerticalIcon
export const ArrowUpRight = ArrowRightUpIcon
export const BarChart2 = Chart2Icon
export const BarChart3 = ChartSquareIcon
export const Battery = BatteryFullMinimalisticIcon
export const BatteryCharging = BatteryChargeIcon
export const BatteryMedium = BatteryHalfMinimalisticIcon
export const Bell = BellIcon
export const BellOff = BellOffIcon
export const BookOpen = Book2Icon
export const BookTemplate = BookmarkSquareMinimalisticIcon
export const BookText = BookMinimalisticIcon
export const Bot = BotIcon
export const Braces = CodeIcon
export const Building2 = Buildings2Icon
export const Calculator = CalculatorMinimalisticIcon
export const Calendar = CalendarIcon
export const CalendarClock = CalendarMarkIcon
export const CalendarDays = CalendarDateIcon
export const CarFront = CarIcon
export const Check = CheckIcon
export const CheckCheck = CheckReadIcon
export const CheckCircle = CheckCircleIcon
export const CheckCircle2 = CheckCircleIcon
export const ChevronDown = AltArrowDownIcon
export const ChevronLeft = AltArrowLeftIcon
export const ChevronRight = AltArrowRightIcon
export const ChevronUp = AltArrowUpIcon
export const ChevronsUpDown = ChevronsUpDownIcon
export const Circle = CircleIcon
export const CircleAlert = DangerCircleIcon
export const CircleCheck = CheckCircleIcon
export const CircuitBoard = CpuBoltIcon
export const Clock = ClockCircleIcon
export const Clock3 = ClockCircleIcon
export const Columns3 = Columns3Icon
export const Copy = CopyIcon
export const CornerDownLeft = ReplyIcon
export const Cpu = CpuIcon
export const Database = DatabaseIcon
export const DollarSign = DollarIcon
export const Dot = CircleDotIcon
export const Download = DownloadMinimalisticIcon
export const Edit2 = Pen2Icon
export const Euro = EuroIcon
export const ExternalLink = ArrowRightUpIcon
export const Eye = EyeIcon
export const EyeOff = EyeOffIcon
export const FileBarChart = FileChartIcon
export const FileCode = FileCodeIcon
export const FileCode2 = CodeFileIcon
export const FileDown = FileDownloadIcon
export const FileJson = FileBracesIcon
export const FileSpreadsheet = FileTextIcon
export const FileText = DocumentTextIcon
export const Flame = FlameIcon
export const FlaskConical = FlaskIcon
export const FolderOpen = FolderOpenIcon
export const Gauge = SpeedometerMiddleIcon
export const GitBranch = BranchingPathsUpIcon
export const GitCompare = TransferHorizontalIcon
export const GitCompareArrows = TransferHorizontalIcon
export const Globe = GlobeIcon
export const Globe2 = GlobeIcon
export const Grid3x3 = Widget2Icon
export const Heater = FireIcon
export const HelpCircle = QuestionCircleIcon
export const History = HistoryIcon
export const ImageDown = GalleryDownloadIcon
export const Info = InfoCircleIcon
export const Layers = LayersIcon
export const LayoutDashboard = Widget4Icon
export const LayoutGrid = Widget2Icon
export const Leaf = LeafIcon
export const Lightbulb = LightbulbBoltIcon
export const LineChart = GraphUpIcon
export const Link2 = LinkMinimalistic2Icon
export const List = ListIcon
export const ListChecks = ListCheckMinimalisticIcon
export const ListFilter = FilterIcon
export const ListOrdered = ListOrderedMinimalisticIcon
export const ListPlus = ListPlusIcon
export const Loader = RefreshIcon
export const Loader2 = RefreshIcon
export const LoaderCircle = RefreshIcon
export const LogOut = Logout2Icon
export const Mail = LetterIcon
export const MailPlus = LetterUnreadIcon
export const MapPin = MapPointIcon
export const Maximize2 = MaximizeIcon
export const MessageSquare = ChatRoundDotsIcon
export const Minus = MinusIcon
export const Monitor = MonitorIcon
export const Moon = MoonIcon
export const Network = BranchingPathsUpIcon
export const OctagonX = ForbiddenCircleIcon
export const Palette = PaletteIcon
export const PanelBottomOpen = PanelBottomOpenIcon
export const Pause = PauseIcon
export const Pencil = Pen2Icon
export const Percent = PercentIcon
export const Pipette = PipetteIcon
export const Play = PlayIcon
export const PlayCircle = PlayCircleIcon
export const Plug = PlugCircleIcon
export const PlugZap = PlugCircleIcon
export const Plus = AddIcon
export const RefreshCw = RefreshIcon
export const RotateCcw = RestartIcon
export const Rows3 = Rows3Icon
export const Scale = ScaleIcon
export const ScrollText = BillListIcon
export const Search = MinimalisticMagnifierIcon
export const Settings = SettingsIcon
export const Settings2 = Tuning2Icon
export const Shield = ShieldIcon
export const ShieldCheck = ShieldCheckIcon
export const Sigma = CalculatorMinimalisticIcon
export const Sliders = Tuning2Icon
export const SlidersHorizontal = Tuning2Icon
export const SolarPanel = Sun2Icon
export const Sparkles = StarsMinimalisticIcon
export const Square = StopIcon
export const Star = StarIcon
export const StickyNote = NotebookIcon
export const Sun = Sun2Icon
export const SunMedium = Sun2Icon
export const Target = TargetIcon
export const Thermometer = ThermometerIcon
export const ThermometerSun = ThermometerIcon
export const Timer = StopwatchIcon
export const Trash2 = TrashBinMinimalisticIcon
export const TrendingDown = GraphDownIcon
export const TrendingUp = GraphNewUpIcon
export const TriangleAlert = DangerTriangleIcon
export const Trophy = CupStarIcon
export const Upload = UploadMinimalisticIcon
export const UploadCloud = CloudUploadIcon
export const User = UserIcon
export const UserPlus = UserPlusIcon
export const Users = UsersGroupRoundedIcon
export const UtilityPole = BoltIcon
export const Waves = SoundwaveIcon
export const X = CloseIcon
export const Zap = BoltIcon
