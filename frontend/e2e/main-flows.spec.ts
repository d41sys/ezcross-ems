import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'
import { expect, test as base, type Locator, type Page } from '@playwright/test'

/**
 * The main flows of the app on real data, from sign-in to export. Run them with `scripts/smoke.sh`:
 * it starts the backend, worker and agent server they need. A flow that fails here is broken in the app.
 */

const API = `${process.env.E2E_API_URL ?? 'http://localhost:8000'}/api/v1`
const EMAIL = process.env.E2E_DEMO_EMAIL ?? 'demo@digires.eu'
const PASSWORD = process.env.E2E_DEMO_PASSWORD ?? 'demo1234'
const SCHEDULE = 'Smoke: every minute'
/** The scheduler looks for due schedules every five minutes. */
const SCHEDULE_WAIT_MS = 330_000

interface Named {
  id: number
  name: string
}

interface Site {
  envId: number
  buildingId: number
}

interface Run {
  id: number
  status: string
  error_message: string | null
  result_summary: Record<string, { kpis: Record<string, number>; series: Record<string, number[]> }> | null
}

interface Experiment {
  id: number
  status: string
  error_message: string | null
}

interface Schedule extends Named {
  created_at: string
  last_run_experiment_id: number | null
}

interface CallOptions {
  method?: string
  body?: unknown
  /** Token of the caller; the demo user when left out. */
  as?: string
}

let token = ''

/** Every flow starts signed in as the demo user; sign-in itself has a limit per minute. */
const test = base.extend({
  storageState: async ({}, provide, testInfo) => provide(sessionFile(testInfo.project.outputDir)),
})

const sessionFile = (outputDir: string) => path.join(outputDir, 'demo-session.json')

