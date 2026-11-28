# Spike #205: site-model rules library in the browser

Run 2026-11-12 on an Apple M4 Pro, macOS 27.2 (Darwin 27.2.0). Code: git tag `spike/205` (the branch `chore/205-site-model-wasm-spike` was deleted after merge). Spike code (throwaway): `spikes/205-site-model-wasm/` plus the Next.js page `frontend/app/spike-wasm/`, `frontend/lib/spike-wasm/`, `frontend/public/spike-wasm/`.

## Question

Can one Rust site-model rules library, compiled to WebAssembly, be loaded and called in the browser both under the CURRENT Next.js frontend build and under Vite? How big is it and how long does one validation take?

## Answer

**Loads under Next.js: yes. Loads under Vite: yes.** A Rust crate with three real rules (incompatible carrier, dangling connection, missing required connection), built with `wasm-bindgen --target web` and `wasm-opt -Os`, is 105,461 bytes raw and 47,204 bytes gzip -9. It loaded and validated in headless Chromium 158 under the repo's Next.js 16.4.6 (Turbopack) in `next dev`, in `next build` + `next start`, and in `next build` + the `output: 'standalone'` server the Dockerfile uses. It also loaded under Vite 8.3.8 in `vite` dev and in `vite build` + `vite preview`. No bundler config was needed in either; the generated `init()` default (`new URL('..._bg.wasm', import.meta.url)`) and the explicit `init('/path.wasm')` from `public/` both worked in all five setups. Cold instantiate is 6 to 8 ms in the production builds (about 430 ms under `next dev`, cause not investigated). One validation of a 100-asset model takes about 0.115 ms and of a 1,000-asset model about 1.13 ms (amortised over 100 back-to-back calls), well under a 4 ms budget with `JSON.stringify` and `JSON.parse` of the result included (median 1.3 ms for 1,000 assets). The only failure met was a build-tool flag, not a bundler problem (see Measurements, "Failure messages"). Caveat: the crate has 3 rules; a 50-rule crate will be larger, and this spike did not measure that.

## Measurements

### Environment and tools (all measured/printed in this run)

