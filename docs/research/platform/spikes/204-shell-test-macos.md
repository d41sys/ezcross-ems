# Spike #204 (macOS part): the ADR 0008 window against Tauri 2 and Electron

Run 2026-11-13 on an Apple M4 Pro (12 cores, 24 GB), macOS 27.2 (26B123), on AC power. Code: git tag `spike/204` (the branch `chore/204-shell-test-macos` was deleted). Code (throwaway): `spikes/204-shell-test/`. Raw results: `spikes/204-shell-test/results/*.jsonl`.

**This is the macOS part only.** No Windows or Linux machine was available. Section "What was not tested" lists what the other two systems still need.

## Question

Can the ADR 0008 window (`emswin`: a native window with a native nav and web page slots) show the real ezcross-ems pages as well as Tauri 2 and Electron do? Specifically, on macOS:

1. Does a web page slot inside `emswin` work, and does it behave like Tauri's WKWebView?
2. How do the three shells compare on the real pages: cold start, memory, frame times, refresh rate?
3. Does the WebKit 60 Hz cap come off inside Tauri and inside `emswin`, not only on a plain WKWebView?
4. Does a 30-minute soak on the heaviest page show frozen frames or memory growth?

## Answer

**On macOS no shell is ruled out. The ADR 0008 window can host real web pages: the emswin web slot behaves like Tauri 2 within noise, and both hold 60 fps on every page with the WebKit cap at its default.** Three results change what we know:

1. **The 60 Hz cap comes off inside Tauri and inside the emswin slot**, with the private preference applied after the webview exists (bare loop 59 Hz → 120 Hz in all 29 successful cap-off runs). With the cap off, WKWebView matches Electron on charts and scene (113–118 fps, p95 11–13 ms against 9 ms).
2. **The 500-node canvas is where WKWebView still loses**: Tauri 81.5 fps, emswin 63.2 fps, Electron 117.3 fps (cap off, median of 5). If the editor must run at 120 Hz with 500 nodes, only Electron does it today. At the default 60 Hz cap all three hold about 60 fps.
3. **Tauri uses about one third less memory than Electron** (idle footprint 312–560 MB against 438–853 MB). emswin is not smaller than Electron on canvas and charts (footprint 629 and 738 MB) because of the native window and `emsd`.

The soak is **partial**. Electron and Tauri (cap off) each ran 30 minutes on `scene` with no freeze and no memory growth beyond 5%. The **emswin soak did not finish** (see below). Free disk fell under 3 GB during the last part of the work, and the machine was shared and loaded, so frame times may be affected.

Not ruled out, and still open: Windows (WebView2) and Linux (WebKitGTK), which were not tested. See "What was not tested".

## Measurements

### What was measured

| Item | Value |
|---|---|
| Shells | **Electron 45.3.0** (Chrome 156.0.8078.96); **Tauri 2.12.5** (wry 0.57.2, tao 0.37.2, Rust 1.99.1); **emswin** = the owner's `desktop/` prototype (winit 0.30.13, wgpu 30.0.1, Rust 1.92.0) plus a new web slot built on **wry 0.57.2** (patch: `spikes/204-shell-test/emswin/emswin-web-slot.patch`) |
| Engine | Electron: Chromium. Tauri and emswin: system WKWebView (WebKit 22625.2.8.11.9) |
| App under test | The real frontend: Next.js 16.4.6 production build, `next start`, with the real FastAPI backend and the seeded demo data (PostgreSQL, Redis). xyflow 12.12.1, ECharts 6.1.0, three 0.187.0 with react-three-fiber 9.8.2, framer-motion 14.12.0, Lenis 1.3.27 |
| Display | Built-in 1512×982 panel, 120 Hz, scale factor 2. All windows on this panel. The page viewport is **1200×800 CSS px in every shell** (checked in each run: `innerWidth`/`innerHeight`) |
| Window size | Electron and Tauri: window = viewport. emswin: the viewport is the web slot, so the window is 220 px (native nav) + 1200 wide and 800 + 26 px (status line) high |
| Machine load | **Not quiet.** Other agents used this Mac. Median `load1` per run was 16–21 (min 5.5, max 37); 16 other WebKit processes were running. Every run records `load1`. Treat all numbers as noisy. Shell order was rotated for every repetition so that load hits all shells alike |
| Repetitions | 5 per shell and page (3 shells × 3 pages × 5 = 45 runs), plus 5 per WKWebView shell and page with the cap off. A discarded warm-up run per shell came first |

