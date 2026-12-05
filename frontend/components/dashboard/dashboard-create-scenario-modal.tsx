"use client";

import { useState, type ReactNode } from "react";
import { Plus } from '@/components/ui/solar-icons';
import {
  Accordion,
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
  FieldLegend,
  FieldSet,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from "@/components/ui";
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
  { kind: "input", key: "pvFactor", label: "PV factor", layout: "row" },
  { kind: "input", key: "batteryCapacity", label: "Battery capacity (kWh)", layout: "row" },
  { kind: "input", key: "batteryScale", label: "Battery factor", layout: "row" },
  { kind: "input", key: "batteryCycle", label: "Battery cycle", layout: "row" },
  { kind: "input", key: "batteryUse", label: "Bat. use (%)", layout: "row" },
  { kind: "input", key: "socMax", label: "Battery SoC max (%)", layout: "row" },
  { kind: "input", key: "socMin", label: "Battery SoC min (%)", layout: "row" },
  { kind: "input", key: "socLast", label: "Battery SoC last (%)", layout: "row", readOnly: true },
  { kind: "input", key: "powerContract", label: "Power contract (kW)", layout: "row" },
  { kind: "input", key: "batteryRate", label: "Pess limit (kW)", layout: "row" },
  { kind: "input", key: "chargeEff", label: "Efficiency charge (%)", layout: "row" },
  { kind: "input", key: "dischargeEff", label: "Efficiency discharge (%)", layout: "row" },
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

/**
 * Scenario section: description on top, the selects paired in the 2-column grid, then the
 * remaining full-width text inputs. Battery/grid figures are the "row" inputs.
 */
const SCENARIO_PARAMETERS = [
  ...BASE_SIMULATION_PARAMETERS.filter((parameter) => parameter.key === "description"),
  ...BASE_SIMULATION_PARAMETERS.filter((parameter) => parameter.kind === "select"),
  ...BASE_SIMULATION_PARAMETERS.filter(
    (parameter) => parameter.kind === "input" && parameter.layout === "full" && parameter.key !== "description",
  ),
];
const BATTERY_PARAMETERS = BASE_SIMULATION_PARAMETERS.filter(
  (parameter) => parameter.kind === "input" && parameter.layout === "row",
);

function ParameterGrid({ children }: { children: ReactNode }) {
  return <div className="grid gap-4 sm:grid-cols-2">{children}</div>;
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
  const [draft, setDraft] = useState<SimulationDraft>(initialDraft ?? DEFAULT_SIMULATION_DRAFT);
  // Reset the draft when the modal opens or a new initialDraft arrives ("adjust state in render").
  const [prevOpen, setPrevOpen] = useState(open);
  const [prevInitialDraft, setPrevInitialDraft] = useState(initialDraft);
  if (prevOpen !== open || prevInitialDraft !== initialDraft) {
    setPrevOpen(open);
    setPrevInitialDraft(initialDraft);
    if (open) setDraft(initialDraft ?? DEFAULT_SIMULATION_DRAFT);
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

  function renderParameter(parameter: SimulationParameter) {
    const id = `simulation-${parameter.key}`;
    const value = draft[parameter.key] ?? "";

    if (parameter.kind === "select") {
      return (
        <Field key={parameter.key}>
          <FieldLabel htmlFor={id}>{parameter.label}</FieldLabel>
          <Select value={value} onValueChange={(next) => setDraft((current) => ({ ...current, [parameter.key]: next }))}>
            <SelectTrigger id={id} aria-label={parameter.label}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {parameter.options.map((option) => (
                // Rows match the h-10 trigger so the panel reads as a continuation of the field.
                <SelectItem key={option} value={option} className="min-h-10">
                  {option}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
      );
    }

    return (
      <div key={parameter.key} className={parameter.layout === "full" ? "sm:col-span-2" : undefined}>
        <Input
          id={id}
          label={parameter.label}
          value={value}
          onChange={(event) => setDraft((current) => ({ ...current, [parameter.key]: event.target.value }))}
          placeholder={parameter.placeholder}
          readOnly={parameter.readOnly}
          inputMode={parameter.layout === "row" ? "decimal" : undefined}
          className={parameter.layout === "row" ? "text-numeric" : undefined}
        />
      </div>
    );
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) handleClose(); }}>
      <DialogContent size="lg">
        <DialogHeader>
          <Text variant="eyebrow">Experiment setup</Text>
          <DialogTitle>{editing ? "Edit experiment" : "New experiment"}</DialogTitle>
          <DialogDescription>Configure the planning scenario before adding it to the list.</DialogDescription>
        </DialogHeader>

        {/* Only the fields scroll; `-m-1 p-1` keeps the 3px focus halo of edge fields unclipped. */}
        <DialogBody className="-m-1 flex flex-col gap-6 p-1">
          {target ? (
            <FieldSet>
              <FieldLegend>Target</FieldLegend>
              <Field>
                <FieldLabel htmlFor="experiment-target">Building or community</FieldLabel>
                <Select value={target.value} onValueChange={target.onChange} disabled={target.locked}>
                  <SelectTrigger id="experiment-target" aria-label="Experiment target">
                    <SelectValue placeholder="Choose a building or community" />
                  </SelectTrigger>
                  <SelectContent>
                    {target.options.map((option) => (
                      <SelectItem key={option.value} value={option.value} className="min-h-10">
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </FieldSet>
          ) : null}
          <FieldSet>
            <FieldLegend>Scenario</FieldLegend>
            <ParameterGrid>{SCENARIO_PARAMETERS.map(renderParameter)}</ParameterGrid>
          </FieldSet>

          <FieldSet>
            <FieldLegend>Battery and grid</FieldLegend>
            <ParameterGrid>{BATTERY_PARAMETERS.map(renderParameter)}</ParameterGrid>
          </FieldSet>

          <Accordion
            variant="separated"
            items={[
              {
                value: "advanced",
                title: "Advanced options",
                content: (
                  <div className="flex flex-col gap-4">
                    <Text variant="small" leading="relaxed">
                      Optional overrides for battery ramp, initial SoC and weather input.
                    </Text>
                    <ParameterGrid>{ADVANCED_SIMULATION_PARAMETERS.map(renderParameter)}</ParameterGrid>
                  </div>
                ),
              },
            ]}
          />
        </DialogBody>

        <DialogFooter>
          <Button type="button" variant="secondary" onClick={handleClose}>
            Cancel
          </Button>
          <Button type="button" onClick={handleCreate} disabled={target ? target.value === "" : false}>
            {editing ? null : <Plus aria-hidden="true" />}
            {editing ? "Save" : "Create"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
