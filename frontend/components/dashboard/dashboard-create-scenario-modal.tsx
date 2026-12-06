"use client";

import { useState } from "react";
import {
  BatteryCharging,
  FlaskConical,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Target,
  Zap,
} from "@/components/ui/solar-icons";
import {
  Accordion,
  Badge,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  FieldLabel,
  Input,
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from "@/components/ui";
import { cn } from "@/lib/utils";
import type { SimulationDraft } from "@/types/environment-metadata";

/** Which building or community the experiment belongs to; rendered above the scenario fields. */
export interface ExperimentTargetField {
  value: string;
  options: { value: string; label: string }[];
  /** Fixed once the experiment exists: its saved runs belong to this target. */
  locked?: boolean;
  onChange: (value: string) => void;
}

interface DashboardCreateScenarioModalProps {
  open: boolean;
  onClose?: () => void;
  closeHref?: string;
  onCreate?: (simulation: SimulationDraft) => void;
  initialDraft?: SimulationDraft;
  /** Shows the target picker; without it the modal edits parameters only. */
  target?: ExperimentTargetField;
  /** Editing an existing experiment rather than adding a new one. */
  editing?: boolean;
}

export type { SimulationDraft };

export const DEFAULT_SIMULATION_DRAFT: SimulationDraft = {
  description: "",
  year: "2021",
  isThermal: "No",
  retrofitPackage: "Basecase",
  retrofitParameters: "0.0,0.0,0.0,0.0",
  pvFactor: "1",
  batteryCapacity: "200.00",
  batteryScale: "1.00",
  batteryCycle: "1",
  batteryUse: "100.00",
  batteryRate: "100.00",
  socMin: "10.00",
  socMax: "90.00",
  socLast: "50.00",
  powerContract: "300.00",
  chargeEff: "95.00",
  dischargeEff: "95.00",
  status: "pending",
  batteryRamp: "0.30",
  socInit: "50.00",
  weatherStation: "Eindhoven Airport",
};

const NL_WEATHER_STATIONS = [
  "Eindhoven Airport",
  "Schiphol Airport",
  "De Bilt",
  "Rotterdam Airport",
  "Groningen Airport Eelde",
  "Maastricht Airport",
  "Leeuwarden Airport",
  "Lelystad Airport",
  "Twenthe Airport",
  "Vlissingen",
] as const;

type SimulationSelectParameterKey =
  | "year"
  | "isThermal"
  | "retrofitPackage"
  | "status"
  | "weatherStation";

type SimulationInputParameterKey = Exclude<
  keyof SimulationDraft,
  SimulationSelectParameterKey
>;

type SimulationParameter =
  | {
      kind: "input";
      key: SimulationInputParameterKey;
      label: string;
      layout: "full" | "row";
      placeholder?: string;
      readOnly?: boolean;
      unit?: string;
    }
  | {
      kind: "select";
      key: SimulationSelectParameterKey;
      label: string;
      options: readonly string[];
    };

export const BASE_SIMULATION_PARAMETERS: readonly SimulationParameter[] = [
  {
    kind: "input",
    key: "description",
    label: "Description",
    layout: "full",
    placeholder: "Enter the experiment description",
  },
  {
    kind: "select",
    key: "year",
    label: "Year",
    options: ["2025", "2024", "2023", "2022", "2021"],
  },
  {
    kind: "select",
    key: "isThermal",
    label: "Add thermal demand?",
    options: ["No", "Yes"],
  },
  {
    kind: "select",
    key: "retrofitPackage",
    label: "Retrofit package",
    options: ["Basecase", "Basic", "Advanced"],
  },
  {
    kind: "input",
    key: "retrofitParameters",
    label: "Retrofit parameters (REXT,RINT,UWIN,INFRATE)",
    layout: "full",
  },
  { kind: "input", key: "pvFactor", label: "PV factor", layout: "row", unit: "×" },
  { kind: "input", key: "batteryCapacity", label: "Battery capacity", layout: "row", unit: "kWh" },
  { kind: "input", key: "batteryScale", label: "Battery factor", layout: "row", unit: "×" },
  { kind: "input", key: "batteryCycle", label: "Battery cycle", layout: "row", unit: "cyc" },
  { kind: "input", key: "batteryUse", label: "Battery use", layout: "row", unit: "%" },
  { kind: "input", key: "socMax", label: "SoC max", layout: "row", unit: "%" },
  { kind: "input", key: "socMin", label: "SoC min", layout: "row", unit: "%" },
  { kind: "input", key: "socLast", label: "SoC last", layout: "row", readOnly: true, unit: "%" },
  { kind: "input", key: "powerContract", label: "Power contract", layout: "row", unit: "kW" },
  { kind: "input", key: "batteryRate", label: "Pess limit", layout: "row", unit: "kW" },
  { kind: "input", key: "chargeEff", label: "Charge eff.", layout: "row", unit: "%" },
  { kind: "input", key: "dischargeEff", label: "Discharge eff.", layout: "row", unit: "%" },
  {
    kind: "select",
    key: "status",
    label: "Experiment status",
    options: ["pending", "changed", "running", "completed", "failed"],
  },
] as const;

export const ADVANCED_SIMULATION_PARAMETERS: readonly SimulationParameter[] = [
  { kind: "input", key: "batteryRamp", label: "Battery ramp (kW/step)", layout: "row" },
  { kind: "input", key: "socInit", label: "Initial SoC (%)", layout: "row" },
  {
    kind: "select",
    key: "weatherStation",
    label: "Weather station",
    options: NL_WEATHER_STATIONS,
  },
] as const;

const SIZING_KEYS: readonly SimulationInputParameterKey[] = [
  "pvFactor",
  "batteryCapacity",
  "batteryScale",
  "batteryCycle",
  "batteryUse",
  "batteryRate",
];

const PARAM_BY_KEY = new Map(
  [...BASE_SIMULATION_PARAMETERS, ...ADVANCED_SIMULATION_PARAMETERS].map((p) => [p.key, p] as const),
);

const SOC_AND_GRID_KEYS: readonly SimulationInputParameterKey[] = [
  "socMin",
  "socMax",
  "socLast",
  "powerContract",
  "chargeEff",
  "dischargeEff",
];

function selectOptionsFor(key: SimulationSelectParameterKey): readonly string[] {
  const param = PARAM_BY_KEY.get(key);
  return param?.kind === "select" ? param.options : [];
}

const YEAR_OPTIONS = selectOptionsFor("year");
const THERMAL_OPTIONS = selectOptionsFor("isThermal");
const RETROFIT_OPTIONS = selectOptionsFor("retrofitPackage");
const STATUS_OPTIONS = selectOptionsFor("status");

function normalizeRetrofitPackage(raw: string | undefined): string {
  const lowered = raw?.trim().toLowerCase();
  return RETROFIT_OPTIONS.find((opt) => opt.toLowerCase() === lowered) ?? "Basecase";
}

function parsePct(raw: string | undefined, fallback: number): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(0, Math.min(100, n));
}