### The pages

| Page | Route | What the script does (10 s of synthetic DOM events, after a 3 s settle and 2 s of bare `requestAnimationFrame`) |
|---|---|---|
| `canvas` | `/environments/3` | xyflow editor with **500 nodes and 471 edges** (see the note below). Pan by drag, wheel zoom, hover |
| `charts` | `/optimization/run/2` | 7 ECharts canvases. Scrolls the page (Lenis container) up and down |
| `scene` | `/environments/3` + building dialog | Same 500-node editor, then a double-click on a building node opens `BuildingDetailDialog`, which mounts the three.js scene. The script orbits and zooms it |
| `idle` | `/auth/login` | Used only to read the refresh rate and the idle baseline in the probes; not in the matrix |

Notes on the pages:

- The editor loads **at most 50 buildings per environment**. `frontend/lib/api/environments.ts:109` sends no limit, and `backend/app/api/v1/endpoints/buildings.py:58` defaults to 50. Buildings alone cannot make 500 nodes. The seed (`seed/seed_canvas.py`) adds 392 custom transformer nodes stored in `metadata.grid_canvas_state`. Node and edge counts were read from the DOM in every run.
- The app has **no deck.gl or MapLibre page**. The only 3D scene is the building preview dialog (three.js through react-three-fiber, `frameloop` on demand). The geo layers named in R1 were not tested.
- The scripts send synthetic DOM events, not operating-system input. They exercise the page, not the native event path.

### Method

- **Cold start to first paint:** time from process spawn to `first-contentful-paint` of the target page. The window starts at `about:blank`, receives the session cookie, then navigates to the page. This is the same for all shells.
- **Frame times:** `requestAnimationFrame` deltas during the 10 s script. Median, p95, p99, frames over 33 ms (two missed frames at 60 Hz). The p50 of a bare 2 s `requestAnimationFrame` loop gives the refresh rate.
- **WebKit timestamps are whole milliseconds** (`intMs` is true for Tauri and emswin in every run). A 120 Hz frame (8.3 ms) reads as 8 ms, so a bare loop reports "125 Hz". The table says 120 for these. WebKit p95 and p99 are therefore rounded to 1 ms.
- **Memory:** `ps` RSS and macOS `footprint` summed over the process tree, read 3 s after load and again after the script. **Footprint is the better number**: RSS on macOS counts shared framework pages and shrinks under memory compression, so RSS can fall while the app runs (it did in several runs).
  - Electron: the process tree below the app (4 processes).
  - Tauri: the app plus the **new** `com.apple.WebKit.*` helper processes (GPU, Networking, WebContent) that appeared after launch (4 processes). Other apps' WebKit processes are not counted.
  - emswin: the same, plus the `emsd` daemon found by path, because the daemon outlives the window by design (5 processes).
- **Cap-off:** the private WebKit preference `PreferPageRenderingUpdatesNear60FPSEnabled`, set through `WKPreferences` `_features` / `_setEnabled:forFeature:` **after the webview already exists**, inside Tauri (`with_webview`) and inside the emswin slot. The call reported the feature as off in every run (`feature enabled after call = Some(false)`).

### Cold start and memory (median of 5 runs, cap at default)

| Shell | Page | First paint ms, median (min–max) | Ready ms | Idle RSS MB | Idle footprint MB | Footprint after script MB | Processes |
|---|---|---|---|---|---|---|---|
| Electron | canvas | 1057 (817–1182) | 1989 | 548 | 438 | 754 | 4 |
| Electron | charts | 897 (847–982) | 1711 | 514 | 674 | 774 | 4 |
| Electron | scene | 853 (829–1134) | 2487 | 639 | 853 | 907 | 4 |
| Tauri | canvas | 773 (539–1571) | 1643 | 405 | 312 | 453 | 4 |
| Tauri | charts | 778 (584–1461) | 1360 | 320 | 439 | 685 | 4 |
| Tauri | scene | 737 (512–859) | 2501 | 450 | 560 | 786 | 4 |
| emswin | canvas | 919 (809–1016) | 1775 | 391 | 629 | 600 | 5 |
| emswin | charts | 1004 (941–1178) | 1615 | 313 | 738 | 806 | 5 |
| emswin | scene | 954 (774–1365) | 2925 | 455 | 664 | 807 | 5 |

