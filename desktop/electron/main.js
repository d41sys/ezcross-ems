// Desktop window (ADR 0012): Electron showing the same web interface as the browser version.
// shortcut: builds and starts the frontend, `uvicorn`, the Celery worker and the agent server from this checkout and
// expects PostgreSQL and Redis to be running; replace with the packaged supervisor once #229 is decided.
// EZCROSS_DESKTOP_DEV=1 runs `next dev` instead of a production build.
const { spawn } = require('child_process')
const crypto = require('crypto')
const fs = require('fs')
const path = require('path')

const isElectronRuntime = Boolean(process.versions && process.versions.electron)
const electron = isElectronRuntime ? require('electron') : null

const ROOT = path.resolve(__dirname, '../..')
// Own ports, so the app never attaches to another program that happens to use 3000 or 8000.
const WEB = 'http://localhost:3210'
const WEB_URL = new URL(WEB)
const API = 'http://localhost:8010'
const AGENT_PORT = 8790
const AGENT = `http://127.0.0.1:${AGENT_PORT}`
const START_TIMEOUT_MS = 180_000
const DEV = process.env.EZCROSS_DESKTOP_DEV === '1'
const REBUILD = process.env.EZCROSS_DESKTOP_REBUILD === '1'
const MAC = process.platform === 'darwin'
// The outer frame background of the web interface, so the window never flashes on startup.
const BACKGROUND_LIGHT = '#f2f2f4'
const BACKGROUND_DARK = '#0c0c0c'
// Selector of the app's own header (frontend/components/layout/topbar.tsx).
const HEADER = 'header[role="banner"][data-testid]'

const FORBIDDEN_ENV_KEYS = new Set(['__proto__', 'constructor', 'prototype'])

const SECURE_WEB_PREFERENCES = Object.freeze({
  contextIsolation: true,
  nodeIntegration: false,
  sandbox: true,
  webSecurity: true,
  allowRunningInsecureContent: false,
  webviewTag: false,
})

function formatError(error) {
  if (error instanceof Error) {
    return error.message || error.name || 'Error'
  }
  if (typeof error === 'string') return error
  if (error === null || error === undefined) return `Unknown error (${String(error)})`
  if (typeof error === 'number' || typeof error === 'boolean' || typeof error === 'bigint' || typeof error === 'symbol') {
    return String(error)
  }
  if (typeof error === 'object') {
    try {
      const msg = error.message
      if (typeof msg === 'string' && msg.length > 0) return msg
    } catch (getterError) {
      return `Unreadable error object (${getterError instanceof Error ? getterError.message : 'getter failed'})`
    }
    try {
      const seen = new WeakSet()
      return JSON.stringify(error, (_key, value) => {
        if (typeof value === 'bigint') return value.toString()
        if (value && typeof value === 'object') {
          if (seen.has(value)) return '[Circular]'
          seen.add(value)
        }
        return value
      })
    } catch (stringifyError) {
      return `${Object.prototype.toString.call(error)} (${stringifyError instanceof Error ? stringifyError.message : 'unserializable'})`
    }
  }
  return Object.prototype.toString.call(error)
}

function logDiag(level, event, details = {}) {
  try {
    const payload = { level, event, ...details }
    process.stderr.write(`[electron] ${JSON.stringify(payload)}\n`)
  } catch (writeError) {
    if (writeError && typeof writeError === 'object' && writeError.code === 'EPIPE') return
  }
}

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function parseUrlOrNull(rawUrl) {
  if (typeof rawUrl !== 'string' || rawUrl.length === 0) return null
  try {
    return new URL(rawUrl)
  } catch (parseError) {
    return parseError ? null : null
  }
}

function isAllowedAppUrl(rawUrl, allowedStatusUrl) {
  if (typeof rawUrl !== 'string' || rawUrl.length === 0) return false
  if (typeof allowedStatusUrl === 'string' && allowedStatusUrl.length > 0 && rawUrl === allowedStatusUrl) {
    return true
  }
  const parsed = parseUrlOrNull(rawUrl)
  if (!parsed) return false
  return (
    parsed.protocol === WEB_URL.protocol &&
    parsed.origin === WEB_URL.origin &&
    parsed.username === '' &&
    parsed.password === ''
  )
}