function formatCompactNumber(raw: string | undefined, fallback = "0"): string {
  const n = Number(raw);
  if (!Number.isFinite(n)) return raw?.trim() || fallback;
  return Number.isInteger(n) ? String(n) : n.toFixed(1).replace(/\.0$/, "");
}

function NumericField({
  id,
  label,
  value,
  unit,
  readOnly,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  unit?: string;
  readOnly?: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <Field className="gap-1.5">
      <div className="flex items-center justify-between gap-1">
        <FieldLabel htmlFor={id} className="truncate text-xs font-medium text-(--text-soft)">
          {label}
        </FieldLabel>
        {readOnly ? (
          <span className="shrink-0 text-[11px] text-(--text-muted)">fixed</span>
        ) : null}
      </div>
      <InputGroup
        className={cn(
          "h-8 rounded-[7px] border-(--border-default)",
          readOnly && "bg-(--surface-subtle)/70 text-(--text-muted)",
        )}
      >
        <InputGroupInput
          id={id}
          value={value}
          readOnly={readOnly}
          inputMode="decimal"
          onChange={(event) => onChange(event.target.value)}
          className={cn(
            "min-w-0 px-2.5 text-right text-xs tabular-nums",
            readOnly && "cursor-default text-(--text-muted)",
          )}
        />
        {unit ? (
          <InputGroupAddon align="inline-end" className="pr-2.5 pl-0.5">
            <InputGroupText className="text-[11px] text-(--text-muted)">
              {unit}
            </InputGroupText>
          </InputGroupAddon>
        ) : null}
      </InputGroup>
    </Field>
  );
}

