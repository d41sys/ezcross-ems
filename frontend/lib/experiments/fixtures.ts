/**
 * DigiRES — Experiments redesign
 * Fixture data, extracted verbatim from the approved prototype
 * (`project/Experiments Wireframes.dc.html`).
 */

export type SiteId = 'innova' | 'befo' | 'house' | 'cth' | 'bengt' | 'thor';

/** Default selection on entering the setup view. */
export const DEFAULT_SITE: SiteId = 'befo';

/** Map pin coordinates [lon, lat] — must stay in sync with `site-map.html`. */
export const SITE_COORDS: Record<SiteId, [number, number]> = {
  innova: [4.31, 52.08],
  befo: [5.66, 51.48],
  house: [5.48, 51.44],
  cth: [11.97, 57.69],
  bengt: [12.23, 59.03],
  thor: [5.5, 50.97],
};

/* ──────────────────────── optimisation objective ──────────────────────── */

export type Objective = 'selfutil' | 'cost' | 'peak' | 'co2';

/** Single-select by design: one primary target, the others report as KPIs.
 *  (The user asked; the answer was recorded as intentional.) */
export const OBJECTIVES: { id: Objective; label: string }[] = [
  { id: 'selfutil', label: 'Self-util.' },
  { id: 'cost', label: 'Cost' },
  { id: 'peak', label: 'Peak' },
  { id: 'co2', label: 'CO₂' },
];

export const DEFAULT_FORECAST_MODEL = 'TiDE';
export const DEFAULT_MIP_GAP = '0.5 %';