function isSafeExternalUrl(rawUrl) {
  const parsed = parseUrlOrNull(rawUrl)
  if (!parsed) return false
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false
  if (!parsed.hostname) return false
  if (parsed.username !== '' || parsed.password !== '') return false
  return !isAllowedAppUrl(rawUrl)
}

function openExternalSafe(rawUrl, openExternalFn, log = logDiag) {
  if (!isSafeExternalUrl(rawUrl)) {
    log('warn', 'blocked_external_url', { url: String(rawUrl) })
    return false
  }
  try {
    Promise.resolve(openExternalFn(rawUrl)).catch((error) => {
      log('error', 'open_external_failed', { url: rawUrl, error: formatError(error) })
    })
    return true
  } catch (error) {
    log('error', 'open_external_failed', { url: rawUrl, error: formatError(error) })
    return false
  }
}

function createNavigationPolicy({ openExternal, getStatusUrl, log = logDiag }) {
  function handleWillNavigate(event, url) {
    const statusUrl = typeof getStatusUrl === 'function' ? getStatusUrl() : undefined
    if (isAllowedAppUrl(url, statusUrl)) return 'allow'
    event.preventDefault()
    if (isSafeExternalUrl(url)) {
      openExternalSafe(url, openExternal, log)
      return 'external'
    }
    log('warn', 'blocked_navigation', { url: String(url) })
    return 'blocked'
  }

  function handleWindowOpen({ url }) {
    if (isAllowedAppUrl(url)) {
      return {
        action: 'allow',
        overrideBrowserWindowOptions: {
          webPreferences: { ...SECURE_WEB_PREFERENCES },
        },
      }
    }
    if (isSafeExternalUrl(url)) {
      openExternalSafe(url, openExternal, log)
    } else {
      log('warn', 'blocked_window_open', { url: String(url) })
    }
    return { action: 'deny' }
  }

  return { handleWillNavigate, handleWindowOpen }
}

const getWindowBackground = () =>
  electron && electron.nativeTheme.shouldUseDarkColors ? BACKGROUND_DARK : BACKGROUND_LIGHT

// On macOS the window has no title bar of its own: the app header is the title bar.
// Its empty space drags the window, and it makes room for the window buttons while they show.
// Traffic lights sit at x=14..74 (60px span); 88px left padding gives a symmetric 14px breathing gap.
const BUTTONS_CSS = `${HEADER} { padding-left: 88px; }`
const WINDOW_CSS = `
  ${HEADER} { -webkit-app-region: drag; }
  ${HEADER} :is(button, a, input, [role="tab"], [role="button"]) { -webkit-app-region: no-drag; }
  body:not(:has(header[role="banner"]))::before {
    content: ""; position: fixed; inset: 0 0 auto 0; height: 28px; z-index: 2147483647; -webkit-app-region: drag;
  }
`