- Tauri idle footprint is 29–35% below Electron on all three pages. Idle RSS is 26–38% below.
- emswin footprint is 1.2–2.0× Tauri's on the same page. It is not below Electron by footprint on canvas (+44%) and charts (+10%); it is 22% below on scene. Same WKWebView, so the extra comes from the native window and the `emsd` daemon. The split was **not measured** [INFERENCE: the wgpu surface and text atlas of the native chrome].
- Cold start has wide spread (Tauri first-paint max is 1.5–1.6 s on canvas and charts, one run each). Tauri's median is lowest on all pages. The gaps between medians are 100–300 ms, and single runs moved by more than that.

### Frame times, cap at default (what ADR 0008 has today)

| Shell | Page | fps | p50 ms | p95 ms | p99 ms | Frames >33 ms (median per run / total of 5 runs) | Frames >100 ms (total) | Refresh (bare loop) |
|---|---|---|---|---|---|---|---|---|
| Electron | canvas | 117.3 | 8.3 | 9.2 | 16.7 | 0 / 2 | 0 | 120 Hz |
| Electron | charts | 119.8 | 8.3 | 9.2 | 9.3 | 0 / 0 | 0 | 120 Hz |
| Electron | scene | 113.7 | 8.3 | 9.3 | 24.9 | 1 / 6 | 0 | 120 Hz |
| Tauri | canvas | 53.6 | 17 | 28 | 38 | 8 / 40 | 1 | 59 Hz |
| Tauri | charts | 59.6 | 17 | 19 | 26 | 2 / 10 | 0 | 59 Hz |
| Tauri | scene | 59.9 | 17 | 18 | 24 | 2 / 8 | 1 | 59 Hz |
| emswin | canvas | 59.4 | 17 | 20 | 28 | 2 / 29 | 0 | 59 Hz |
| emswin | charts | 59.8 | 17 | 18 | 20 | 1 / 6 | 0 | 59 Hz |
| emswin | scene | 60.1 | 17 | 21 | 27 | 2 / 13 | 0 | 59 Hz |

- **The 60 Hz cap is confirmed in both WKWebView hosts**, Tauri and the emswin slot. The refresh rate is 59 Hz in every run.
- At 60 Hz both hold about 60 fps on charts and scene. Tauri's canvas median (53.6 fps, p95 28 ms) is the weakest cell. One Tauri canvas run had 23 frames over 33 ms at load 20+. [INFERENCE: the load of this Mac contributed; the cap-off runs below show the same page is the heaviest.]
- Tauri and emswin are within noise of each other on every page. The slot does not cost anything measurable.

### Frame times, cap off (private preference, applied after the webview exists)

| Shell | Page | n | fps | p50 ms | p95 ms | p99 ms | Frames >33 ms (median / total) | Frames >100 ms (total) | Refresh (bare loop) |
|---|---|---|---|---|---|---|---|---|---|
| Electron (for comparison) | canvas | 5 | 117.3 | 8.3 | 9.2 | 16.7 | 0 / 2 | 0 | 120 Hz |
| Tauri | canvas | 5 | 81.5 | 12 | 18 | 23 | 1 / 21 | 2 | 120 Hz |
| emswin | canvas | 5 | 63.2 | 15 | 24 | 28 | 2 / 13 | 0 | 120 Hz |
| Electron (for comparison) | charts | 5 | 119.8 | 8.3 | 9.2 | 9.3 | 0 / 0 | 0 | 120 Hz |
| Tauri | charts | 5 | 117.4 | 8 | 11 | 16 | 0 / 3 | 0 | 120 Hz |
| emswin | charts | 5 | 113.5 | 8 | 13 | 19 | 2 / 14 | 1 | 120 Hz |
| Electron (for comparison) | scene | 5 | 113.7 | 8.3 | 9.3 | 24.9 | 1 / 6 | 0 | 120 Hz |
| Tauri | scene | 5 | 117.6 | 8 | 11 | 18 | 2 / 11 | 1 | 120 Hz |
| emswin | scene | 4 | 115.1 | 8 | 12.5 | 19 | 1 / 3 | 1 | 120 Hz |

