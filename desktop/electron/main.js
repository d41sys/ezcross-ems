// Desktop window (ADR 0012): Electron showing the same web interface as the browser version.
// shortcut: builds and starts the frontend, `uvicorn` and the Celery worker from this checkout and
// expects PostgreSQL and Redis to be running; replace with the packaged supervisor once #229 is decided.
// EZCROSS_DESKTOP_DEV=1 runs `next dev` instead of a production build.
const { app, BrowserWindow, dialog, nativeTheme, shell } = require('electron')
const { spawn } = require('child_process')
const fs = require('fs')
const path = require('path')

const ROOT = path.resolve(__dirname, '../..')
// Own ports, so the app never attaches to another program that happens to use 3000 or 8000.
const WEB = 'http://localhost:3210'
const API = 'http://localhost:8010'
const START_TIMEOUT_MS = 180_000
const DEV = process.env.EZCROSS_DESKTOP_DEV === '1'
const REBUILD = process.env.EZCROSS_DESKTOP_REBUILD === '1'
const MAC = process.platform === 'darwin'
// The outer frame background of the web interface, so the window never flashes on startup.
const BACKGROUND_LIGHT = '#f2f2f4'
const BACKGROUND_DARK = '#0c0c0c'
const getWindowBackground = () => (nativeTheme.shouldUseDarkColors ? BACKGROUND_DARK : BACKGROUND_LIGHT)
// Selector of the app's own header (frontend/components/layout/topbar.tsx).
const HEADER = 'header[role="banner"][data-testid]'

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

const STATUS_PAGE = (text) => `<!doctype html><meta charset="utf-8"><style>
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
<main class="stack" role="status" aria-label="${text}">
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
  <p class="status">${text}</p>
</main>`

const children = []
let quitting = false
let win

