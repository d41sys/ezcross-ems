// ── Shadcn primitives ─────────────────────────────────────────────────────────
export { Button, buttonVariants } from './button'
export type { ButtonProps } from './button'
export {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardEyebrow,
  CardAction,
  CardContent,
  CardFooter,
  CardStat,
} from './card'
export type { CardProps, CardHeaderProps, CardStatProps, CardStatTone } from './card'
export {
  Input,
  Textarea,
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupText,
  InputGroupInput,
  InputGroupTextarea,
} from './input'
export type { InputProps, TextareaProps } from './input'
export { Badge, badgeVariants, BadgeGroup, statusToBadgeVariant, type BadgeStatus } from './badge'
export type { BadgeProps, BadgeVariant, BadgeShape, BadgeSize } from './badge'
export { Avatar, AvatarImage, AvatarFallback, AvatarGroup, AvatarLabel } from './avatar'
export type { AvatarProps, AvatarGroupProps, AvatarItem, AvatarLabelProps } from './avatar'
export { Checkbox } from './checkbox'
export type { CheckboxProps } from './checkbox'
export { Switch } from './switch'
export type { SwitchProps } from './switch'
export { RadioGroup, RadioGroupItem } from './radio-group'
export { Slider } from './slider'
export type { SliderProps } from './slider'
export { ToggleGroup, ToggleGroupItem, type ToggleGroupProps } from './toggle-group'
export { Skeleton, SkeletonText, SkeletonAvatar, SkeletonStat, SkeletonCard, SkeletonTable, SkeletonChart, type SkeletonProps, type SkeletonAnimation } from './skeleton'
export { Separator } from './separator'
export type { SeparatorProps } from './separator'
export { Kbd, KbdGroup } from './kbd'
export type { KbdProps } from './kbd'
export { Spinner, type SpinnerProps } from './spinner'
export { Progress, type ProgressProps, type ProgressVariant, type ProgressSize } from './progress'
export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from './table'
export type { TableCellProps, TableHeadProps, TableProps } from './table'

