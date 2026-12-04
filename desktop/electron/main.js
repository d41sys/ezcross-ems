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
const BUTTONS_CSS = `${HEADER} { padding-left: 82px; }`
const WINDOW_CSS = `
  ${HEADER} { -webkit-app-region: drag; }
  ${HEADER} :is(button, a, input, [role="tab"], [role="button"]) { -webkit-app-region: no-drag; }
  body:not(:has(header[role="banner"]))::before {
    content: ""; position: fixed; inset: 0 0 auto 0; height: 28px; z-index: 2147483647; -webkit-app-region: drag;
  }
`

const STATUS_PAGE = (text) => `<!doctype html><meta charset="utf-8"><style>
  :root { color-scheme: light dark; --bg: ${BACKGROUND_LIGHT}; --text: #141416; --muted: #73737c; --accent: #0d7a42; }
  @media (prefers-color-scheme: dark) { :root { --bg: ${BACKGROUND_DARK}; --text: #f5f5f7; --muted: #8e8e93; --accent: #30bf74; } }
  body { margin: 0; height: 100vh; display: grid; place-content: center; justify-items: center; gap: 10px;
    background: var(--bg); font: 13px -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; user-select: none; }
  h1 { margin: 0; font-size: 20px; font-weight: 600; letter-spacing: -0.01em; color: var(--text); }
  p { margin: 0; color: var(--muted); }
  /* The app's default Spinner (frontend/components/ui/spinner.tsx, "matrix"): 3×3 dots, diagonal wave. */
  div { display: grid; grid-template-columns: repeat(3, 1fr); place-items: center; width: 32px; height: 32px; margin-bottom: 8px; color: var(--accent); }
  i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; animation: dot-wave 0.85s ease-in-out infinite; }
  i:is(:nth-child(2), :nth-child(4)) { animation-delay: 80ms; }
  i:is(:nth-child(3), :nth-child(5), :nth-child(7)) { animation-delay: 160ms; }
  i:is(:nth-child(6), :nth-child(8)) { animation-delay: 240ms; }
  i:nth-child(9) { animation-delay: 320ms; }
  @keyframes dot-wave { 0%, 100% { opacity: 0.25; transform: scale(0.65); } 50% { opacity: 1; transform: scale(1); } }
  @media (prefers-reduced-motion: reduce) { i { animation: none; opacity: 0.8; } }
</style><div role="status" aria-label="${text}">${'<i></i>'.repeat(9)}</div><h1>ezcross-ems</h1><p>${text}</p>`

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
    start('Backend', 'uv', ['run', '--no-sync', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8010', '--http', 'h11'], backend, {})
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
      // Window buttons sit inside the 36px app header, centred on its height.
      ...(MAC ? { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 14, y: 11 } } : {}),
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
