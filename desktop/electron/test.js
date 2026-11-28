// Local smoke test: needs PostgreSQL and Redis, starts the real app and checks it stops cleanly.
// Playwright comes from the frontend install, so this folder adds no dependency.
const assert = require('assert')
const { execFileSync } = require('child_process')
const fs = require('fs')
const net = require('net')
const path = require('path')

const frontend = path.resolve(__dirname, '../../frontend')
const { _electron } = require(require.resolve('playwright', { paths: [frontend] }))
const backend = fs.realpathSync(path.resolve(__dirname, '../../backend'))

const portOpen = (port) =>
  new Promise((resolve) => {
    const socket = net.connect(port, 'localhost')
    socket.on('connect', () => (socket.destroy(), resolve(true)))
    socket.on('error', () => resolve(false))
  })

// Workers of this checkout: celery processes whose working directory is its backend folder.
function workers() {
  let pids = []
  try {
    pids = execFileSync('pgrep', ['-f', 'celery -A app.tasks.celery_app']).toString().split('\n').filter(Boolean)
  } catch {
    return []
  }
  return pids.filter((pid) => {
    try {
      return execFileSync('lsof', ['-a', '-p', pid, '-d', 'cwd', '-Fn']).toString().includes(`n${backend}\n`)
    } catch {
      return false
    }
  })
}

async function until(check, what, seconds) {
  for (let i = 0; i < seconds * 2; i++) {
    if (await check()) return
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
  assert.fail(`${what} did not happen within ${seconds} s`)
}

;(async () => {
  assert(!(await portOpen(3210)) && !(await portOpen(8010)), 'Ports 3210 and 8010 must be free before the test')
  const started = Date.now()
  const app = await _electron.launch({ executablePath: require('electron'), args: [__dirname] })
  try {
    const page = await app.firstWindow()
    // Polled: the status page is replaced by the app, which aborts a plain waitForURL.
    await until(() => /\/(auth\/login|dashboard)/.test(page.url()), 'login page or dashboard', 240)
    console.log(`window shows ${new URL(page.url()).pathname} after ${((Date.now() - started) / 1000).toFixed(1)} s`)
    const health = await fetch('http://localhost:8010/health')
    assert.strictEqual(health.status, 200, `GET /health answered ${health.status}`)
  } finally {
    await app.close()
  }
  await until(async () => !(await portOpen(3210)) && !(await portOpen(8010)), 'ports 3210 and 8010 free', 30)
  await until(() => workers().length === 0, 'worker stopped', 30)
  console.log('ok: window opened, backend healthy, ports free and worker stopped after quit')
})().catch((error) => {
  console.error(error)
  process.exit(1)
})