| Item | Value |
|---|---|
| Machine | Apple M4 Pro, macOS 27.2 |
| Rust | `rustc 1.99.1`, `cargo 1.99.1`; target `wasm32-unknown-unknown` added with `rustup target add wasm32-unknown-unknown` (was not installed) |
| wasm-bindgen | crate `=0.2.130`; CLI `wasm-bindgen 0.2.130`, installed with `cargo install wasm-bindgen-cli --version 0.2.130` (about 40 s; 419 MB build dir deleted afterwards) |
| wasm-opt | **not installed** on the machine; used `wasm-opt version 132` from the npm package `binaryen@132.0.0` (installed in `/tmp`, 104 MB). `wasm-pack` was not installed and not used. |
| Node | v24.22.2 |
| Next.js | 16.4.6, Turbopack (printed `▲ Next.js 16.4.6 (Turbopack)` for dev and build), repo `next.config.mjs` unchanged |
| Vite | 8.3.8 with `@vitejs/plugin-react` 6.3.0 |
| Playwright | 1.65.0 (frontend's), headless Chromium `158.0.8127.18` |
| Release profile | `opt-level = "s"`, `lto = true`, `codegen-units = 1`, `panic = "abort"`, `strip = true` |

### Library

| Item | Value |
|---|---|
| Rules | `incompatible_carrier` (ac/dc/heat port to a different carrier), `dangling_connection` (missing asset or port), `missing_required_connection` (SOLAR_PV, BATTERY, EV_CHARGER, HEAT_PUMP with no connection) |
| Input shape | JSON `{assets:[{id,type,ports:[{id,carrier}]}], connections:[{id,source,sourceHandle,target,targetHandle}]}`; connection fields and handle ids (`elec-out`, `heat-in`) follow `GridCanvasCustomEdge` (`frontend/types/environment-metadata.ts:94`); asset types follow the backend `AssetType` enum. The `ports` array is new: today's canvas has no carrier on ports (planning-canvas §4.1). |
| Tests | 5 JSON cases in `rules/tests/cases/*.site.json` with `*.issues.json`, plus a bad-JSON test; `cargo test` : 2 passed, 0 failed |

### Size

| Artifact | Bytes |
|---|---|
| `cargo build --release --target wasm32-unknown-unknown` output | 136,988 |
| after `wasm-bindgen --target web` (no wasm-opt) | 115,746 raw, 47,774 gzip -9 |
| **after `wasm-opt -Os` (shipped)** | **105,461 raw, 47,204 gzip -9** |
| JS glue `ezc_site_rules.js` | 8,209 |
| Observed transfer, `next start`/standalone (gzip by the Next server) | 47,854 transfer, 47,554 body, 105,461 decoded |
| Observed transfer, `vite preview` (no compression) | 105,761 transfer |
| Vite's own report of the built asset | 105.46 kB, gzip 47.90 kB |

### Load and validation time, headless Chromium

Each row: 10 cold page loads (fresh browser context each time), 100 timed validations after 10 warm-up runs per size, per load; table values are the median across the 10 loads of each load's own statistic. "init" = `await init(...)` from call to resolved (fetch + compile + instantiate). `performance.now()` in Chromium without cross-origin isolation has 0.1 ms resolution, so the per-call median/p95 below are quantised to 0.1 ms; "amortised" is one loop of 100 back-to-back calls divided by 100 and is the better figure. "Validate" = string in, string out. "Round trip" = `JSON.stringify` + validate + `JSON.parse` of the result.

Models: 100 assets (22,019 bytes JSON, 120 connections, 59 issues) and 1,000 assets (224,356 bytes JSON, 1,200 connections, 588 issues); both generated by `shared/bench.ts` with about 5% bad carriers and 4% dangling targets.

| Setup | Mode | init median (min / max) ms | 100 assets: validate median / p95 / amortised ms | 1,000 assets: validate median / p95 / amortised ms | 1,000 assets: round trip median / p95 ms |
|---|---|---|---|---|---|
| Next dev (Turbopack) | `init()` | 431.1 (425.5 / 471.9) | 0.1 / 0.2 / 0.113 | 1.1 / 1.2 / 1.189 | 1.3 / 1.5 |
| Next dev (Turbopack) | `init('/public path')` | 429.7 (422.2 / 456.1) | 0.1 / 0.2 / 0.111 | 1.1 / 1.3 / 1.147 | 1.3 / 1.5 |
| **Next build + `next start`** | `init()` | 7.8 (6.8 / 10.0) | 0.1 / 0.2 / 0.115 | 1.1 / 1.2 / 1.137 | 1.4 / 1.5 |
| **Next build + `next start`** | `init('/public path')` | 7.6 (7.0 / 13.4) | 0.1 / 0.2 / 0.115 | 1.1 / 1.2 / 1.132 | 1.3 / 1.5 |
| Next build + standalone `server.js` | `init()` | 7.7 (6.7 / 12.7) | 0.1 / 0.2 / 0.115 | 1.1 / 1.2 / 1.137 | 1.4 / 1.5 |
| Next build + standalone `server.js` | `init('/public path')` | 7.4 (6.8 / 8.4) | 0.1 / 0.2 / 0.116 | 1.1 / 1.2 / 1.130 | 1.3 / 1.5 |
| Vite dev | `init()` | 5.0 (2.2 / 18.3) | 0.1 / 0.2 / 0.114 | 1.1 / 1.2 / 1.129 | 1.3 / 1.5 |
| Vite dev | `init('/public path')` | 4.4 (1.8 / 4.6) | 0.1 / 0.2 / 0.114 | 1.1 / 1.2 / 1.132 | 1.3 / 1.5 |
| **Vite build + `vite preview`** | `init()` | 6.5 (5.0 / 8.9) | 0.1 / 0.2 / 0.116 | 1.1 / 1.2 / 1.124 | 1.3 / 1.5 |
| **Vite build + `vite preview`** | `init('/public path')` | 5.9 (1.9 / 9.4) | 0.1 / 0.2 / 0.114 | 1.1 / 1.2 / 1.123 | 1.3 / 1.5 |

Observed `.wasm` fetch (`PerformanceResourceTiming.duration`, localhost): about 3.2 ms (Next prod, gzip), about 1.0 ms (Vite). Not meaningful as network time. The 100-asset round-trip p95 for Vite prod was 0.3 ms vs 0.2 ms elsewhere (one quantisation step). Raw per-load JSON is in `spikes/205-site-model-wasm/results/`.

Throughput is linear in size: 1,000 assets cost about 10x the 100-asset time (1.13 vs 0.115 ms).

### Config that was needed

- **Next.js: none.** `frontend/next.config.mjs` unchanged. The `.wasm` and the `--target web` glue were copied into `frontend/lib/spike-wasm/` (glue imported by the page) and `frontend/public/spike-wasm/` (for the explicit-path mode). With `init()`, Turbopack emitted the file as `/_next/static/media/ezc_site_rules_bg.<hash>.wasm` with `content-type: application/wasm`. The page is a client component (`'use client'`) calling `init()` inside `useEffect`.
- **Vite: none.** `vite.config.js` has only `@vitejs/plugin-react` and `server.fs.allow: ['..']` so the dev server may serve `../pkg` outside the app root; that is needed because the spike imports the build output from the parent directory instead of an installed package. Vite emitted `assets/ezc_site_rules_bg-<hash>.wasm`.
- `pnpm install` for the frontend was run with `--frozen-lockfile --ignore-scripts` (skips lifecycle scripts such as husky `prepare`); nothing in the spike needed them.

### Failure messages (verbatim)

1. First optimised build used `wasm-opt -Os --all-features` (binaryen 132). The browser rejected the result, under Next dev (not a bundler problem):

   ```
   CompileError: WebAssembly.instantiateStreaming(): Invalid import kind 127, enable with --wasm-compact-imports @+178
   ```

   Fix: pass only the features rustc 1.99 uses: `--enable-bulk-memory --enable-sign-ext --enable-nontrapping-float-to-int --enable-mutable-globals --enable-multivalue --enable-reference-types`. After that, all setups worked. This is in `build.sh`.
2. `wasm-opt` without feature flags failed on the wasm-bindgen output: `Fatal: error validating input`.
3. `wasm-bindgen` printed: `warning: the target_features custom section is missing, likely due to strip = true, so wasm-bindgen cannot detect which Wasm features are enabled. Avoid strip = true and run wasm-opt on the wasm-bindgen output instead.` The output still worked; `strip = true` was kept.
4. `next start` printed `⚠ "next start" does not work with "output: standalone" configuration. Use "node .next/standalone/server.js" instead.` It served the page and wasm correctly anyway; the standalone server was also tested.

## How to reproduce

From the repo root of the worktree (Node 24 first on PATH).

```bash
export PATH=$HOME/.nvm/versions/node/v24.22.2/bin:$PATH

# 0. one-time tools
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.130 --root /tmp/wbg     # then PATH=/tmp/wbg/bin:$PATH
npm i binaryen --prefix /tmp/binaryen                                # wasm-opt 132

# 1. rules + tests
cd spikes/205-site-model-wasm/rules && cargo test
cd .. && PATH=/tmp/wbg/bin:$PATH WASM_OPT=/tmp/binaryen/node_modules/binaryen/bin/wasm-opt ./build.sh
gzip -9 -c pkg/ezc_site_rules_bg.wasm | wc -c

# 2. Next.js (copy the package into the app, throwaway)
cp pkg/ezc_site_rules.js pkg/ezc_site_rules.d.ts pkg/ezc_site_rules_bg.wasm shared/bench.ts ../../frontend/lib/spike-wasm/
cp pkg/ezc_site_rules_bg.wasm ../../frontend/public/spike-wasm/
cd ../../frontend && pnpm install --frozen-lockfile --ignore-scripts
pnpm exec next dev -p 3105 &                                         # dev
NODE_ENV=production pnpm exec next build && pnpm exec next start -p 3106 &   # prod
node ../spikes/205-site-model-wasm/measure/measure.mjs "http://localhost:3106/spike-wasm?mode=url" 10
node ../spikes/205-site-model-wasm/measure/measure.mjs "http://localhost:3106/spike-wasm?mode=public" 10
# standalone: cp -R .next/static .next/standalone/.next/static; cp -R public .next/standalone/public;
#             (cd .next/standalone && PORT=3107 HOSTNAME=127.0.0.1 node server.js)

# 3. Vite
cd ../spikes/205-site-model-wasm/vite-app && pnpm install --ignore-scripts
cp ../pkg/ezc_site_rules_bg.wasm public/
pnpm exec vite --port 3205 &                                         # dev
pnpm exec vite build && pnpm exec vite preview --port 3206 &          # prod
node ../measure/measure.mjs "http://localhost:3206/?mode=url" 10
node ../measure/measure.mjs "http://localhost:3206/?mode=public" 10
```

`measure.mjs` uses the frontend's Playwright 1.65.0 and the headless Chromium in `~/Library/Caches/ms-playwright`.

## What was not tested

- Firefox and Safari/WebKit. Only headless Chromium 158 was used. A Tauri 2 webview was not tested.
- A realistic crate. This one has 3 rules and a flat `Vec` model; a crate with about 50 rules, `schemars`, `ts-rs` and migrations will be larger and slower. No size or latency was extrapolated.
- Validation inside a Web Worker. All calls ran on the main thread.
- Enforced CSP. `frontend/next.config.mjs` sets a report-only CSP whose `script-src` already contains `'unsafe-eval'`, so wasm compile was allowed; with an enforced CSP that drops `'unsafe-eval'`, `'wasm-unsafe-eval'` would be needed [INFERENCE, not run]. No CSP report was collected.
- The Next.js webpack path (`next build --webpack`); only Turbopack, the repo's default, was used.
- Importing the package as an installed workspace dependency or from outside `frontend/`. For Next the files were copied into `frontend/lib/`; for Vite they were imported by relative path from `../pkg`.
- HMR/rebuild time after editing Rust, and the cause of the ~430 ms init under `next dev` (the explicit `public/` mode was equally slow, so it is not the bundler's wasm handling; unexplained).
- Network transfer on a real connection; fetch times were from localhost.
- Cross-origin isolation (would give 5 µs timer resolution). Per-call p95 for the 100-asset model is therefore quantised.
- Memory use, repeated instantiation, and a debug build.
- The Python/PyO3 fallback. The brief asked for it only if the browser path failed in either bundler; it did not, so it was not built.
- Generating types (`ts-rs`) or JSON Schema (`schemars`), and a shared fixture corpus run from `vitest`/`pytest`; only `cargo test` runs the five fixtures. The in-browser runs were not checked against the `*.issues.json` expectations; the browser only ran generated models and reported issue counts (59 and 588 in the first load of each run).

## Effect on the architecture

Supports the row "Site model: one Rust library, also built for the browser and for Python" in `docs/architecture/system-architecture.md` §5.3. That row is marked "Unproven: needs the half-day browser test; fallback is validation inside the services". For the browser half this spike removes the main doubt (Next 16.4.6 with Turbopack and Vite 8 both load the `--target web` output with no config) and gives a size baseline (105 kB raw / 47 kB gzip for a 3-rule crate) and a speed baseline (about 1.1 ms per 1,000-asset validation). The shared-site-model-ownership research (§1, §7, gap 2) listed Turbopack as untested; it is now tested for this build. It does not prove the Python side (PyO3 wheel) or a production-size rule set, so those parts of the proposal stay open. The `ports` + `carrier` fields the rules need do not exist in `grid_canvas_state` v3 today, so the migration to the canonical model (planning-canvas §4.2) is a prerequisite for real rules, not something this spike shows.