export function DashboardCreateScenarioModal({
  open,
  onClose,
  closeHref,
  onCreate,
  initialDraft,
  target,
  editing = false,
}: DashboardCreateScenarioModalProps) {
  const [draft, setDraft] = useState<SimulationDraft>(() => {
    const base = initialDraft ?? DEFAULT_SIMULATION_DRAFT;
    return { ...base, retrofitPackage: normalizeRetrofitPackage(base.retrofitPackage) };
  });
  // Reset the draft when the modal opens or a new initialDraft arrives ("adjust state in render").
  const [prevOpen, setPrevOpen] = useState(open);
  const [prevInitialDraft, setPrevInitialDraft] = useState(initialDraft);
  if (prevOpen !== open || prevInitialDraft !== initialDraft) {
    setPrevOpen(open);
    setPrevInitialDraft(initialDraft);
    if (open) {
      const base = initialDraft ?? DEFAULT_SIMULATION_DRAFT;
      setDraft({ ...base, retrofitPackage: normalizeRetrofitPackage(base.retrofitPackage) });
    }
  }

  function handleClose() {
    if (onClose) {
      onClose();
      return;
    }
    if (closeHref && typeof window !== "undefined") {
      window.location.assign(closeHref);
    }
  }

  function handleCreate() {
    onCreate?.(draft);
    setDraft(DEFAULT_SIMULATION_DRAFT);
    handleClose();
  }

  function updateField<K extends keyof SimulationDraft>(key: K, value: SimulationDraft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  const socMinPct = parsePct(draft.socMin, 10);
  const socMaxPct = parsePct(draft.socMax, 90);
  const socLastPct = parsePct(draft.socLast, 50);
  const bandStart = Math.min(socMinPct, socMaxPct);
  const bandSpan = Math.max(0, socMaxPct - socMinPct);
  const capacityNum = Number(draft.batteryCapacity);
  const usableKwh =
    Number.isFinite(capacityNum) && capacityNum > 0
      ? Math.round((capacityNum * bandSpan) / 100)
      : 0;
  const isBasecase = draft.retrofitPackage === "Basecase";

  function renderNumericParam(key: SimulationInputParameterKey) {
    const param = PARAM_BY_KEY.get(key);
    if (!param || param.kind !== "input") return null;
    return (
      <NumericField
        key={param.key}
        id={`simulation-${param.key}`}
        label={param.label}
        value={draft[param.key] ?? ""}
        unit={param.unit}
        readOnly={param.readOnly}
        onChange={(next) => updateField(param.key, next)}
      />
    );
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) handleClose();
      }}
    >
      <DialogContent
        size="lg"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        {/* Header + live parameter strip */}
        <div className="flex shrink-0 flex-col gap-3 border-b border-(--border-subtle) px-5 pt-4 pb-3.5">
          <div className="flex items-start gap-3 pr-8">
            <span
              aria-hidden="true"
              className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
            >
              {editing ? (
                <SlidersHorizontal className="size-4" />
              ) : (
                <FlaskConical className="size-4" />
              )}
            </span>
            <DialogHeader className="gap-0.5 pr-0">
              <div className="flex items-center gap-2">
                <DialogTitle className="text-base leading-tight">
                  {editing ? "Edit experiment" : "New experiment"}
                </DialogTitle>
                {editing ? (
                  <Badge variant="neutral" size="xs">
                    Editing
                  </Badge>
                ) : null}
              </div>
              <DialogDescription className="text-xs leading-normal text-(--text-muted)">
                {editing
                  ? "Adjust scenario, battery sizing, or grid constraints for this experiment."
                  : "Configure the planning scenario, storage bounds, and grid contract."}
              </DialogDescription>
            </DialogHeader>
          </div>

          <div
            aria-label="Live configuration summary"
            className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle)/60 px-3 py-1.5 text-[11px] tabular-nums text-(--text-soft)"
          >
            <span
              aria-hidden="true"
              className="size-1.5 shrink-0 rounded-full bg-(--interactive-primary-bg)"
            />
            <span>{draft.year}</span>
            <span aria-hidden="true" className="text-(--border-strong)">·</span>
            <span>PV ×{formatCompactNumber(draft.pvFactor, "1")}</span>
            <span aria-hidden="true" className="text-(--border-strong)">·</span>
            <span>BESS {formatCompactNumber(draft.batteryCapacity)} kWh</span>
            <span aria-hidden="true" className="text-(--border-strong)">·</span>
            <span>
              SoC {Math.round(socMinPct)}–{Math.round(socMaxPct)}%
            </span>
            <span aria-hidden="true" className="text-(--border-strong)">·</span>
            <span>Contract {formatCompactNumber(draft.powerContract)} kW</span>
          </div>
        </div>

        {/* Scrollable body */}
        <form
          id="experiment-scenario-form"
          className="flex min-h-0 flex-1 flex-col"
          onSubmit={(event) => {
            event.preventDefault();
            if (target && target.value === "") return;
            handleCreate();
          }}
        >
        <DialogBody className="m-0 flex max-h-[calc(100dvh-15rem)] flex-col gap-3.5 px-5 py-4">
          {/* Card 1: Scenario & target */}
          <section className="flex flex-col gap-3 rounded-[10px] border border-(--border-subtle) bg-(--surface-bg) p-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Target className="size-3.5 text-(--accent-text)" aria-hidden="true" />
                <Text as="h3" variant="eyebrow" className="text-[11px] text-(--text-soft)">
                  Scenario
                </Text>
              </div>
              {target?.locked ? (
                <Text as="span" size="xs" tone="muted" className="text-[11px]">
                  Target locked to saved runs
                </Text>
              ) : null}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <Field className="gap-1.5">
                  <FieldLabel htmlFor="simulation-description" className="text-xs font-medium text-(--text-soft)">
                    Description
                  </FieldLabel>
                  <Input
                    id="simulation-description"
                    value={draft.description}
                    onChange={(event) => updateField("description", event.target.value)}
                    placeholder="Enter the experiment description"
                    className="h-8 rounded-[7px] text-xs"
                  />
                </Field>
              </div>

              {target ? (
                <div className="sm:col-span-2">
                  <Field className="gap-1.5">
                    <FieldLabel htmlFor="experiment-target" className="text-xs font-medium text-(--text-soft)">
                      Building or community
                    </FieldLabel>
                    <Select value={target.value} onValueChange={target.onChange} disabled={target.locked}>
                      <SelectTrigger
                        id="experiment-target"
                        aria-label="Experiment target"
                        className="h-8 rounded-[7px] text-xs"
                      >
                        <SelectValue placeholder="Choose a building or community" />
                      </SelectTrigger>
                      <SelectContent>
                        {target.options.map((option) => (
                          <SelectItem key={option.value} value={option.value}>
                            {option.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </Field>
                </div>
              ) : null}

              <Field className="gap-1.5">
                <FieldLabel htmlFor="simulation-year" className="text-xs font-medium text-(--text-soft)">
                  Year
                </FieldLabel>
                <Select value={draft.year} onValueChange={(next) => updateField("year", next)}>
                  <SelectTrigger id="simulation-year" aria-label="Year" className="h-8 rounded-[7px] font-mono text-xs tabular-nums">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {YEAR_OPTIONS.map((option) => (
                      <SelectItem key={option} value={option} className="font-mono text-xs tabular-nums">
                        {option}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <Field className="gap-1.5">
                <FieldLabel className="text-xs font-medium text-(--text-soft)">
                  Add thermal demand?
                </FieldLabel>
                <ToggleGroup
                  type="single"
                  size="sm"
                  equalWidth
                  value={draft.isThermal}
                  onValueChange={(next) => {
                    if (next) updateField("isThermal", next);
                  }}
                  aria-label="Add thermal demand?"
                  className="h-8 w-full"
                >
                  {THERMAL_OPTIONS.map((option) => (
                    <ToggleGroupItem key={option} value={option} className="text-xs">
                      {option}
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>
              </Field>

              <Field className="gap-1.5">
                <FieldLabel className="text-xs font-medium text-(--text-soft)">
                  Retrofit package
                </FieldLabel>
                <ToggleGroup
                  type="single"
                  size="sm"
                  equalWidth
                  value={draft.retrofitPackage}
                  onValueChange={(next) => {
                    if (next) updateField("retrofitPackage", next);
                  }}
                  aria-label="Retrofit package"
                  className="h-8 w-full"
                >
                  {RETROFIT_OPTIONS.map((option) => (
                    <ToggleGroupItem key={option} value={option} className="text-xs">
                      {option}
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>
              </Field>

              <Field className="gap-1.5">
                <FieldLabel htmlFor="simulation-status" className="text-xs font-medium text-(--text-soft)">
                  Experiment status
                </FieldLabel>
                <Select value={draft.status} onValueChange={(next) => updateField("status", next)}>
                  <SelectTrigger
                    id="simulation-status"
                    aria-label="Experiment status"
                    className="h-8 rounded-[7px] text-xs capitalize"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {STATUS_OPTIONS.map((option) => (
                      <SelectItem key={option} value={option} className="text-xs capitalize">
                        {option}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <div className={cn("sm:col-span-2 transition-opacity duration-150", isBasecase && "opacity-75 focus-within:opacity-100")}>
                <Field className="gap-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <FieldLabel
                      htmlFor="simulation-retrofitParameters"
                      className="text-xs font-medium text-(--text-soft)"
                    >
                      Retrofit parameters
                    </FieldLabel>
                    <span className="font-mono text-[11px] text-(--text-muted)">
                      REXT, RINT, UWIN, INFRATE
                    </span>
                  </div>
                  <Input
                    id="simulation-retrofitParameters"
                    value={draft.retrofitParameters}
                    onChange={(event) => updateField("retrofitParameters", event.target.value)}
                    className="h-8 rounded-[7px] font-mono text-xs tabular-nums"
                  />
                </Field>
              </div>
            </div>
          </section>

          {/* Card 2: PV & Battery sizing */}
          <section className="flex flex-col gap-3 rounded-[10px] border border-(--border-subtle) bg-(--surface-bg) p-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <BatteryCharging className="size-3.5 text-(--accent-text)" aria-hidden="true" />
                <Text as="h3" variant="eyebrow" className="text-[11px] text-(--text-soft)">
                  PV &amp; battery sizing
                </Text>
              </div>
              <span className="rounded-[5px] bg-(--surface-subtle) px-2 py-0.5 text-[11px] tabular-nums text-(--text-muted)">
                {usableKwh} kWh usable
              </span>
            </div>

            <div className="grid grid-cols-2 gap-x-3 gap-y-2.5 sm:grid-cols-3">
              {SIZING_KEYS.map(renderNumericParam)}
            </div>
          </section>

          {/* Card 3: State of charge & grid */}
          <section className="flex flex-col gap-3 rounded-[10px] border border-(--border-subtle) bg-(--surface-bg) p-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Zap className="size-3.5 text-(--accent-text)" aria-hidden="true" />
                <Text as="h3" variant="eyebrow" className="text-[11px] text-(--text-soft)">
                  State of charge &amp; grid
                </Text>
              </div>
              <span className="text-[11px] tabular-nums text-(--text-muted)">
                Window {Math.round(socMinPct)}% – {Math.round(socMaxPct)}%
              </span>
            </div>

            {/* Visual SoC operating band */}
            <div className="flex flex-col gap-1">
              <div
                aria-hidden="true"
                className="relative h-1.5 w-full overflow-hidden rounded-full bg-(--surface-subtle)"
              >
                <div
                  className="absolute inset-y-0 rounded-full bg-(--interactive-primary-bg) transition-[left,width] duration-150 ease-out motion-reduce:transition-none"
                  style={{ left: `${bandStart}%`, width: `${bandSpan}%` }}
                />
                <div
                  className="absolute inset-y-0 w-0.5 bg-(--text-default)/70 transition-[left] duration-150 ease-out motion-reduce:transition-none"
                  style={{ left: `${socLastPct}%` }}
                />
              </div>
              <div className="flex items-center justify-between text-[11px] tabular-nums text-(--text-muted)">
                <span>0%</span>
                <span>Target end {Math.round(socLastPct)}%</span>
                <span>100%</span>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-x-3 gap-y-2.5 sm:grid-cols-3">
              {SOC_AND_GRID_KEYS.map(renderNumericParam)}
            </div>
          </section>

          {/* Section 4: Advanced options */}
          <Accordion
            variant="separated"
            items={[
              {
                value: "advanced",
                title: "Advanced options",
                content: (
                  <div className="flex flex-col gap-3 pt-1">
                    <Text size="xs" tone="muted" leading="relaxed">
                      Optional overrides for battery ramp rate, initial state of charge, and weather station input.
                    </Text>
                    <div className="grid gap-3 sm:grid-cols-3">
                      {renderNumericParam("batteryRamp")}
                      {renderNumericParam("socInit")}
                      <Field className="gap-1.5">
                        <FieldLabel
                          htmlFor="simulation-weatherStation"
                          className="truncate text-xs font-medium text-(--text-soft)"
                        >
                          Weather station
                        </FieldLabel>
                        <Select
                          value={draft.weatherStation ?? DEFAULT_SIMULATION_DRAFT.weatherStation}
                          onValueChange={(next) => updateField("weatherStation", next)}
                        >
                          <SelectTrigger
                            id="simulation-weatherStation"
                            aria-label="Weather station"
                            className="h-8 rounded-[7px] text-xs"
                          >
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {NL_WEATHER_STATIONS.map((station) => (
                              <SelectItem key={station} value={station} className="text-xs">
                                {station}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </Field>
                    </div>
                  </div>
                ),
              },
            ]}
          />
        </DialogBody>

        {/* Footer */}
        <DialogFooter className="flex-row items-center justify-between border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3 sm:justify-between">
          <div>
            {!editing ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  const base = initialDraft ?? DEFAULT_SIMULATION_DRAFT;
                  setDraft({ ...base, retrofitPackage: normalizeRetrofitPackage(base.retrofitPackage) });
                }}
                className="h-7 gap-1.5 rounded-[7px] px-2 text-xs text-(--text-muted) hover:text-(--text-default) [&_svg]:size-3.5"
              >
                <RotateCcw aria-hidden="true" />
                Reset defaults
              </Button>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleClose}
              className="h-8 rounded-[7px] px-3 text-xs"
            >
              Cancel
            </Button>
            <Button
              type="submit"
              size="sm"
              disabled={target ? target.value === "" : false}
              className="h-8 gap-1.5 rounded-[7px] px-3.5 text-xs [&_svg]:size-3.5"
            >
              {editing ? null : <Plus aria-hidden="true" />}
              {editing ? "Save" : "Create"}
            </Button>
          </div>
        </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