const STATUS_PAGE = (text) => {
  const safeText = escapeHtml(text)
  return `<!doctype html><meta charset="utf-8"><style>
  :root {
    color-scheme: light dark;
    --bg: #f7f7f8; --dot: #e4e4e7; --surface: #ffffff; --border: #e4e4e7;
    --text: #141416; --muted: #73737c; --accent: #0d7a42; --accent-fg: #ffffff;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #111111; --dot: #222222; --surface: #171717; --border: #2a2a2e;
      --text: #f5f5f7; --muted: #8e8e93; --accent: #118348; --accent-fg: #ffffff;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; height: 100vh; display: grid; place-items: center;
    background-color: var(--bg);
    background-image: radial-gradient(circle, var(--dot) 1px, transparent 1px);
    background-size: 20px 20px;
    font: 13px -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    color: var(--text); user-select: none; -webkit-app-region: drag;
  }
  .stack { display: flex; flex-direction: column; align-items: center; gap: 16px; animation: enter 320ms cubic-bezier(0.16, 1, 0.3, 1) both; }
  .brand { display: flex; align-items: center; gap: 12px; }
  .mark {
    width: 40px; height: 40px;
    display: flex; align-items: center; justify-content: center;
  }
  .wordmark { display: flex; align-items: baseline; gap: 8px; }
  .wordmark h1 { margin: 0; font-size: 18px; font-weight: 600; letter-spacing: -0.02em; color: var(--text); }
  .tag {
    padding: 2px 6px; border-radius: 5px; border: 1px solid var(--border); background: var(--surface);
    font: 500 10px/1 ui-monospace, SFMono-Regular, Menlo, monospace; letter-spacing: 0.06em; color: var(--muted);
  }
  .trace { width: 228px; height: 34px; overflow: visible; }
  .trace-curve {
    stroke-dasharray: 290; stroke-dashoffset: 290;
    animation: draw 1.6s cubic-bezier(0.22, 1, 0.36, 1) infinite;
  }
  .status { margin: -4px 0 0; font-size: 12px; color: var(--muted); letter-spacing: 0.01em; }
  @keyframes enter { from { opacity: 0; transform: scale(0.96); } to { opacity: 1; transform: scale(1); } }
  @keyframes draw {
    0% { stroke-dashoffset: 290; opacity: 0.35; }
    55% { stroke-dashoffset: 0; opacity: 1; }
    85% { stroke-dashoffset: 0; opacity: 1; }
    100% { stroke-dashoffset: -290; opacity: 0.2; }
  }
  @media (prefers-reduced-motion: reduce) {
    .stack { animation: none; }
    .trace-curve { animation: none; stroke-dashoffset: 0; }
  }
</style>
<main class="stack" role="status" aria-label="${safeText}">
  <div class="brand">
    <span class="mark" aria-hidden="true">
      <svg width="40" height="40" viewBox="0 0 224.96 225.96">
        <path fill="#8bcc96" d="M164.9,111.19s9.43,5.3,15.05,18.38c5.72,13.31-5.23,46.18-33.23,80.67,3.54-7.02,6.92-15.17,9.59-24.41,9.3-32.17,5.08-60.69.92-77.64,1.88.46,4.66,1.31,7.67,3.01Z"/>
        <path fill="#4ba574" d="M140.87,211.44c2.53-7.59,4.93-16.76,6.9-24.58,3.66-14.54,7.47-31.24.36-45.23-.98-.61-.82.21-1.14.88-1.96,4.09-3.27,7.55-5.75,11.54-16.39,26.29-45.49,40.54-72.9,52.27,8.82,3.75,20.72,2.28,30.61,4.33,14.67-8.62,29.36-21.29,40.82-35.49.25.88-1.93,3.39-2.73,4.58-8.7,12.94-19.61,24.57-30.83,33.4.25.13.5.26.74.4,2.13,1.24,3.71,3.71,5.56,5.28,13.41,11.36,22.8,9.37,28.38-7.38Z"/>
        <path fill="#4ba574" d="M85.59,14.52c-2.53,7.59-4.93,16.76-6.9,24.58-3.66,14.54-7.47,31.24-.36,45.23.98.61.82-.21,1.14-.88,1.96-4.09,3.27-7.55,5.75-11.54,16.39-26.29,45.49-40.54,72.9-52.27-8.82-3.75-20.72-2.28-30.61-4.33-14.67,8.62-29.36,21.29-40.82,35.49-.25-.88,1.93-3.39,2.73-4.58,8.7-12.94,19.61-24.57,30.83-33.4-.25-.13-.5-.26-.74-.4-2.13-1.24-3.71-3.71-5.56-5.28-13.41-11.36-22.8-9.37-28.38,7.38Z"/>
        <path fill="#4ba574" d="M210.44,84.04c-7.59-2.53-16.76-4.93-24.58-6.9-14.54-3.66-31.24-7.47-45.23-.36-.61.98.21.82.88,1.14,4.09,1.96,7.55,3.27,11.54,5.75,26.29,16.39,40.54,45.49,52.27,72.9,3.75-8.82,2.28-20.72,4.33-30.61-8.62-14.67-21.29-29.36-35.49-40.82.88-.25,3.39,1.93,4.58,2.73,12.94,8.7,24.57,19.61,33.4,30.83.13-.25.26-.5.4-.74,1.24-2.13,3.71-3.71,5.28-5.56,11.36-13.41,9.37-22.8-7.38-28.38Z"/>
        <path fill="#4ba574" d="M14.52,141.78c7.59,2.53,16.76,4.93,24.58,6.9,14.54,3.66,31.24,7.47,45.23.36.61-.98-.21-.82-.88-1.14-4.09-1.96-7.55-3.27-11.54-5.75-26.29-16.39-40.54-45.49-52.27-72.9-3.75,8.82-2.28,20.72-4.33,30.61,8.62,14.67,21.29,29.36,35.49,40.82-.88.25-3.39-1.93-4.58-2.73-12.94-8.7-24.57-19.61-33.4-30.83-.13.25-.26.5-.4.74-1.24,2.13-3.71,3.71-5.28,5.56-11.36,13.41-9.37,22.8,7.38,28.38Z"/>
        <path fill="#8bcc96" d="M111.05,60.26s5.3-9.43,18.38-15.05c13.31-5.72,46.18,5.23,80.67,33.23-7.02-3.54-15.17-6.92-24.41-9.59-32.17-9.3-60.69-5.08-77.64-.92.46-1.88,1.31-4.66,3.01-7.67Z"/>
        <path fill="#8bcc96" d="M59.42,114.99s-9.43-5.3-15.05-18.38c-5.72-13.31,5.23-46.18,33.23-80.67-3.54,7.02-6.92,15.17-9.59,24.41-9.3,32.17-5.08,60.69-.92,77.64-1.88-.46-4.66-1.31-7.67-3.01Z"/>
        <path fill="#8bcc96" d="M114.64,165.76s-5.3,9.43-18.38,15.05c-13.31,5.72-46.18-5.23-80.67-33.23,7.02,3.54,15.17,6.92,24.41,9.59,32.17,9.3,60.69,5.08,77.64.92-.46,1.88-1.31,4.66-3.01,7.67Z"/>
      </svg>
    </span>
    <div class="wordmark"><h1>ezcross</h1><span class="tag">EMS</span></div>
  </div>
  <svg class="trace" viewBox="0 0 228 34" fill="none" aria-hidden="true">
    <line x1="0" y1="22" x2="228" y2="22" stroke="var(--border)" stroke-width="1"/>
    <path class="trace-curve" d="M 2 22 C 14 22, 22 6, 36 6 C 48 6, 54 15, 68 15 C 82 15, 92 21, 108 21 C 122 21, 130 9, 144 9 C 156 9, 162 29, 176 29 C 188 29, 194 14, 206 14 C 214 14, 218 22, 226 22" stroke="var(--accent)" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>
  <p class="status">${safeText}</p>
</main>`
}

