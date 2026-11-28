// Desktop window (ADR 0012): Electron showing the same web interface as the browser version.
// shortcut: builds and starts the frontend, `uvicorn` and the Celery worker from this checkout and
// expects PostgreSQL and Redis to be running; replace with the packaged supervisor once #229 is decided.
// EZCROSS_DESKTOP_DEV=1 runs `next dev` instead of a production build.
const { app, BrowserWindow, dialog, shell } = require('electron')
const { spawn } = require('child_process')
const fs = require('fs')
const path = require('path')

const ROOT = path.resolve(__dirname, '../..')
// Own ports, so the app never attaches to another program that happens to use 3000 or 8000.
const WEB = 'http://localhost:3210'
const API = 'http://localhost:8010'
const START_TIMEOUT_MS = 180_000
const DEV = process.env.EZCROSS_DESKTOP_DEV === '1'

const children = []
let quitting = false
let win

function showStatus(text) {
  win?.loadURL(
    `data:text/html;charset=utf-8,<body style="font:14px system-ui;display:grid;place-items:center;height:100vh;margin:0;color:%2371717a">${encodeURIComponent(text)}</body>`,
  )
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
  const env = {}
  for (const line of fs.readFileSync(file, 'utf8').split('\n')) {
    const match = line.match(/^\s*([A-Za-z_]\w*)\s*=\s*(.*?)\s*$/)
    if (match) env[match[1]] = match[2].replace(/^(["'])(.*)\1$/, '$2')
  }
  return env
}

async function startServices() {
  // A service left running by an earlier crash is reused instead of started twice.
  if (!(await isUp(`${API}/health`))) {
    const backend = path.join(ROOT, 'backend')
    // --no-sync: starting the app must not reinstall the developer's Python environment.
    start('Backend', 'uv', ['run', '--no-sync', 'uvicorn', 'app.main:app', '--port', '8010', '--http', 'h11'], backend, {
      CORS_ORIGINS: JSON.stringify([WEB]),
    })
    start('Worker', 'uv', ['run', '--no-sync', 'celery', '-A', 'app.tasks.celery_app', 'worker', '--loglevel=info', '--concurrency=2'], backend, {})
  }
  if (!(await isUp(WEB))) {
    const frontend = path.join(ROOT, 'frontend')
    const env = { AUTH_URL: WEB, NEXTAUTH_URL: WEB, NEXT_PUBLIC_API_URL: API, API_URL: API }
    if (DEV) start('Frontend', 'pnpm', ['exec', 'next', 'dev', '-p', '3210'], frontend, env)
    else {
      showStatus('Building the app…')
      if (!(await build(frontend, env))) return
      const standalone = path.join(frontend, '.next', 'standalone')
      // The standalone server does not ship its own static files; every build needs them copied in.
      for (const dir of [['.next', 'static'], ['public']]) {
        fs.rmSync(path.join(standalone, ...dir), { recursive: true, force: true })
        fs.cpSync(path.join(frontend, ...dir), path.join(standalone, ...dir), { recursive: true })
      }
      showStatus('Starting ezcross-ems…')
      start('Frontend', 'node', ['server.js'], standalone, {
        ...envFile(path.join(frontend, '.env.local')),
        ...env,
        AUTH_TRUST_HOST: 'true',
        PORT: '3210',
        HOSTNAME: 'localhost',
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
    win = new BrowserWindow({ width: 1440, height: 900, minWidth: 1024, minHeight: 640, title: 'ezcross-ems' })
    // Links that leave the app open in the system browser, not in a second app window.
    win.webContents.setWindowOpenHandler(({ url }) => {
      if (/^https?:\/\//.test(url) && !url.startsWith(WEB)) shell.openExternal(url)
      return { action: url.startsWith(WEB) ? 'allow' : 'deny' }
    })
    showStatus('Starting ezcross-ems…')
    await startServices()
    // The root path is the marketing site; the app opens on the dashboard (or sign-in).
    if (!quitting) win.loadURL(`${WEB}/dashboard`)
  })
}