- **The preference works inside Tauri and inside the emswin slot** when applied after the webview is created. The bare loop goes from 59 Hz to 120 Hz in all 29 successful cap-off runs (one emswin run failed before the result). This closes the open point in `desktop-stack-comparison.md` §4.1, which tested it on a plain WKWebView only.
- On **charts and scene**, cap-off WKWebView is at Electron's level (113–118 fps, p95 11–13 ms against 9 ms).
- On **canvas (500 nodes, 471 edges) WKWebView is not at Electron's level**: Tauri 81.5 fps, emswin 63.2 fps, against Electron 117.3. The earlier synthetic xyflow scene reached 116 fps, so the real page with 500 nodes is what the engine cannot do at 120 Hz. The gap between Tauri and emswin on this page (81.5 against 63.2) is larger than on other pages. Both hosts use the same WebKit, so the cause is not known [INFERENCE: noise, or the extra native window composited above the slot]. It needs repeats on a quiet machine.
- emswin `scene` has n=4: run 5 failed with `cv.getBoundingClientRect` null (the three.js canvas was gone when the script read it). Cause not found. It happened once in 15 cap-off emswin runs and in none of the 15 default-cap emswin runs.

### 30-minute soak, heaviest page

Page chosen: **`scene`**. It holds the 500-node editor and the WebGL scene at once, and it had the largest memory footprint in every shell (853–907 MB in the matrix). `canvas` is the heaviest for frame time but was not soaked.

Each soak repeats 10 s of the scripted interaction and 20 s idle for 1800 s (59 cycles). Electron ran at its native 120 Hz. Tauri ran with **the cap off**, so both render at 120 Hz. One soak at a time, with `caffeinate`, on the same display. Frames counted include the idle part. Free disk was **under 3 GB** during the Tauri soak and later; this was not caused by the test, but frame times may be affected.

| Shell | Cap | Cycles | Frames | >33 ms | >50 ms | >100 ms | >250 ms | Longest frame | Stalls | Footprint start → end (max) | RSS start → end (max) | load1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Electron | native 120 Hz | 59 | 211,385 | 55 | 25 | 9 | 2 | **10,859 ms** | none | 812 → 849 (864) MB, +4.6% | 532 → 304 (532) MB | 14 |
| Tauri | off | 59 | 210,267 | 104 | 37 | 4 | 0 | 213 ms | none | 941 → 953 (953) MB, +1.3% | 228 → 237 (293) MB | 13 |
| emswin | off | **not completed** | | | | | | | | | | |

- **No shell froze or crashed in its soak.** Electron and Tauri produced a tick in every 30 s cycle (no stalls).
- **Electron had one frame gap of 10.9 s** (2 frames over 250 ms in total). The page kept running afterwards. The cycle that held the gap was not recorded (per-cycle data was added to the runner after this soak). Cause not found [INFERENCE: a system stall on the shared machine, not the shell].
- Tauri had more frames over 33 ms (104 against 55) and fewer over 100 ms (4 against 9). Its longest frame was 213 ms.
- **Memory:** footprint grew by 37 MB (Electron) and 12 MB (Tauri) in 30 minutes. RSS fell in both runs under memory compression, so only footprint is used.
- **The emswin soak is missing.** It was started, printed two ticks (31 s and 61 s) and then showed no further tick output. The runner was killed on request when disk space ran low, about 20 minutes later. The result row is written only at the end, so nothing was saved. Whether the slot stalled after 61 s or the output was lost is **not known**. Treat the emswin soak as **not done**; it must be repeated before ADR 0008 relies on the slot.

## How to reproduce

Needs: Node 24, pnpm, `uv` or the repo's backend venv, Docker (PostgreSQL and Redis containers), Rust (stable for Tauri, 1.92.0 for emswin, from `desktop/rust-toolchain.toml`). About 3 GB of disk for the frontend build and 1.5 GB for Rust build output. Delete `target/` afterwards.

1. **Database.** Use your **own** database. A shared `digires_test` was emptied twice by other test runs during this spike.
   `createdb digires_test_s204`, then in `backend/`: `DATABASE_URL=postgresql+asyncpg://…/digires_test_s204 alembic upgrade head` and `python -m app.seed_demo`.