const children = new Set()
let quitting = false
let stopped = false
let win
let currentStatusUrl

function showStatus(text) {
  if (!win || win.isDestroyed()) return
  currentStatusUrl = `data:text/html;charset=utf-8,${encodeURIComponent(STATUS_PAGE(text))}`
  win.loadURL(currentStatusUrl).catch((error) => {
    if (error && typeof error === 'object' && error.code === 'ERR_ABORTED') return
    logDiag('warn', 'status_load_failed', { text, error: formatError(error) })
  })
}

// Full screen hides the window buttons, so the header takes its space back.
let buttonsCss
async function roomForWindowButtons() {
  if (!win || win.isDestroyed()) return
  if (buttonsCss) {
    try {
      await win.webContents.removeInsertedCSS(buttonsCss)
    } catch (error) {
      logDiag('warn', 'remove_buttons_css_failed', { error: formatError(error) })
    }
    buttonsCss = undefined
  }
  if (!win || win.isDestroyed() || win.isFullScreen()) return
  try {
    buttonsCss = await win.webContents.insertCSS(BUTTONS_CSS)
  } catch (error) {
    logDiag('warn', 'insert_buttons_css_failed', { error: formatError(error) })
  }
}

function fail(message) {
  if (quitting) return
  logDiag('error', 'startup_failed', { message })
  if (electron) {
    electron.dialog.showErrorBox('ezcross-ems could not start', message)
    electron.app.quit()
  }
}