function showStatus(text) {
  win?.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(STATUS_PAGE(text))}`)
}

// Full screen hides the window buttons, so the header takes its space back.
let buttonsCss
async function roomForWindowButtons() {
  if (buttonsCss) await win.webContents.removeInsertedCSS(buttonsCss).catch(() => {})
  buttonsCss = win.isFullScreen() ? undefined : await win.webContents.insertCSS(BUTTONS_CSS)
}

function fail(message) {
  if (quitting) return
  dialog.showErrorBox('ezcross-ems could not start', message)
  app.quit()
}

function start(name, command, args, cwd, env) {
  const child = spawn(command, args, {
    cwd,
    env: { ...process.env, ...env },
    stdio: 'inherit',
    // A process group on macOS and Linux, so the whole tree can be stopped on quit.
    detached: process.platform !== 'win32',
    shell: process.platform === 'win32',
  })
  child.on('error', (error) => fail(`${name}: ${error.message}`))
  child.on('exit', (code) => fail(`${name} stopped (exit code ${code}). See the terminal output.`))
  children.push(child)
}

function stopAll() {
  quitting = true
  for (const child of children) {
    if (child.pid === undefined || child.exitCode !== null) continue
    if (process.platform === 'win32') spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'])
    else {
      try {
        process.kill(-child.pid, 'SIGTERM')
      } catch {
        // already gone
      }
    }
  }
}

async function isUp(url) {
  try {
    await fetch(url, { signal: AbortSignal.timeout(2000) })
    return true
  } catch {
    return false
  }
}

async function waitFor(name, url) {
  const deadline = Date.now() + START_TIMEOUT_MS
  while (!(await isUp(url))) {
    if (quitting) return
    if (Date.now() > deadline) return fail(`${name} did not answer at ${url} within 3 minutes.`)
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
    let tail = ''
    const keep = (chunk) => {
      process.stdout.write(chunk)
      tail = (tail + chunk).slice(-1500)
    }
    child.stdout.on('data', keep)
    child.stderr.on('data', keep)
    child.on('error', (error) => { fail(`Build: ${error.message}`); resolve(false) })
    child.on('exit', (code) => {
      if (code !== 0) fail(`The frontend build failed (exit code ${code}).\n\n${tail}`)
      resolve(code === 0)
    })
    children.push(child)
  })
}

// The standalone server does not read .env.local, so the auth secret is passed in from it.
// shortcut: plain KEY=value lines only (no multi-line values or escapes), enough for this file.
function envFile(file) {
  if (!fs.existsSync(file)) return {}
  const env = {}
  for (const line of fs.readFileSync(file, 'utf8').split('\n')) {
    const match = line.match(/^\s*([A-Za-z_]\w*)\s*=\s*(.*?)\s*$/)
    if (match) env[match[1]] = match[2].replace(/^(["'])(.*)\1$/, '$2')
  }
  return env
}

function hasStandaloneBuild(frontend) {
  return (
    fs.existsSync(path.join(frontend, '.next', 'BUILD_ID')) &&
    fs.existsSync(path.join(frontend, '.next', 'standalone', 'server.js'))
  )
}

async function startServices() {
  // A service left running by an earlier crash is reused instead of started twice.
  if (!(await isUp(`${API}/health`))) {
    const backend = path.join(ROOT, 'backend')
    // --no-sync: starting the app must not reinstall the developer's Python environment.
    // In dev mode, enable --reload so backend route changes take effect automatically.
    const uvicornArgs = ['run', '--no-sync', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8010', '--http', 'h11']
    if (DEV) uvicornArgs.push('--reload')
    start('Backend', 'uv', uvicornArgs, backend, {})
    start('Worker', 'uv', ['run', '--no-sync', 'celery', '-A', 'app.tasks.celery_app', 'worker', '--loglevel=info', '--concurrency=2'], backend, {})
  }
  if (!(await isUp(WEB))) {
    const frontend = path.join(ROOT, 'frontend')
    const env = { AUTH_URL: WEB, NEXTAUTH_URL: WEB, API_URL: API }
    if (DEV) start('Frontend', 'pnpm', ['exec', 'next', 'dev', '--hostname', '127.0.0.1', '-p', '3210'], frontend, env)
    else {
      const standalone = path.join(frontend, '.next', 'standalone')
      if (REBUILD || !hasStandaloneBuild(frontend)) {
        showStatus('Building the app…')
        if (!(await build(frontend, env))) return
        // The standalone server does not ship its own static files; every build needs them copied in.
        for (const dir of [['.next', 'static'], ['public']]) {
          fs.rmSync(path.join(standalone, ...dir), { recursive: true, force: true })
          fs.cpSync(path.join(frontend, ...dir), path.join(standalone, ...dir), { recursive: true })
        }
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

if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('window-all-closed', () => app.quit())
  app.on('will-quit', stopAll)

  app.whenReady().then(async () => {
    win = new BrowserWindow({
      width: 1440,
      height: 900,
      minWidth: 1024,
      minHeight: 640,
      title: 'ezcross-ems',
      backgroundColor: getWindowBackground(),
      show: false,
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        webSecurity: true,
      },
      // Window buttons sit inside the 40px app header, pixel-centred on the 28px tab row.
      ...(MAC ? { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 14, y: 15 } } : {}),
    })
    win.once('ready-to-show', () => win.show())
    // Block unexpected top-level navigations away from the local app origin.
    win.webContents.on('will-navigate', (event, url) => {
      if (url.startsWith(WEB) || url.startsWith('data:text/html')) return
      event.preventDefault()
      if (/^https?:\/\//.test(url)) shell.openExternal(url)
    })
    if (MAC) {
      win.webContents.on('before-input-event', (_event, input) => {
        // Let the renderer handle Command+W as a workbench tab action, not the native Close menu item.
        win.webContents.setIgnoreMenuShortcuts(
          input.meta && !input.control && !input.alt && !input.shift && input.key.toLowerCase() === 'w',
        )
      })
      win.webContents.on('dom-ready', () => {
        win.webContents.insertCSS(WINDOW_CSS)
        buttonsCss = undefined
        roomForWindowButtons()
      })
      win.on('enter-full-screen', roomForWindowButtons)
      win.on('leave-full-screen', roomForWindowButtons)
    }
    // Links that leave the app open in the system browser, not in a second app window.
    win.webContents.setWindowOpenHandler(({ url }) => {
      if (/^https?:\/\//.test(url) && !url.startsWith(WEB)) shell.openExternal(url)
      return { action: url.startsWith(WEB) ? 'allow' : 'deny' }
    })
    showStatus('Starting ezcross-ems…')
    await startServices()
    if (!quitting) win.loadURL(`${WEB}/dashboard`)
  })
}