async function send(
  route: string,
  { method = 'GET', body, as = token }: CallOptions = {},
): Promise<{ status: number; data: unknown }> {
  const form = body instanceof FormData
  const response = await fetch(`${API}${route}`, {
    method,
    headers: { Authorization: `Bearer ${as}`, ...(body && !form ? { 'Content-Type': 'application/json' } : {}) },
    body: form ? body : body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  return { status: response.status, data: text ? JSON.parse(text) : null }
}

async function call<T = Named>(route: string, options: CallOptions = {}): Promise<T> {
  const { status, data } = await send(route, options)
  if (status >= 400) throw new Error(`${options.method ?? 'GET'} ${route} → ${status}: ${JSON.stringify(data)}`)
  return data as T
}

async function getToken(email: string, password: string): Promise<string> {
  return (await call<{ access_token: string }>('/auth/login', { method: 'POST', body: { email, password }, as: '' })).access_token
}

/** One year of hourly values, `kw` per hour of the day. */
function yearCsv(year: number, kw: (hour: number) => number): string {
  const start = Date.UTC(year, 0, 1)
  const hours = (Date.UTC(year + 1, 0, 1) - start) / 3_600_000
  const rows = Array.from({ length: hours }, (_, i) => `${new Date(start + i * 3_600_000).toISOString().slice(0, 19)},${kw(i % 24)}`)
  return ['timestamp,kw', ...rows].join('\n')
}

/** 120 days around 100 kW: enough history for every forecast model. */
function loadCsv(): string {
  const rows = Array.from({ length: 120 * 24 }, (_, i) => {
    const wave = Math.sin(((i % 24) / 24) * 2 * Math.PI)
    return `${new Date(Date.UTC(2025, 0, 1) + i * 3_600_000).toISOString().slice(0, 19)},${(100 + 10 * wave).toFixed(2)}`
  })
  return ['timestamp,load_kw', ...rows].join('\n')
}

const csvFile = (name: string, text: string) => ({ name, mimeType: 'text/csv', buffer: Buffer.from(text) })

function csvForm(text: string, name = 'data.csv', fields: Record<string, string> = {}): FormData {
  const form = new FormData()
  form.append('file', new File([text], name, { type: 'text/csv' }))
  for (const [key, value] of Object.entries(fields)) form.append(key, value)
  return form
}

async function uploadDataset(name: string): Promise<number> {
  return (await call('/datasets', { method: 'POST', body: csvForm(loadCsv(), `${name}.csv`, { name, category: 'DEMAND' }) })).id
}

async function createSite(
  name: string,
  profiles: { demand?: string; pv?: string } = {},
): Promise<Site> {
  const envId = (await call('/environments', { method: 'POST', body: { name } })).id
  const buildingId = (
    await call(`/environments/${envId}/buildings`, {
      method: 'POST',
      body: { name: `${name} building`, building_type: 'OFFICE', floor_area_m2: 100 },
    })
  ).id
  for (const [kind, text] of Object.entries(profiles)) {
    await call(`/buildings/${buildingId}/profiles/${kind}`, { method: 'POST', body: csvForm(text) })
  }
  return { envId, buildingId }
}

/** An experiment of the site editor: the building with a 40 kWh / 20 kW battery. */
function simulationRow(site: Site, description = 'Smoke', year = 2025): Record<string, unknown> {
  return {
    id: '1', description, year: String(year), isThermal: '0', pvFactor: '1',
    batteryCapacity: '40', batteryScale: '1', batteryCycle: '1', batteryUse: '100', batteryRate: '20',
    socMin: '20', socMax: '90', socLast: '50', powerContract: '500', chargeEff: '95', dischargeEff: '95',
    scopeKind: 'building', scopeId: site.buildingId,
  }
}

/** Starts the run the site editor would start for that experiment. */
async function runSite(site: Site, algorithm = 'TROEF Building Model', year = 2025): Promise<Run> {
  const snapshot = {
    scope: { kind: 'building', id: site.buildingId, buildingIds: [site.buildingId] },
    simulation_rows: [simulationRow(site, 'Smoke', year)],
  }
  return call(`/environments/${site.envId}/runs`, {
    method: 'POST',
    body: { algorithm, selected_simulation_ids: ['1'], input_metadata_snapshot: snapshot },
  })
}

async function createForecastTask(name: string, settings: object = {}): Promise<number> {
  const datasetId = await uploadDataset(name)
  const { id } = await call('/forecast-tasks', {
    method: 'POST',
    body: { name, forecast_type: 'electric_demand', dataset_id: datasetId, target_column: 'load_kw', timestamp_column: 'timestamp' },
  })
  await call(`/forecast-tasks/${id}/profile`, { method: 'POST', body: {} })
  const task = await call<{ advanced_config: object }>(`/forecast-tasks/${id}`)
  await call(`/forecast-tasks/${id}`, {
    method: 'PATCH',
    body: { model_id: 'seasonal_naive', advanced_config: { ...task.advanced_config, horizon_hours: 24, ...settings } },
  })
  return id
}

async function waitForExperiment(id: number): Promise<Experiment> {
  let experiment: Experiment | undefined
  await expect
    .poll(async () => (experiment = await call<Experiment>(`/experiments/${id}`)).status, {
      timeout: 180_000,
      message: `experiment ${id} never finished`,
    })
    .toMatch(/completed|failed|cancelled/i)
  return experiment!
}

async function taskRunIds(taskId: number): Promise<number[]> {
  return (await call<{ experiment_id: number }[]>(`/forecast-tasks/${taskId}/runs`)).map((run) => run.experiment_id)
}

async function signIn(page: Page, email = EMAIL, password = PASSWORD): Promise<void> {
  await page.goto('/auth/login', { waitUntil: 'networkidle' })
  await page.getByLabel('Email', { exact: true }).fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
}

async function openDiagram(page: Page, envId: number, building: string): Promise<Locator> {
  await page.goto(`/environments/${envId}`)
  await page.getByRole('radio', { name: 'Diagram' }).click()
  const node = page.locator('.react-flow__node').filter({ hasText: building }).first()
  await expect(node).toBeVisible()
  // The canvas glides to its first fit; a drag before that lands somewhere else.
  await expect(async () => {
    const before = await node.boundingBox()
    await page.waitForTimeout(400)
    expect(await node.boundingBox()).toEqual(before)
  }).toPass()
  return node
}

async function drag(page: Page, node: Locator): Promise<string> {
  const position = () => node.evaluate((element) => (element as HTMLElement).style.transform)
  const before = await position()
  const box = (await node.boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width / 2 + 90, box.y + box.height / 2 + 70, { steps: 12 })
  await page.mouse.up()
  expect(await position(), 'the building did not move').not.toBe(before)
  return position()
}

// These flows leave sites, users and a schedule behind, so they only run on the throwaway stack.
test.skip(!process.env.SMOKE_PG_CONTAINER, 'run with scripts/smoke.sh')
test.use({ actionTimeout: 20_000, viewport: { width: 1440, height: 900 } })

// Runs again after every failed flow, because Playwright then starts a new worker.
test.beforeAll(async ({ browser }, testInfo) => {
  test.setTimeout(120_000)
  const file = sessionFile(testInfo.project.outputDir)
  if (!existsSync(file)) {
    const context = await browser.newContext({ baseURL: testInfo.project.use.baseURL, storageState: undefined })
    const page = await context.newPage()
    await signIn(page)
    // The first page of a cold stack is slow.
    await expect(page).toHaveURL(/\/dashboard/, { timeout: 60_000 })
    await context.storageState({ path: file })
    await context.close()
  }
  const context = await browser.newContext({ baseURL: testInfo.project.use.baseURL, storageState: file })
  const session = await context.request.get('/api/auth/session')
  token = ((await session.json()) as { user: { accessToken: string } }).user.accessToken
  await context.close()
  // Created first, so that the scheduler has its five minutes while the other flows run.
  const schedules = await call<Schedule[]>('/schedules')
  if (!schedules.some((schedule) => schedule.name === SCHEDULE)) {
    await call('/schedules', {
      method: 'POST',
      body: {
        name: SCHEDULE,
        interval_seconds: 60,
        template_config: {
          service: 'forecasting', engine_id: 'innova', dataset_id: await uploadDataset('smoke-schedule'),
          target_column: 'load_kw', covariate_columns: [], algorithm_ids: ['seasonal_naive'], kpi_ids: ['rmse', 'mae'],
          forecast_horizon_days: 1, model_selection: {},
        },
      },
    })
  }
})

test.beforeEach(() => {
  test.setTimeout(240_000)
})

test('Sign in: a wrong password is explained, the right one opens the dashboard', async ({ page }) => {
  await page.context().clearCookies()
  await signIn(page, EMAIL, 'wrong-password')
  await expect(page.getByText(/don.t match an account/i)).toBeVisible()
  await signIn(page)
  await expect(page).toHaveURL(/\/dashboard/)
})

test('Site editor: a new site, building and battery are still there after a reload', async ({ page }) => {
  const name = `Smoke editor ${Date.now()}`
  await page.goto('/environments')
  await page.getByRole('button', { name: /new environment/i }).first().click()
  await page.getByLabel('Environment name').fill(name)
  await page.getByRole('button', { name: 'Create environment' }).click()
  await expect(page).toHaveURL(/\/environments\/\d+/)
  await page.getByRole('radio', { name: 'Diagram' }).click()
  await page.locator('.react-flow__pane').click({ button: 'right', position: { x: 200, y: 450 } })
  await page.getByRole('menuitem', { name: 'Add building here' }).click()
  const selection = page.getByRole('complementary', { name: 'Selection' })
  await selection.getByRole('button', { name: 'Add asset' }).click()
  await page.getByRole('menuitem', { name: /battery/i }).first().click()
  const envId = Number(/environments\/(\d+)/.exec(page.url())![1])
  const buildings = () => call<Named[]>(`/environments/${envId}/buildings`)
  await expect.poll(async () => (await buildings()).length).toBe(1)
  const building = (await buildings())[0]

  const node = await openDiagram(page, envId, building.name)
  const moved = await drag(page, node)
  await page.waitForTimeout(2_000)
  await openDiagram(page, envId, building.name)
  expect(await node.evaluate((element) => (element as HTMLElement).style.transform)).toBe(moved)
  await node.click()
  await expect(selection.getByRole('region', { name: 'Energy assets' })).toContainText(/battery/i)
})

test('Site editor: moving a building and leaving at once keeps the move', async ({ page }) => {
  const { envId } = await createSite('Smoke move')
  const node = await openDiagram(page, envId, 'Smoke move building')
  const moved = await drag(page, node)
  await page.getByRole('navigation', { name: 'Open tabs' }).getByRole('link').first().click()
  await expect(page).not.toHaveURL(new RegExp(`/environments/${envId}`))
  await openDiagram(page, envId, 'Smoke move building')
  expect(await node.evaluate((element) => (element as HTMLElement).style.transform), 'the move was lost').toBe(moved)
})

test('Site editor: deleting a building asks first and says how many experiments are lost', async ({ page }) => {
  const { envId, buildingId } = await createSite('Smoke delete')
  await call(`/environments/${envId}/simulations`, { method: 'POST', body: { name: 'Kept', building_id: buildingId } })
  const node = await openDiagram(page, envId, 'Smoke delete building')
  const dialog = page.getByRole('dialog', { name: 'Delete building?' })
  await node.click()
  await page.keyboard.press('Backspace')
  await expect(dialog).toContainText('1 experiment is deleted')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()
  await expect(node).toBeVisible()
  expect((await send(`/buildings/${buildingId}`)).status, 'Cancel deleted the building').toBe(200)

  await node.click()
  await page.keyboard.press('Delete')
  await dialog.getByRole('button', { name: 'Delete building' }).click()
  await expect(dialog).toBeHidden()
  await expect(node).toBeHidden()
  expect(await call<unknown[]>(`/environments/${envId}/simulations`)).toEqual([])
})

test('Site files: an uploaded file is still listed after a building is moved', async ({ page }) => {
  const { envId } = await createSite('Smoke files')
  const node = await openDiagram(page, envId, 'Smoke files building')
  await call(`/environments/${envId}/files/demand`, { method: 'POST', body: csvForm(yearCsv(2025, () => 123)) })
  await drag(page, node)
  await page.waitForTimeout(2_000)
  const files = await call(`/environments/${envId}/files`)
  expect(JSON.stringify(files), 'the uploaded file is gone').toContain('data.csv')
})

test('Site files: a run uses the demand file uploaded for the site', async () => {
  const site = await createSite('Smoke site demand')
  const file = await call(`/environments/${site.envId}/files/demand`, { method: 'POST', body: csvForm(yearCsv(2025, () => 123)) })
  // A run of the whole site, not of one building: those read the site's own files.
  const row = { ...simulationRow(site), scopeKind: undefined, scopeId: undefined }
  const run = await call<Run>(`/environments/${site.envId}/runs`, {
    method: 'POST',
    body: {
      algorithm: 'TROEF Building Model',
      selected_simulation_ids: ['1'],
      input_metadata_snapshot: { asset_files: { electricity_demand_csv: file }, simulation_rows: [row] },
    },
  })
  expect(run.error_message).toBeNull()
  expect(new Set(run.result_summary!['1'].series.demand)).toEqual(new Set([123]))
})

test('Building profiles: each year is stored, shown and used by its own run', async ({ page }) => {
  const years = [[2024, 9], [2025, 123]] as const
  const site = await createSite('Smoke profiles')
  const node = await openDiagram(page, site.envId, 'Smoke profiles building')
  await node.click()
  const selection = page.getByRole('complementary', { name: 'Selection' })
  await selection.getByRole('button', { name: 'Building settings' }).click()
  const demand = selection.getByRole('group', { name: 'Demand profile' })
  await demand.getByRole('radio', { name: 'Upload file' }).click()
  // Oldest first: the panel names the latest year.
  for (const [year, kw] of years) {
    await selection.getByLabel('Upload demand profile').setInputFiles(csvFile(`demand-${year}.csv`, yearCsv(year, () => kw)))
    await expect(selection.getByText(new RegExp(`Stored ${year} profile`))).toBeVisible()
  }
  for (const [year, kw] of years) {
    await call(`/buildings/${site.buildingId}/profiles/pv`, { method: 'POST', body: csvForm(yearCsv(year, () => 0)) })
    const run = await runSite(site, undefined, year)
    expect(run.error_message).toBeNull()
    expect(new Set(run.result_summary!['1'].series.demand), `demand of the ${year} run`).toEqual(new Set([kw]))
  }
})

test('Library: a dataset can be uploaded, previewed and deleted', async ({ page }) => {
  const name = `smoke-library-${Date.now()}`
  await page.goto('/dashboard/library/datasets')
  await page.getByRole('button', { name: 'Upload dataset' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Upload dataset' })
  await dialog.locator('input[type=file]').setInputFiles(csvFile(`${name}.csv`, loadCsv()))
  await dialog.getByRole('button', { name: 'Upload', exact: true }).click()
  await page.getByRole('button', { name: `Preview ${name}` }).click()
  await expect(page.getByRole('cell', { name: '107.07' }).first()).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: `Delete ${name}` }).click()
  await page.getByRole('dialog', { name: 'Delete dataset' }).getByRole('button', { name: /^delete/i }).click()
  await expect(page.getByRole('button', { name: `Delete ${name}` })).toHaveCount(0)
})

test('Library: deleting a dataset in use says what uses it', async ({ page }) => {
  const name = `smoke-used-${Date.now()}`
  await createForecastTask(name)
  await page.goto('/dashboard/library/datasets')
  await page.getByRole('button', { name: `Delete ${name}` }).click()
  const dialog = page.getByRole('dialog', { name: 'Delete dataset' })
  await dialog.getByRole('button', { name: /^delete/i }).click()
  await expect(page.getByText(/used by|in use|forecast task/i).first(), 'nothing says what uses the dataset').toBeVisible()
})

test('Run a site: the page and the run agree, and the Excel file holds the same KPIs', async ({ page }) => {
  const site = await createSite('Smoke run', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, (hour) => (hour >= 10 && hour < 16 ? 7 : 0)) })
  const node = await openDiagram(page, site.envId, 'Smoke run building')
  await node.click()
  await page.getByRole('button', { name: 'New experiment' }).first().click()
  await page.getByRole('button', { name: 'New experiment' }).last().click()
  const dialog = page.getByRole('dialog', { name: 'New experiment' })
  await dialog.getByRole('combobox', { name: 'Year' }).click()
  await page.getByRole('option', { name: '2025' }).click()
  for (const [field, value] of [['Battery capacity', '40'], ['Pess limit', '20'], ['Power contract', '500']]) {
    await dialog.getByRole('textbox', { name: field, exact: true }).fill(value)
  }
  await dialog.getByRole('button', { name: 'Create' }).click()
  await page.getByRole('button', { name: /run 1 experiment/i }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Run', exact: true }).click()
  await expect(page).toHaveURL(/run_id=\d+/, { timeout: 60_000 })

  const runId = Number(/run_id=(\d+)/.exec(page.url())![1])
  const run: Run = await call(`/environments/${site.envId}/runs/${runId}`)
  const [rowId, { kpis, series }] = Object.entries(run.result_summary!)[0]
  expect(new Set(series.demand)).toEqual(new Set([123]))
  expect(series.pv.slice(8, 18)).toEqual([0, 0, 7, 7, 7, 7, 7, 7, 0, 0])
  await page.getByRole('button', { name: /KPIs/ }).first().click()
  await expect(page.getByRole('dialog')).toContainText(Math.round(kpis.cost).toLocaleString('en-US'))
  await page.keyboard.press('Escape')

  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download Excel' }).click()
  const file = test.info().outputPath('run.xlsx')
  await (await download).saveAs(file)
  const script = 'import json,sys,openpyxl; b=openpyxl.load_workbook(sys.argv[1]); print(json.dumps([[str(c) for c in r] for r in b["KPIs"].values]))'
  const cells = execFileSync('uv', ['run', '--no-sync', 'python', '-c', script, file], { cwd: path.resolve('../backend'), encoding: 'utf8' })
  expect(cells, `the KPIs sheet does not hold the cost of simulation ${rowId}`).toContain(String(kpis.cost))
})

test('New experiment: it starts from the year the building has data for', async ({ page }) => {
  const site = await createSite('Smoke defaults', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, () => 7) })
  await (await openDiagram(page, site.envId, 'Smoke defaults building')).click()
  await page.getByRole('button', { name: 'New experiment' }).first().click()
  await page.getByRole('button', { name: 'New experiment' }).last().click()
  await expect(page.getByRole('dialog', { name: 'New experiment' }).getByRole('combobox', { name: 'Year' })).toHaveText('2025')
})

