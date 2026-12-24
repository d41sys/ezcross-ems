// Local smoke test: needs PostgreSQL and Redis, starts the real app and checks it stops cleanly.
// Playwright comes from the frontend install, so this folder adds no dependency.
const assert = require('assert')
const { execFileSync } = require('child_process')
const fs = require('fs')
const net = require('net')
const path = require('path')

const EXPECTED_CLOSED_PORT_ERRORS = new Set(['ECONNREFUSED', 'ETIMEDOUT', 'EHOSTUNREACH', 'ENETUNREACH'])
const EXEC_TIMEOUT_MS = 5000

function formatError(error) {
  if (error instanceof Error) return error.message || error.name || 'Error'
  if (typeof error === 'string') return error
  try {
    return JSON.stringify(error)
  } catch (stringifyError) {
    return `${Object.prototype.toString.call(error)} (${String(stringifyError)})`
  }
}

function logDiag(level, event, details = {}) {
  try {
    process.stderr.write(`[electron-test] ${JSON.stringify({ level, event, ...details })}\n`)
  } catch (writeError) {
    if (writeError && typeof writeError === 'object' && writeError.code === 'EPIPE') return
  }
}

function portOpen(port, { host = 'localhost', timeoutMs = 2000, log = logDiag } = {}) {
  return new Promise((resolve) => {
    let settled = false
    const finish = (open) => {
      if (settled) return
      settled = true
      socket.destroy()
      resolve(open)
    }
    const socket = net.connect(port, host)
    socket.setTimeout(timeoutMs)
    socket.on('connect', () => finish(true))
    socket.on('timeout', () => finish(false))
    socket.on('error', (error) => {
      const code = error && typeof error === 'object' ? error.code : undefined
      if (!code || !EXPECTED_CLOSED_PORT_ERRORS.has(code)) {
        log('warn', 'port_probe_error', { port, host, code, error: formatError(error) })
      }
      finish(false)
    })
  })
}

function parsePgrepOutput(output) {
  return String(output)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((pid) => /^\d+$/.test(pid))
}

// Workers of this checkout: celery processes whose working directory is its backend folder.
function workers({
  execFileSyncFn = execFileSync,
  backendDir = fs.realpathSync(path.resolve(__dirname, '../../backend')),
  log = logDiag,
} = {}) {
  let pids = []
  try {
    const out = execFileSyncFn('pgrep', ['-f', 'celery -A app.tasks.celery_app'], {
      timeout: EXEC_TIMEOUT_MS,
      encoding: 'utf8',
    })
    pids = parsePgrepOutput(out)
  } catch (error) {
    const status = error && typeof error === 'object' ? error.status : undefined
    // pgrep exits 1 when no process matches.
    if (status === 1) return []
    log('warn', 'pgrep_failed', { status, error: formatError(error) })
    return []
  }
  return pids.filter((pid) => {
    try {
      const out = execFileSyncFn('lsof', ['-a', '-p', pid, '-d', 'cwd', '-Fn'], {
        timeout: EXEC_TIMEOUT_MS,
        encoding: 'utf8',
      })
      return String(out).includes(`n${backendDir}\n`)
    } catch (error) {
      const status = error && typeof error === 'object' ? error.status : undefined
      // Process may have exited between pgrep and lsof (lsof exits 1).
      if (status !== 1) {
        log('warn', 'lsof_failed', { pid, status, error: formatError(error) })
      }
      return false
    }
  })
}

async function until(check, what, seconds, intervalMs = 500) {
  assert(typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0, 'timeout seconds must be positive')
  const attempts = Math.max(1, Math.ceil((seconds * 1000) / intervalMs))
  for (let i = 0; i < attempts; i++) {
    if (await check()) return
    await new Promise((resolve) => setTimeout(resolve, intervalMs))
  }
  assert.fail(`${what} did not happen within ${seconds} s`)
}

async function runSmokeTest() {
  const frontend = path.resolve(__dirname, '../../frontend')
  const { _electron } = require(require.resolve('playwright', { paths: [frontend] }))
  const backendDir = fs.realpathSync(path.resolve(__dirname, '../../backend'))

  const allFree = async () => !(await portOpen(3210)) && !(await portOpen(8010)) && !(await portOpen(8790, { host: '127.0.0.1' }))
  assert(await allFree(), 'Ports 3210, 8010 and 8790 must be free before the test')
  const started = Date.now()
  const app = await _electron.launch({ executablePath: require('electron'), args: [__dirname] })
  let primaryError
  try {
    const page = await app.firstWindow()
    // Polled: the status page is replaced by the app, which aborts a plain waitForURL.
    await until(() => /\/(auth\/login|dashboard)/.test(page.url()), 'login page or dashboard', 240)
    console.log(`window shows ${new URL(page.url()).pathname} after ${((Date.now() - started) / 1000).toFixed(1)} s`)
    const health = await fetch('http://localhost:8010/health', { signal: AbortSignal.timeout(5000) })
    assert.strictEqual(health.status, 200, `GET /health answered ${health.status}`)
    await until(() => portOpen(8790, { host: '127.0.0.1' }), 'agent server listening', 30)
  } catch (error) {
    primaryError = error
    throw error
  } finally {
    try {
      await app.close()
    } catch (closeError) {
      logDiag('error', 'app_close_failed', { error: formatError(closeError) })
      if (!primaryError) throw closeError
    }
  }
  await until(allFree, 'ports 3210, 8010 and 8790 free', 30)
  await until(() => workers({ backendDir }).length === 0, 'worker stopped', 30)
  console.log('ok: window opened, backend healthy, agent listening, ports free and worker stopped after quit')
}

if (require.main === module) {
  runSmokeTest().catch((error) => {
    console.error(error)
    process.exit(1)
  })
}

module.exports = {
  portOpen,
  parsePgrepOutput,
  workers,
  until,
  runSmokeTest,
}