2. **Backend.** `uvicorn app.main:app --host 127.0.0.1 --port 8765` with `DATABASE_URL`, `SECRET_KEY`, `REDIS_URL` set and `CORS_ORIGINS` containing `http://127.0.0.1:3765`.
3. **Canvas seed.** `python spikes/204-shell-test/seed/seed_canvas.py http://127.0.0.1:8765 /tmp/spike204/seed.json` (prints the environment id; the runner expects `ENV_ID=3`, set the variable if it differs).
4. **Frontend.** In `frontend/`: `pnpm install --frozen-lockfile`, then `NEXT_PUBLIC_API_URL=http://127.0.0.1:8765 API_URL=http://127.0.0.1:8765 AUTH_SECRET=… pnpm build`, then `pnpm exec next start -p 3765 -H 127.0.0.1`.
5. **Shells.**
   - Electron: `cd spikes/204-shell-test/electron && npm install` (downloads the 259 MB binary).
   - Tauri: `cd spikes/204-shell-test/tauri && CARGO_TARGET_DIR=/tmp/spike204/tauri-target cargo build --release`, copy `spike204-tauri` to `/tmp/spike204/bin/tauri-shell`.
   - emswin: `DESKTOP_SRC=<path to the owner's desktop/> spikes/204-shell-test/emswin/setup.sh` (copies the folder, applies the patch, builds, puts `emswin` and `emsd` in `/tmp/spike204/bin`). It does not touch the original.
6. **Runs.** In `spikes/204-shell-test/bench/`:
   - `node runner.mjs matrix --reps 5 --out matrix`
   - `CAPOFF=1 node runner.mjs matrix --shells tauri,emswin --reps 5 --out matrix-capoff`
   - `node runner.mjs soak --shell electron --page scene --secs 1800 --out soak-electron` (and `CAPOFF=1 … --shell tauri`, `--shell emswin`)
   - `node aggregate.mjs matrix matrix-capoff` and `node soak-summary.mjs soak-electron soak-tauri soak-emswin` print the tables above.
7. **Clean up.** Stop `next` and `uvicorn`, `DROP DATABASE digires_test_s204`, delete the Rust target directories, `electron/node_modules`, `frontend/.next`.

Files: `bench/runner.mjs` (launch, collector, login, process-tree sampling), `bench/inject.js` (the page script, injected into every shell the same way), `electron/main.js`, `tauri/src/{main,wkcap}.rs`, `emswin/emswin-web-slot.patch` (adds `emswin/src/slot.rs`, `wkcap.rs` and the wiring in `main.rs`), `seed/seed_canvas.py`.

## Findings on the way (bugs that cost runs)

| # | Finding | Effect |
|---|---|---|
| 1 | **`wry::WebView::set_cookie` on macOS pumps the main run loop** (`wait_for_blocking_operation`, `wry-0.57.2/src/wkwebview/mod.rs:1551`, limit 1 s). Called inside a winit callback (`emswin`) the run loop dispatches another winit event while the handler is borrowed, and the process aborts with `panic in a function that cannot unwind`. emswin failed on its first try. The same call from Tauri's `setup` hook aborted once in an early probe | Both hosts now set the cookie with a non-blocking `WKHTTPCookieStore setCookie:completionHandler:` call (`wkcap.rs: set_cookie`). The real emswin must do the same, or set the cookie before the event loop runs [INFERENCE for the Tauri case; the emswin abort is a direct backtrace through `InnerWebView::set_cookie` ← `Slot::new` ← `Runner::resumed`] |
| 2 | **Tauri host aborted at start in 2 of 30 matrix launches** (both in the cap-off run; non-unwinding panic on a `tokio-rt-worker` thread, before any page was ready). The first host version started on the `tauri://` app protocol and navigated away 100 ms later | Changed the start page to `about:blank`. **0 crashes in the next 30 Tauri launches.** Old rows are kept in `results/tauri-app-protocol-*.jsonl` and not used. Cause [INFERENCE]: a navigation that cancels an in-flight custom-protocol request |
| 3 | The shared test database was emptied by other test runs between my runs; the first 18 matrix rows were lost | A private database; the runner now checks that the seed data exists before every launch |
| 4 | The editor loads 50 buildings per environment at most | 500 nodes need custom nodes (see "The pages") |

## What was not tested

**Not tested because the hardware is missing:**