test('Report: the report of a site includes its finished run', async () => {
  const site = await createSite('Smoke report', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, () => 7) })
  const run = await runSite(site)
  expect(run.error_message).toBeNull()
  const report = await call<{ kpi_comparison: unknown[]; executive_summary: string[] }>('/reports/generate', { method: 'POST', body: { report_scope: 'environment', environment_id: site.envId, format: 'json' } })
  expect(report.kpi_comparison, report.executive_summary[0]).not.toHaveLength(0)
})

test('Run a site: every solver offered gives its own result, an unknown one is refused', async ({ page }) => {
  const site = await createSite('Smoke solvers', {
    demand: yearCsv(2025, (hour) => 5 + (hour % 6)),
    pv: yearCsv(2025, (hour) => (hour >= 8 && hour < 18 ? 25 : 0)),
  })
  await (await openDiagram(page, site.envId, 'Smoke solvers building')).click()
  await page.getByRole('button', { name: 'New experiment' }).first().click()
  await page.getByRole('button', { name: 'New experiment' }).last().click()
  await page.getByRole('dialog', { name: 'New experiment' }).getByRole('button', { name: 'Create' }).click()
  await page.getByRole('button', { name: /run 1 experiment/i }).click()
  await page.getByRole('dialog').getByRole('combobox', { name: 'Algorithm method' }).click()
  const solvers = await page.getByRole('option').allInnerTexts()

  const byResult = new Map<string, string[]>()
  for (const solver of solvers) {
    const run = await runSite(site, solver)
    expect(run.error_message, solver).toBeNull()
    const result = JSON.stringify(run.result_summary!['1'].series)
    byResult.set(result, [...(byResult.get(result) ?? []), solver])
  }
  expect([...byResult.values()].filter((names) => names.length > 1), 'solvers with the same result').toEqual([])
  const unknown = await runSite(site, 'no such solver').then((run) => run.status, () => 'refused')
  expect(unknown, 'a run with an unknown solver').toBe('refused')
})