// ── Shadcn overlays & navigation ─────────────────────────────────────────────
export {
  Dialog,
  DialogTrigger,
  DialogPortal,
  DialogClose,
  DialogOverlay,
  DialogContent,
  DialogHeader,
  DialogBody,
  DialogFooter,
  DialogTitle,
  DialogDescription,
  ConfirmDialog,
  type ConfirmDialogProps,
} from './dialog'
export type { DialogContentProps, DialogHeaderProps } from './dialog'
export { Alert, AlertTitle, AlertDescription } from './alert'
export { EmptyState, type EmptyStateProps } from './empty-state'
export {
  Sheet,
  SheetPortal,
  SheetOverlay,
  SheetTrigger,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetFooter,
  SheetTitle,
  SheetDescription,
} from './sheet'
export { Tabs, TabsList, TabsTrigger, TabsContent } from './tabs'
export { Accordion, AccordionItem, AccordionTrigger, AccordionContent } from './accordion'
export type { AccordionProps, AccordionItemData, AccordionVariant } from './accordion'
export { Collapse, type CollapseProps } from './collapse'
export {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuCheckboxItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuScrollArea,
  DropdownMenuGroup,
  DropdownMenuPortal,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from './dropdown-menu'
export type { DropdownMenuItemProps } from './dropdown-menu'
export {
  Tooltip,
  TooltipTrigger,
  TooltipContent,
  TooltipProvider,
  TooltipPortal,
  TooltipTitle,
  TooltipDescription,
} from './tooltip'
export {
  Popover,
  PopoverTrigger,
  PopoverContent,
  PopoverAnchor,
} from './popover'
export {
  Command,
  CommandDialog,
  CommandInput,
  CommandList,
  CommandEmpty,
  CommandGroup,
  CommandItem,
  CommandItemIcon,
  CommandItemDescription,
  CommandShortcut,
  CommandSeparator,
  CommandFooter,
  type CommandDialogProps,
  type CommandItemProps,
} from './command'
export {
  ContextMenu,
  ContextMenuTrigger,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuLabel,
  ContextMenuGroup,
  ContextMenuPortal,
  ContextMenuSub,
  ContextMenuRadioGroup,
} from './context-menu'
export { Toaster, toast, useToast, type ToastType } from './sonner'
export { ColorInput, ColorSwatch, type ColorSwatchProps, ENERGY_COLOR_SWATCHES } from './color-input'
export { DatePicker, DateRangePicker, TimePicker, Calendar, CalendarDayButton, toLocalDateString, parseLocalDateString } from './date-picker'
export type { DatePickerProps, DateRangePickerProps, TimePickerProps, CalendarProps } from './date-picker'

// ── Shadcn field & form ──────────────────────────────────────────────────────
export {
  Field,
  FieldLabel,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLegend,
  FieldSeparator,
  FieldSet,
  FieldContent,
  FieldTitle,
} from './input'
export { InputOTP, InputOTPGroup, InputOTPSlot, InputOTPSeparator, OtpInput } from './input-otp'
export { TagInput } from './tag-input'
export {
  DataPagination,
  type DataPaginationProps,
  Pagination,
  PaginationContent,
  PaginationEllipsis,
  PaginationItem,
  PaginationLink,
  PaginationNext,
  PaginationPrevious,
} from './pagination'

// ── Chart & data illustration components ─────────────────────────────────────
export { ChartCard, type ChartCardProps } from '../charts/chart-card'
export { BarList, type BarListProps, type BarListItem } from './bar-list'
export { TickRuler, type TickRulerProps, type TickRulerLabel, type TickRulerMarker } from './tick-ruler'
export { CellMeter, type CellMeterProps, type CellMeterTone } from './cell-meter'
export { Treemap, squarify, type TreemapProps, type TreemapItem, type TreemapGroup, type TreemapTone, type SquarifiedTile } from './treemap'
export { CodeBlock, type CodeBlockProps, type CodeBlockTab, type CodeBlockLanguage } from './code-block'

export { Legend, type LegendProps, type LegendItem, type LegendShape } from './legend'
// ── Retained non-primitive components ────────────────────────────────────────
export { Select, SelectTrigger, SelectValue, SelectContent, SelectItem, SelectGroup, SelectLabel, SelectSeparator } from './select'
export { PageHeader, type PageHeaderProps, type PageHeaderStat } from './page-header'
export {
  Toolbar,
  ToolbarSearch,
  ToolbarFilters,
  ToolbarActions,
  ToolbarFacetFilter,
  ToolbarActiveFilters,
  type ToolbarFacetOption,
  type ToolbarActiveFilter,
} from './toolbar'
export { FileUpload, useFilePicker, type FileUploadProps, type UseFilePickerOptions } from './file-upload'
export { Carousel, CarouselContent, CarouselItem, CarouselPrevious, CarouselNext, type CarouselApi } from './carousel'
export { StatusIndicator } from './status-indicator'
export type { StatusIndicatorProps, StatusColor } from './status-indicator'
export { ThemeToggle } from './theme-toggle'

// ── Typography & layout wrappers ─────────────────────────────────────────────
export { Text, type TextProps, type TextVariant, type TextTone } from './text'
export { IconTile, type IconTileProps } from './icon-tile'
export { Link, type LinkProps, type LinkAnimation } from './link'
export { Form, FormField, FormItem, FormLabel, FormControl, FormMessage, FormDescription, FormSubmitButton, FormActions, useFormPending, type FormProps, type FormFieldProps } from './form'
export { Stack, type StackProps } from './stack'
export { Stepper, type StepperProps, type Step, type Phase } from './stepper'

export { Timeline, type TimelineItem, type TimelineItemState, type TimelineProps, type TimelineVariant } from './timeline'

// ── Motion & transition primitives ───────────────────────────────────────────
export { FadeIn, type FadeInProps, StaggerList, type StaggerListProps, StaggerItem, staggerItem, PageScrollArea } from './fade-in'
export { CountFx, type CountFxProps } from './count-fx'
export { SlidingHighlight, type SlidingHighlightProps } from './internal/sliding-highlight'
export { MENU_HIGHLIGHT, MENU_ITEM, MENU_LABEL, MENU_LIST, MENU_SEPARATOR, OVERLAY_PANEL } from './internal/overlay-classes'
export {
  AgentWorkbenchIcon,
  ArchiveWorkbenchIcon,
  ArrowLeftWorkbenchIcon,
  ArrowRightWorkbenchIcon,
  ArrowUpRightWorkbenchIcon,
  ArrowUpWorkbenchIcon,
  AskScopeIcon,
  AttachFileIcon,
  BellWorkbenchIcon,
  BoltWorkbenchIcon,
  BuildingEnvIcon,
  CalendarWorkbenchIcon,
  CheckWorkbenchIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronUpIcon,
  CloseWorkbenchIcon,
  CommunityEnvIcon,
  CompareRunsIcon,
  ComponentsPaletteIcon,
  CustomPromptEnvIcon,
  DatasetsIcon,
  DiagramViewIcon,
  DispatchWaveIcon,
  DistributeIcon,
  DocumentsIcon,
  DownloadWorkbenchIcon,
  DriversChartIcon,
  EditWorkbenchIcon,
  EnvironmentsIcon,
  EvChargerWorkbenchIcon,
  ExamplesIdeaIcon,
  FileChipIcon,
  FitCanvasIcon,
  FlameWorkbenchIcon,
  ForecastingAlgorithmsIcon,
  GridLayoutIcon,
  HeatPumpWorkbenchIcon,
  HelpWorkbenchIcon,
  HistoryWorkbenchIcon,
  HomeWorkbenchIcon,
  InventoryWorkbenchIcon,
  LayersScopeIcon,
  LogoutWorkbenchIcon,
  LogsWorkbenchIcon,
  MapViewIcon,
  MaximizeWorkbenchIcon,
  MicOffIcon,
  MicOnIcon,
  MicrogridEnvIcon,
  MinusWorkbenchIcon,
  MonitoringWorkbenchIcon,
  MoonWorkbenchIcon,
  MoreDotsIcon,
  NetworkViewIcon,
  NewChatWorkbenchIcon,
  OptimizationAlgorithmsIcon,
  PeakBatteryIcon,
  PlugWorkbenchIcon,
  PlusWorkbenchIcon,
  PowerWorkbenchIcon,
  ProviderMark,
  PublishWorkbenchIcon,
  RedoWorkbenchIcon,
  SearchWorkbenchIcon,
  SettingsWorkbenchIcon,
  SidebarCloseWorkbenchIcon,
  SidebarOpenWorkbenchIcon,
  SidePanelWorkbenchIcon,
  SunWorkbenchIcon,
  SwitchWorkspaceIcon,
  SystemThemeIcon,
  TemplatesWorkbenchIcon,
  TextNoteWorkbenchIcon,
  ThreadMessageIcon,
  TransformerWorkbenchIcon,
  TrashWorkbenchIcon,
  UnarchiveWorkbenchIcon,
  UndoWorkbenchIcon,
  UploadWorkbenchIcon,
  UsageMeterIcon,
  WarningWorkbenchIcon,
  ZoneSquareWorkbenchIcon,
  type ModelProvider,
  type WorkbenchIcon,
} from './workbench-icons'