// The app works without an optional service, so losing one is logged instead of ending the app.
function start(name, command, args, cwd, env, { optional = false } = {}) {
  const lost = optional ? (message) => logDiag('warn', 'optional_service_stopped', { message }) : fail
  const child = spawn(command, args, {
    cwd,
    env: { ...process.env, ...env },
    stdio: 'inherit',
    // A process group on macOS and Linux, so the whole tree can be stopped on quit.
    detached: process.platform !== 'win32',
    shell: process.platform === 'win32',
  })
  children.add(child)
  child.on('error', (error) => {
    children.delete(child)
    lost(`${name}: ${error.message}`)
  })
  child.on('exit', (code, signal) => {
    children.delete(child)
    const detail = code !== null ? `exit code ${code}` : `signal ${signal}`
    lost(`${name} stopped (${detail}). See the terminal output.`)
  })
  return child
}

function stopChildProcess(
  child,
  { platform = process.platform, killFn = process.kill, spawnFn = spawn, log = logDiag } = {},
) {
  if (!child || child.pid === undefined || child.exitCode !== null) return false
  if (platform === 'win32') {
    const killer = spawnFn('taskkill', ['/pid', String(child.pid), '/T', '/F'])
    if (killer && typeof killer.on === 'function') {
      killer.on('error', (error) => {
        log('error', 'taskkill_failed', { pid: child.pid, error: formatError(error) })
      })
    }
    return true
  }
  try {
    killFn(-child.pid, 'SIGTERM')
    return true
  } catch (error) {
    const code = error && typeof error === 'object' ? error.code : undefined
    if (code === 'ESRCH') {
      // Process group already exited (or child was not a group leader); attempt direct PID only if still live.
      if (child.exitCode === null) {
        try {
          killFn(child.pid, 'SIGTERM')
          return true
        } catch (directError) {
          const directCode = directError && typeof directError === 'object' ? directError.code : undefined
          if (directCode !== 'ESRCH') {
            log('warn', 'child_stop_failed', { pid: child.pid, code: directCode, error: formatError(directError) })
          }
        }
      }
      return false
    }
    log('warn', 'child_group_stop_failed', { pid: child.pid, code, error: formatError(error) })
    return false
  }
}

function stopAll() {
  quitting = true
  if (stopped) return
  stopped = true
  for (const child of children) {
    stopChildProcess(child)
  }
  children.clear()
}

async function probeUp(url, fetchFn = fetch) {
  try {
    await fetchFn(url, { signal: AbortSignal.timeout(2000) })
    return { up: true, error: undefined }
  } catch (error) {
    return { up: false, error: formatError(error) }
  }
}

async function isUp(url) {
  const result = await probeUp(url)
  return result.up
}