test('Monitoring: Plot runs the experiment on the profiles of the building', async ({ page }) => {
  const site = await createSite('Smoke plot', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, () => 7) })
  // As on the demo site, nothing says which building the experiment is for; there is only one.
  const row = { ...simulationRow(site), scopeKind: undefined, scopeId: undefined }
  await call(`/environments/${site.envId}`, { method: 'PATCH', body: { metadata: { simulation_rows: [row] } } })
  await page.goto(`/environments/${site.envId}/visualization`)
  await page.getByRole('button', { name: 'Plot', exact: true }).click()
  const latest = async () => (await call<Run[]>(`/environments/${site.envId}/runs`)).at(0)
  await expect.poll(async () => (await latest())?.status, { timeout: 90_000 }).toMatch(/completed|failed/i)
  const run = await call<Run>(`/environments/${site.envId}/runs/${(await latest())!.id}`)
  expect(run.error_message).toBeNull()
  // Not the sample profile that some machines have on disk.
  expect(new Set(run.result_summary!['1'].series.demand)).toEqual(new Set([123]))
  await expect(page.getByText('Sample preview data')).toHaveCount(0)
})

test('Simulations page: New experiment creates a simulation that finishes', async ({ page }) => {
  const { envId } = await createSite('Smoke simulation')
  await page.goto(`/environments/${envId}/simulations`)
  await page.getByRole('button', { name: 'New experiment' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'New experiment' })
  await dialog.getByLabel('Name').fill('Double PV')
  await dialog.getByRole('combobox', { name: 'Building' }).click()
  await page.getByRole('option', { name: 'Smoke simulation building' }).click()
  await dialog.getByRole('button', { name: 'Run experiment' }).click()
  // The page follows the run by itself, without a reload.
  const row = page.getByRole('row').filter({ hasText: 'Double PV' })
  await expect(row).toContainText('Smoke simulation building')
  await expect(row.getByRole('cell', { name: 'Completed' })).toBeVisible({ timeout: 120_000 })
})