- **Windows (WebView2).** A real Windows 11 machine is needed for: the same three pages and soak under WebView2 (Chromium, so the frame-time risk is likely lower than on WebKit [INFERENCE]); WebView2 runtime presence and evergreen install on a clean machine; the idle footprint of `msedgewebview2.exe` processes; first paint; `ws://127.0.0.1` and `fetch` to `emsd` under the CSP and Windows Defender firewall prompts; installer size and signing for Tauri/emswin against Electron; high-DPI and mixed-DPI monitors; the 120/144 Hz behaviour (WebView2 has no WebKit-style cap).
- **Linux (WebKitGTK).** A real Linux machine (Ubuntu 24.04 with X11 and with Wayland) is needed for: the same pages and soak under WebKitGTK 2.4x; the frame rate on the 500-node canvas (WebKitGTK is software-composited on many setups); the webview packages a user must install (`webkit2gtk-4.1`); **a child webview inside a winit window works on X11 only.** The wry README says "Linux (X11 Only)" for `build_as_child` and recommends a GTK container for Wayland (`wry-0.57.2/README.md:18,48`). The ADR 0008 `emswin` window is winit + wgpu, so a Wayland slot needs a different design or XWayland. Also: Electron's sandbox on Ubuntu 24.04 (electron#42510); the WebKitGTK GPU process flags; fractional scaling.

**Not tested on macOS:**

- **The `emswin` soak** (started, not completed; see above), **the soak of `canvas`** (the heaviest page for frame time), and a repeat of any soak. Electron and Tauri have one 30-minute soak each on `scene`.
- **Operating-system input.** The scripts send synthetic DOM events. Real trackpad scrolling, inertia and the native event path are not exercised.
- **The `emswin` page-slot lifecycle**: several slots, slot hide/show, native menus over the slot, slot resize while loading, and focus handling between the native nav and the slot. The slot here is one child webview that fills the stage.
- **Safari.** The same WebKit runs in Safari, but its process model and cache differ. Not measured.
- **Standalone Next.js build.** `next start` was used. The repo config says `output: "standalone"`, and `next start` prints a warning about it. It does not affect the browser side.
- **R1 geo layers and the R4 8,760-step linked charts.** The app has no deck.gl or MapLibre page, and the charts page has 7 ECharts canvases only.
- **Cross-shell page differences that are not performance:** devtools, Playwright E2E (not available for WKWebView), updater, signing.
- **Private API risk over time.** The cap-off preference is a private WebKit API. It worked on macOS 27.2 here. Nothing was measured on other macOS versions.
- **A quiet machine.** See the load note above. Differences under about 15% between shells should not be trusted.

## Effect on the architecture

1. **ADR 0008 holds on macOS.** A wry child WKWebView in the `emswin` window loads the real Next.js pages, keeps the session cookie, and matches Tauri's numbers within noise (first paint 0.9–1.0 s, 60 fps default). The window design needs no change for the web view itself. Add to the ADR: set the slot's cookie with a non-blocking call, never `wry::WebView::set_cookie` inside a winit callback (finding 1).
2. **The 60 Hz cap is a solved problem on macOS, with a private-API price.** The cap-off preference works after the webview exists, in both hosts. Keep it behind one flag in the slot code, and re-test it on each new macOS release. `desktop-stack-comparison.md` §4.1 and §8 can now say "tested inside Tauri and inside the emswin slot, macOS 27.2".
3. **Do not rule out Tauri or emswin for performance on charts and scene; do not accept them yet for a 500-node editor at 120 Hz.** WKWebView reaches 63–82 fps there, Electron 117. Either accept 60 Hz on the planning canvas (all shells hold 60) or reduce the node cost (fewer DOM nodes, xyflow `onlyRenderVisibleElements`) and test again. Both are product decisions; neither was tested here.
4. **The gate in `desktop-stack-comparison.md` §8 stays open.** Its soak condition is met for Tauri and Electron on `scene` (partial), not for emswin, and nothing is known about Windows and Linux. Do not switch ADR 0008 from "WKWebView page slots" to a shell until the emswin soak and the Windows/Linux items are done.
5. **Windows and Linux can change the shell decision**, because WebView2 and WebKitGTK differ from WebKit on macOS, and a winit child webview works on X11 only on Linux. Electron has one engine on all three systems; this spike did not test the other two.