async function waitFor(name, url) {
  const deadline = Date.now() + START_TIMEOUT_MS
  let lastError = 'no response'
  while (true) {
    if (quitting) return false
    const probe = await probeUp(url)
    if (probe.up) return true
    if (probe.error) lastError = probe.error
    if (quitting) return false
    if (Date.now() > deadline) {
      fail(`${name} did not answer at ${url} within 3 minutes (last error: ${lastError}).`)
      return false
    }
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
}

// Runs a build to the end; resolves false (after failing the start with the end of its output) if it did not succeed.
function build(cwd, env) {
  return new Promise((resolve) => {
    const child = spawn('pnpm', ['exec', 'next', 'build'], {
      cwd,
      env: { ...process.env, ...env },
      detached: process.platform !== 'win32',
      shell: process.platform === 'win32',
    })
    let settled = false
    let tail = ''
    const keep = (chunk) => {
      process.stdout.write(chunk)
      tail = (tail + chunk).slice(-1500)
    }
    const finish = (ok) => {
      if (settled) return
      settled = true
      children.delete(child)
      resolve(ok)
    }
    child.stdout.on('data', keep)
    child.stderr.on('data', keep)
    child.on('error', (error) => {
      fail(`Build: ${error.message}`)
      finish(false)
    })
    child.on('exit', (code) => {
      if (code !== 0) fail(`The frontend build failed (exit code ${code}).\n\n${tail}`)
      finish(code === 0)
    })
    children.add(child)
  })
}

function parseEnvContent(content) {
  const env = {}
  for (const line of String(content).split(/\r?\n/)) {
    const match = line.match(/^\s*([A-Za-z_]\w*)\s*=\s*(.*?)\s*$/)
    if (!match) continue
    const key = match[1]
    if (FORBIDDEN_ENV_KEYS.has(key)) continue
    env[key] = match[2].replace(/^(["'])(.*)\1$/, '$2')
  }
  return env
}

// The standalone server does not read .env.local, so the auth secret is passed in from it.
// shortcut: plain KEY=value lines only (no multi-line values or escapes), enough for this file.
function envFile(file) {
  if (!fs.existsSync(file)) return {}
  try {
    return parseEnvContent(fs.readFileSync(file, 'utf8'))
  } catch (error) {
    logDiag('warn', 'env_file_read_failed', { file, error: formatError(error) })
    return {}
  }
}

function hasStandaloneBuild(frontend) {
  return (
    fs.existsSync(path.join(frontend, '.next', 'BUILD_ID')) &&
    fs.existsSync(path.join(frontend, '.next', 'standalone', 'server.js'))
  )
}

// The backend and the agent server prove themselves to each other with this. It is kept in a file so that a
// service reused after a crash still knows it.
function agentSecret(file) {
  if (!fs.existsSync(file)) fs.writeFileSync(file, crypto.randomBytes(32).toString('hex'), { mode: 0o600 })
  return fs.readFileSync(file, 'utf8').trim()
}

async function startServices() {
  const secret = { EZC_SERVER_SECRET: agentSecret(path.join(electron.app.getPath('userData'), 'agent-secret')) }
  // A service left running by an earlier crash is reused instead of started twice.
  if (!(await isUp(`${API}/health`))) {
    const backend = path.join(ROOT, 'backend')
    // --no-sync: starting the app must not reinstall the developer's Python environment.
    // In dev mode, enable --reload so backend route changes take effect automatically.
    const uvicornArgs = ['run', '--no-sync', 'python', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8010', '--http', 'h11']
    if (DEV) uvicornArgs.push('--reload')
    start('Backend', 'uv', uvicornArgs, backend, secret)
    const workerArgs = ['run', '--no-sync', 'python', '-m', 'celery', '-A', 'app.tasks.celery_app', 'worker', '--loglevel=info', '--concurrency=2']
    // This worker also starts the saved schedules when they are due. Celery can not do both in one process on Windows.
    if (process.platform !== 'win32') workerArgs.push('--beat', `--schedule=${path.join(electron.app.getPath('userData'), 'celerybeat-schedule')}`)
    start('Worker', 'uv', workerArgs, backend, {})
  }
  if (!(await isUp(AGENT))) {
    start(
      'Agent',
      'bun',
      ['src/cli.ts'],
      path.join(ROOT, 'harness', 'packages', 'ezc-server'),
      {
        // The user signs in with ChatGPT from the agent panel, so no API key is needed.
        EZC_MODEL: process.env.EZC_MODEL || 'codex/default',
        EZC_BACKEND_URL: API,
        EZC_HOSTNAME: '127.0.0.1',
        EZC_PORT: String(AGENT_PORT),
        ...secret,
      },
      { optional: true },
    )
  }
  if (!(await isUp(WEB))) {
    const frontend = path.join(ROOT, 'frontend')
    const env = { AUTH_URL: WEB, NEXTAUTH_URL: WEB, API_URL: API, NEXT_PUBLIC_EZC_SERVER_URL: `ws://127.0.0.1:${AGENT_PORT}` }
    if (DEV) start('Frontend', 'pnpm', ['exec', 'next', 'dev', '--hostname', '127.0.0.1', '-p', '3210'], frontend, env)
    else {
      const standalone = path.join(frontend, '.next', 'standalone')
      if (REBUILD || !hasStandaloneBuild(frontend)) {
        showStatus('Building the app…')
        if (!(await build(frontend, env))) return
      }
      // The standalone server does not ship its own static files; always sync them in case
      // `next build` was run outside Electron.
      for (const dir of [['.next', 'static'], ['public']]) {
        const src = path.join(frontend, ...dir)
        if (!fs.existsSync(src)) continue
        fs.rmSync(path.join(standalone, ...dir), { recursive: true, force: true })
        fs.cpSync(src, path.join(standalone, ...dir), { recursive: true })
      }
      showStatus('Starting ezcross-ems…')
      start('Frontend', 'node', ['server.js'], standalone, {
        ...envFile(path.join(frontend, '.env.local')),
        ...env,
        AUTH_TRUST_HOST: 'true',
        PORT: '3210',
        HOSTNAME: '127.0.0.1',
      })
    }
  }
  await Promise.all([waitFor('Backend', `${API}/health`), waitFor('Frontend', `${WEB}/auth/login`)])
}

if (isElectronRuntime) {
  const { app, BrowserWindow, shell } = electron
  const navigationPolicy = createNavigationPolicy({
    openExternal: (url) => shell.openExternal(url),
    getStatusUrl: () => currentStatusUrl,
  })

  if (!app.requestSingleInstanceLock()) app.quit()
  else {
    app.on('second-instance', () => {
      if (!win || win.isDestroyed()) return
      if (win.isMinimized()) win.restore()
      win.focus()
    })
    app.on('window-all-closed', () => app.quit())
    app.on('will-quit', stopAll)

    app.whenReady()
      .then(async () => {
        win = new BrowserWindow({
          width: 1440,
          height: 900,
          minWidth: 1024,
          minHeight: 640,
          title: 'ezcross-ems',
          backgroundColor: getWindowBackground(),
          show: false,
          webPreferences: { ...SECURE_WEB_PREFERENCES },
          // Window buttons sit inside the 40px app header, pixel-centred on the 28px tab row.
          ...(MAC ? { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 14, y: 15 } } : {}),
        })
        win.on('closed', () => {
          win = undefined
          buttonsCss = undefined
        })
        win.once('ready-to-show', () => {
          if (win && !win.isDestroyed()) win.show()
        })
        // Block unexpected top-level navigations away from the local app origin.
        win.webContents.on('will-navigate', navigationPolicy.handleWillNavigate)
        win.webContents.on('will-attach-webview', (event) => {
          event.preventDefault()
          logDiag('warn', 'blocked_webview_attach', {})
        })
        if (MAC) {
          win.webContents.on('before-input-event', (_event, input) => {
            if (!win || win.isDestroyed()) return
            // Let the renderer handle Command+W as a workbench tab action, not the native Close menu item.
            win.webContents.setIgnoreMenuShortcuts(
              input.meta && !input.control && !input.alt && !input.shift && input.key.toLowerCase() === 'w',
            )
          })
          win.webContents.on('dom-ready', () => {
            if (!win || win.isDestroyed()) return
            win.webContents.insertCSS(WINDOW_CSS).catch((error) => {
              logDiag('warn', 'insert_window_css_failed', { error: formatError(error) })
            })
            buttonsCss = undefined
            void roomForWindowButtons()
          })
          win.on('enter-full-screen', () => {
            void roomForWindowButtons()
          })
          win.on('leave-full-screen', () => {
            void roomForWindowButtons()
          })
        }
        // Links that leave the app open in the system browser, not in a second app window.
        win.webContents.setWindowOpenHandler(navigationPolicy.handleWindowOpen)
        showStatus('Starting ezcross-ems…')
        await startServices()
        if (!quitting && win && !win.isDestroyed()) {
          await win.loadURL(`${WEB}/dashboard`)
        }
      })
      .catch((error) => {
        fail(`Unexpected startup error: ${formatError(error)}`)
      })
  }
}

module.exports = {
  WEB,
  API,
  SECURE_WEB_PREFERENCES,
  STATUS_PAGE,
  escapeHtml,
  formatError,
  isAllowedAppUrl,
  isSafeExternalUrl,
  openExternalSafe,
  createNavigationPolicy,
  stopChildProcess,
  probeUp,
  parseEnvContent,
  envFile,
}