test('Simulations page: View results shows the KPIs stored with that simulation', async ({ page }) => {
  await page.goto('/environments/1/simulations')
  const row = page.getByRole('row').filter({ hasText: 'Rule-Based Dispatch' }).first()
  const stored = /\d+\.\d%/.exec(await row.innerText())![0]
  await row.getByRole('link', { name: /view results/i }).click()
  await expect(page).not.toHaveURL(/simulations$/)
  await expect(page.locator('main').getByText(stored.replace('%', '')).first(), `self-consumption ${stored} is not on the page`).toBeVisible()
})

test('Optimization: a run on the demo site finishes', async ({ page }) => {
  await page.goto('/optimization/new')
  await page.getByRole('combobox', { name: 'Environment' }).click()
  await page.getByRole('option').first().click()
  await page.getByRole('button', { name: 'Run optimisation' }).click()
  await expect(page.getByRole('link', { name: 'View details' })).toBeVisible({ timeout: 60_000 })
  const id = Number(/run\/(\d+)/.exec((await page.getByRole('link', { name: 'View details' }).getAttribute('href'))!)![1])
  const experiment = await waitForExperiment(id)
  expect(experiment.error_message ?? '').toBe('')
  expect(experiment.status).toMatch(/completed/i)
})

test('Forecast: a new forecast on an uploaded dataset, model left on Auto', async ({ page }) => {
  const name = `smoke-forecast-${Date.now()}`
  await uploadDataset(name)
  await page.goto('/forecasting/new')
  await page.getByRole('radio', { name: 'Upload CSV' }).click()
  await page.getByRole('combobox', { name: 'Workspace dataset' }).click()
  await page.getByRole('option', { name: new RegExp(name) }).click()
  await page.getByRole('button', { name: 'Profile selected dataset' }).click()
  await expect(page.getByText(/Profiled 2,880 rows/)).toBeVisible()
  const taskId = Number(/forecasting\/(\d+)/.exec(page.url())![1])
  await page.getByRole('button', { name: 'Run forecast' }).click()
  await expect.poll(async () => (await taskRunIds(taskId)).length, { timeout: 30_000 }).toBeGreaterThan(0)
  const experiment = await waitForExperiment((await taskRunIds(taskId))[0])
  expect(experiment.error_message ?? '').toBe('')
  await expect(page.getByRole('region', { name: /^5\. Result/ })).toContainText('RMSE', { timeout: 30_000 })
})

