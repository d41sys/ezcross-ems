# ezcross-ems desktop window

The desktop app's window: Electron showing the same web interface as the browser version (`docs/adr/0012-desktop-window-electron.md`).

## Run

PostgreSQL and Redis must be running (`docker compose up -d postgres redis`), and the frontend and backend must be installed once (see `AGENTS.md`).

```sh
cd desktop/electron
pnpm install   # once
pnpm start     # builds the frontend, then opens the window
pnpm dev       # same, with the Next dev server instead of a build
pnpm test      # local smoke test: starts the app, checks it, quits, checks nothing is left running
```

`pnpm start` builds the frontend on every start (a few seconds when nothing changed; the window shows "Building the app") and serves it from `frontend/.next/standalone`. A failed build shows its output in an error dialog. The app starts the backend on port 8010, the frontend on port 3210 and a Celery worker with 2 processes, shows the window when both answer, and stops all three when it quits. Their logs go to the terminal. A sign-in made here is kept in the app's own profile and does not touch browser sessions.

`pnpm test` is local only: it needs PostgreSQL and Redis, ports 3210 and 8010 free, and the frontend install (it uses Playwright from there). It is not part of CI.

## Limits

- This is a development launcher. It runs the services from source in this checkout; there is no installer and no bundled Python, PostgreSQL or Redis. Packaging and the supervisor are #229 and not decided.
- Tested on macOS only. The Windows branch (`taskkill`) is written and not run.
- With `pnpm dev` the first visit to each page is slow while `next dev` compiles it.