test('Forecast: every model the app offers gives a forecast', async () => {
  test.setTimeout(900_000)
  const taskId = await createForecastTask('smoke-models')
  const { models } = await call<{ models: { id: string; name: string; available: boolean }[] }>('/forecast-tasks/model-catalog')
  const failed: string[] = []
  for (const model of models.filter((m) => m.available && m.id !== 'auto')) {
    await call(`/forecast-tasks/${taskId}`, { method: 'PATCH', body: { model_id: model.id } })
    const run = await call<{ experiment_id: number }>(`/forecast-tasks/${taskId}/run`, { method: 'POST', body: {} })
    const experiment = await waitForExperiment(run.experiment_id)
    if (!/completed/i.test(experiment.status)) failed.push(`${model.name}: ${experiment.error_message}`)
  }
  expect(failed).toEqual([])
})

test('Compare runs: the difference on screen is the difference between the stored runs', async ({ page }) => {
  const site = await createSite('Smoke compare', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, () => 7) })
  const first = await runSite(site)
  const second = await runSite(site, 'ai_dispatch')
  const difference = second.result_summary!['1'].kpis.cost - first.result_summary!['1'].kpis.cost
  expect(difference).not.toBe(0)
  await page.goto(`/environments/${site.envId}/compare`)
  await page.getByRole('checkbox', { name: new RegExp(`Run #${first.id} `) }).click()
  await page.getByRole('checkbox', { name: new RegExp(`Run #${second.id} `) }).click()
  const shown = Math.abs(difference).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  await expect(page.getByRole('row').filter({ hasText: 'Cost' })).toContainText(shown)
})

test('Compare algorithms: the three algorithms run on the uploaded profiles', async ({ page }) => {
  test.setTimeout(900_000)
  const { envId } = await createSite('Smoke algorithms', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, () => 7) })
  await page.goto(`/environments/${envId}/comparison`)
  await page.getByRole('spinbutton', { name: 'Year' }).fill('2025')
  await page.getByRole('spinbutton', { name: 'Contract power' }).fill('500')
  await page.getByRole('button', { name: 'Run comparison' }).click()
  const imports = page.getByRole('row').filter({ hasText: 'Grid import' })
  // Rolling MPC solves 2,190 windows; minutes on a busy machine.
  await expect(imports).toContainText(/\d{3},\d{3}.*\d{3},\d{3}.*\d{3},\d{3}/, { timeout: 840_000 })
})

test('Monitoring: no difference is shown while a scenario has no run', async ({ page }) => {
  const site = await createSite('Smoke monitoring', { demand: yearCsv(2025, () => 123), pv: yearCsv(2025, () => 7) })
  const rows = [simulationRow(site, 'With a run'), { ...simulationRow(site, 'Without a run'), id: '2' }]
  await call(`/environments/${site.envId}`, { method: 'PATCH', body: { metadata: { simulation_rows: rows } } })
  await runSite(site)
  await page.goto(`/environments/${site.envId}/visualization`)
  await expect(page.getByRole('combobox', { name: 'Secondary experiment' })).toContainText('Without a run')
  const differences = page.getByRole('region', { name: 'Scenario comparison delta' }).getByRole('definition')
  expect(await differences.allInnerTexts(), 'differences with a scenario that never ran').toEqual([])
})

test('Assistant: it answers from the app, and a denied action does not run', async ({ page }) => {
  const taskId = await createForecastTask('smoke-assistant-deny', { latitude: 51.44, longitude: 5.47 })
  await page.goto('/dashboard')
  await page.getByRole('button', { name: 'Open AI agent' }).click()
  const agent = page.getByRole('dialog', { name: 'AI Agent' })
  const input = page.getByLabel('Agent message input')
  await input.fill('Which forecast tasks do I have?')
  await input.press('Enter')
  await expect(agent.getByRole('log')).toContainText('smoke-assistant-deny', { timeout: 60_000 })

  await input.fill(`Run forecast task ${taskId}`)
  await input.press('Enter')
  await agent.getByRole('button', { name: 'Deny run_forecast' }).click()
  await expect(agent.getByRole('log')).toContainText(toolResult(taskId, 'The user declined'), { timeout: 60_000 })
  expect(await taskRunIds(taskId)).toEqual([])
})

test('Assistant: an approved forecast runs', async ({ page }) => {
  const taskId = await createForecastTask('smoke-assistant-allow', { latitude: 51.44, longitude: 5.47 })
  await approveForecast(page, taskId)
  await expect.poll(async () => (await taskRunIds(taskId)).length, { timeout: 60_000 }).toBe(1)
  expect((await waitForExperiment((await taskRunIds(taskId))[0])).status).toMatch(/completed/i)
})

test('Assistant: a forecast set up on the Forecasting page runs too', async ({ page }) => {
  // The page has no field for a location, so its tasks carry none.
  const taskId = await createForecastTask('smoke-assistant-page')
  await approveForecast(page, taskId)
  const log = page.getByRole('dialog', { name: 'AI Agent' }).getByRole('log')
  await expect(log).toContainText(toolResult(taskId), { timeout: 60_000 })
  const [result] = toolResult(taskId).exec(await log.innerText())!
  expect(result).not.toContain('"outcome":"blocked"')
  await expect.poll(async () => (await taskRunIds(taskId)).length).toBe(1)
})

/** What the agent got back for this task; the log also holds the conversations of earlier flows. */
function toolResult(taskId: number, text = ''): RegExp {
  return new RegExp(`task_id=${taskId}(?!\\d)[^]*Tool result: ${text}[^]*`)
}

async function approveForecast(page: Page, taskId: number): Promise<void> {
  await page.goto('/dashboard')
  await page.getByRole('button', { name: 'Open AI agent' }).click()
  const input = page.getByLabel('Agent message input')
  await input.fill(`Run forecast task ${taskId}`)
  await input.press('Enter')
  await page.getByRole('button', { name: 'Allow run_forecast' }).click({ timeout: 60_000 })
}

test('Workspace: the link in an invite lets the second person join', async ({ page }) => {
  const email = `second-${Date.now()}@example.com`
  await call('/auth/register', { method: 'POST', body: { email, password: PASSWORD, name: 'Second Planner' }, as: '' })
  await page.goto('/workspaces')
  await page.getByRole('button', { name: 'Invite', exact: true }).click()
  await page.getByLabel('Email address').fill(email)
  await page.getByRole('button', { name: 'Send invite' }).click()
  await expect(page.getByRole('row').filter({ hasText: email })).toContainText('Pending')

  await page.context().clearCookies()
  await signIn(page, email)
  await expect(page).toHaveURL(/\/dashboard/)
  await page.goto(`/invites/${inviteToken(email)}/accept`)
  await expect(page.getByText('Page not found'), 'the link in the invite opens no page').toHaveCount(0)
  const accept = page.getByRole('button', { name: /accept|join/i })
  if (await accept.count()) await accept.click()
  const second = await getToken(email, PASSWORD)
  await expect
    .poll(async () => (await call<Named[]>('/workspaces', { as: second })).map((workspace) => workspace.name))
    .toContain('DigiRES Demo')
})

function inviteToken(email: string): string {
  const query = `select token from workspace_invites where email = '${email}'`
  const psql = ['exec', process.env.SMOKE_PG_CONTAINER!, 'psql', '-U', 'digires', '-d', 'digires_smoke_test', '-tAc', query]
  return execFileSync('docker', psql, { encoding: 'utf8' }).trim()
}

test('Workspace: a member sees the sites of the workspace and nobody else does', async () => {
  const [workspace] = await call<Named[]>('/workspaces')
  const people = await Promise.all(
    ['member', 'stranger'].map(async (role) => {
      const email = `${role}-${Date.now()}@example.com`
      await call('/auth/register', { method: 'POST', body: { email, password: PASSWORD, name: role }, as: '' })
      return { email, token: await getToken(email, PASSWORD) }
    }),
  )
  const [member, stranger] = people
  await call(`/workspaces/${workspace.id}/invites`, { method: 'POST', body: { email: member.email, role: 'MEMBER' } })
  await call(`/invites/${inviteToken(member.email)}/accept`, { method: 'POST', as: member.token })
  expect((await send('/environments/1', { as: stranger.token })).status, 'someone outside the workspace').toBe(404)
  expect((await send('/environments/1', { as: member.token })).status, 'a member opening a site of the workspace').toBe(200)
})

test('API token: a read-only token cannot delete a site', async () => {
  const { envId } = await createSite('Smoke token')
  const { token: readOnly } = await call<{ token: string }>('/integrations/tokens', { method: 'POST', body: { name: 'smoke', scopes: ['read'] } })
  expect((await send(`/environments/${envId}`, { as: readOnly })).status, 'reading').toBe(200)
  expect((await send(`/environments/${envId}`, { method: 'DELETE', as: readOnly })).status, 'deleting').toBe(403)
})

test('Schedule: a due schedule starts a run within five minutes', async () => {
  test.setTimeout(SCHEDULE_WAIT_MS + 60_000)
  const schedule = async () => (await call<Schedule[]>('/schedules')).find((s) => s.name === SCHEDULE)!
  const left = Date.parse((await schedule()).created_at) + SCHEDULE_WAIT_MS - Date.now()
  await expect
    .poll(async () => (await schedule()).last_run_experiment_id, {
      timeout: Math.max(left, 1_000),
      intervals: [5_000],
      message: 'the schedule is due and nothing started it',
    })
    .not.toBeNull()
})
