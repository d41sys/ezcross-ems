# B3 — Who owns the shared `SiteModel` + `validate()`?

Research date: 2026-11-12. Read-only. Version/download numbers come from the crates.io / PyPI / npm APIs queried this session. Tags: `[vendor]` = self-claim by the project, `[INFERENCE]` = my reasoning, "insufficient data" = looked, found nothing usable.

---

## 1. Answer first

**Rust owns the model and every rule. TypeScript and Python get generated types plus a thin binding to the same compiled `validate()`. No rule is ever written twice.**

Do this:

1. One pure crate `ezc-site` (serde types, `validate()`, `can_connect()`, `migrate()`). No I/O, no tokio, no regex, no chrono.
2. Browser: the same crate compiled to WASM (`wasm-bindgen`), JSON string in / JSON string out.
3. Python (FastAPI + workers, 6–12 months): the same crate as one `abi3` wheel (`PyO3` + `maturin`). Fallback: Python calls `emsd` over HTTP or a `ezc-site` CLI over stdin.
4. Types: `ts-rs` → `.ts` files; `schemars` → JSON Schema → `datamodel-code-generator` → Pydantic v2 models (**types only, no rules**). The same JSON Schema feeds the schema-driven asset forms (capability 2).
5. One shared fixture corpus (`*.site.json` + `*.issues.json`) run by `cargo test`, `vitest`, and `pytest`. This is the conformance guard, not a second implementation.

Concrete list (versions as of 2026-11-12, crates.io API):

| Role | Tool | Version / date | Why this one |
|---|---|---|---|
| Model + serde | `serde`, `serde_json`, `thiserror` | — | boring, already in `desktop/` workspace deps |
| JSON Schema | `schemars` | 1.2.3 (2026-10-12) | 642M downloads; drives forms, Pydantic, OpenAPI |
| TS types | `ts-rs` | 12.0.1 (2026-01-31) | serde-compatible; used at 233-file scale by KittyCAD |
| WASM glue | `wasm-bindgen` | 0.2.130 (2026-10-30) | 653M downloads; new maintainer org since 2025 |
| WASM build | `wasm-pack` | 0.15.1 (2026-10-30) | still used by Ruff playground + KittyCAD |
| Python glue | `pyo3` + `maturin` | 0.30.1 / 1.16.0 (2026-10) | same stack as pydantic-core, Polars, KittyCAD |
| Py types | `datamodel-code-generator` | JSON Schema → Pydantic v2 | README-confirmed |
| Py stubs (optional) | `pyo3-stub-gen` | — | KittyCAD uses it |
| Partner IoE client (capability 6, not model) | `progenitor` 0.16.0 / `typify` 0.8.0 | 2026-11 / 2026-10 | OpenAPI → Rust client |

Avoid: `typeshare` (Python output is "experimental", limitations in issue #217), `uniffi` (no first-party TS), `serde-wasm-bindgen` as the default (last release 2024-02-27; OpenUI measured it 30% slower than a JSON string), CEL as the main rule language (graph rules).

Why not the other owners: see §3. Short version: TypeScript-owns is what tldraw, Excalidraw, and Prisma (after leaving Rust) do, and it works when the *engine* is also TypeScript. Your engine is Rust (`emsd`, `ezc-agent`) and Python (workers), so a TS owner means a second implementation on the server.

**Fallback if WASM tooling blocks you** (Next 16/Turbopack, Tauri CSP, size): see §7. In one line: keep the crate as the only rule owner, call it through `emsd` / Tauri IPC / HTTP on commit, and ship only a generated *data table* to TS for hover feedback while dragging.

---

## 2. What is in your repo today (read-only look)

- `desktop/Cargo.toml`: workspace `members = ["appauth","proto","emsd","emswin"]`, edition 2024, resolver 3, with `serde 1.0.229` / `serde_json 1.0.154`. `rustc 1.99.1` is installed.
- No `wasm32-unknown-unknown` target installed (`rustup target list --installed` → only `aarch64-apple-darwin`). `wasm-bindgen`, `wasm-pack`, `maturin` are not on PATH; `uv` is.
- `frontend/`: Next.js 16.4.3 (`output: 'standalone'`), `@xyflow/react ^12.12`, `zod ^4.6.7`, `three`, `echarts`, Vite 8 + Vitest 5 (Storybook/tests).
- `backend/`: Python `>=3.12,<3.14`, `pydantic>=2.14.1`, FastAPI, SQLAlchemy. `packages/ezcross-engine` requires Python `>=3.11`.
- `grep` for `SiteModel|site_model` in your own source: no hits (only third-party `.venv` files). So no existing model to migrate.

Consequences: (a) `abi3-py312` covers backend (3.12–3.13); `ezcross-engine` at 3.11 would need `abi3-py311` or its own install. (b) The frontend is Next, not a plain Vite SPA, so WASM loading must be tested under Turbopack (see gap list).

---

## 3. Options compared

| # | Option | Real apps doing it | Verdict for you |
|---|---|---|---|
| A | **Rust core → WASM (browser) + native (server) + PyO3 (Python)** | KittyCAD modeling-app (all three targets), Graphite, Loro, Automerge, Ruff/ty playground, Penpot renderer | **Recommended** |
| B | Rust core native only; browser asks the server (HTTP/IPC) | Modelica/OMEdit (GUI asks OMC), Figma server (Rust multiplayer) | Fallback / phase-0 |
| C | Schema-first (JSON Schema / OpenAPI / Protobuf / TypeSpec) + declarative rules (CEL) | Kubernetes CRDs, Buf protovalidate | Use for *shape*, not for the 50 rules |
| D | TypeScript owns (Zod/valibot), others get JSON Schema | tldraw, Excalidraw, Prisma (after Rust removal) | Wrong fit: server and workers are not TS |
| E | Python (Pydantic) owns | pydantic-core is Rust inside | Non-starter: backend is leaving Python |
| F | Hand-port rules in 2–3 languages + golden fixtures | CGMES/EQ-style exchange between tools | Last-resort fallback only |

### Option A — Rust core, WASM + native + PyO3

**Real apps (repos opened):**

- **KittyCAD/modeling-app (Zoo)** is nearly your exact shape. `rust/kcl-wasm-lib` builds with `wasm-pack build --release --target=web` and copies the `.wasm` into `public/` ([build-wasm.sh](https://raw.githubusercontent.com/KittyCAD/modeling-app/main/scripts/build-wasm.sh)). `rust/kcl-python-bindings` is a `maturin` project (`pyo3` + `pyo3-stub-gen`, [pyproject](https://raw.githubusercontent.com/KittyCAD/modeling-app/main/rust/kcl-python-bindings/pyproject.toml)). `kcl-lib` uses `ts-rs` (233 files in `kcl-lib/expected-bindings/ts-rs`) and `schemars`. GitHub language bytes: TypeScript 14.3 MB, Rust 7.3 MB.
- **Graphite**: `frontend/wrapper` is a `cdylib` with `wasm-bindgen`, `serde-wasm-bindgen`, `tsify` ([Cargo.toml](https://raw.githubusercontent.com/GraphiteEditor/Graphite/master/frontend/wrapper/Cargo.toml)). 11.6 MB of Rust in the repo; Svelte + Vite front end.
- **Loro**: Rust core with JS (WASM), Swift, and Python bindings ([README](https://raw.githubusercontent.com/loro-dev/loro/main/README.md); PyPI `loro` 1.17.1 has 98 wheels). **Automerge**: Rust core exposed via WASM and C ([README](https://raw.githubusercontent.com/automerge/automerge/main/README.md)).
- **Ruff / ty playgrounds**: `ruff_wasm` and `ty_wasm` crates, `wasm-pack ^0.15.0` as devDependency, Vite 8 ([playground/package.json](https://raw.githubusercontent.com/astral-sh/ruff/main/playground/package.json)).
- **Penpot**: Rust renderer only, targeting `wasm32-unknown-emscripten` with Skia ([render-wasm README](https://raw.githubusercontent.com/penpot/penpot/develop/render-wasm/README.md)). The document model stays in Clojure (19.7 MB Clojure, `common/` + `backend/` + `frontend/` dirs) — `[INFERENCE]` that `common/` is the shared model.

**WASM size and startup (published or measured by me):**

| Artifact | Size | Source |
|---|---|---|
| Ruff playground `.wasm` | 10.1 MB raw, 3.6 MB gzip -9 | measured by me 2026-11-12 from play.ruff.rs |
| ty playground `.wasm` | 20.6 MB raw, 8.2 MB gzip -9 | measured by me from play.ty.dev |
| Ywasm bundle | 349 kB gz (1.03 MB raw) | [CRDT benchmarks](https://kizakicorp.github.io/crdt-benchmarks) |
| Loro bundle | 1.08 MB gz (3.32 MB raw) | same |
| Automerge bundle | 1.14 MB gz (3.65 MB raw) | same |
| Yjs (pure JS, comparison) | 23.7 kB gz | same |
| Discourse HTTP client in Rust/WASM | 546 kB `.wasm`, 742 kB bundle | [Goldsborough](https://jakegoldsborough.com/blog/2026/rewriting-discourse-comments-in-typescript) |
| Prisma query compiler client bundle | ~1.6 MB (600 kB gz) incl. WASM | [Prisma blog](https://www.prisma.io/blog/from-rust-to-typescript-a-new-chapter-for-prisma-orm) `[vendor]` |
| Figma load time after asm.js → WASM | "more than 3x" faster | [Figma 2017](https://madebyevan.com/figma/webassembly-cut-figmas-load-time-by-3x) `[vendor]`, download size "didn't shrink by much" |

No published startup (instantiate) times for a small validator. "insufficient data". Anchors: heavy apps are MBs; a serde-only validator crate should be far smaller `[INFERENCE]` — but I did not build one, so the week-1 spike must produce the number.

**Tooling maturity 2025–2026:**

- Rust & WebAssembly working group archived 2024; `rustwasm` GitHub org archived Sept 2025; `wasm-bindgen` moved to `github.com/wasm-bindgen` with new maintainers; other repos (including `wasm-pack`, `gloo`, `walrus`) "archived or transferred" ([Inside Rust, 2025-07-21](https://blog.rust-lang.org/inside-rust/2025/07/21/sunsetting-the-rustwasm-github-org/)).
- Result as of today: `wasm-pack` lives at `wasm-bindgen/wasm-pack` (7,306 stars; "maintained by drager" in README), crate 0.15.1 released 2026-10-30; `wasm-bindgen` 0.2.130 released 2026-10-30, CHANGELOG "Unreleased" is active (e.g. `SafeInteger<u64>` crossing as JS `number`, `aarch64-pc-windows-msvc` artifacts) ([CHANGELOG](https://raw.githubusercontent.com/wasm-bindgen/wasm-bindgen/main/CHANGELOG.md)).
- `serde-wasm-bindgen` 0.6.5 last published 2024-02-27 yet 19M downloads in the last 90 days (crates.io). Ruff and Graphite both use it.
- `tsify` 0.5.8 (2026-08-23); fork `tsify-next` 0.5.6 (2025-04-20) — use `tsify`.
- `uniffi` 0.32.2: Kotlin/Swift/Python/Ruby first-party; JS/WASM only via third-party `uniffi-bindgen-react-native` ([README](https://raw.githubusercontent.com/mozilla/uniffi-rs/main/README.md)). Not a fit for a browser target.
- Gotcha: `u64/i64` cross the wasm-bindgen boundary as `BigInt`, and `ts-rs` defaults `TS_RS_LARGE_INT = bigint` ([ts-rs README](https://github.com/Aleph-Alpha/ts-rs)). Use string ids (ULID/UUID) and `f64`/`u32` numbers in `SiteModel`.
- `getrandom` needs the `wasm_js` feature on wasm32 (KittyCAD's `kcl-wasm-lib/Cargo.toml`). Keep `rand`/`uuid` out of the core crate; generate ids in the caller.

**Developer loop (Vite/Next):**

- Vite 8 imports `.wasm` natively (ESM integration, or `?init`); files below `assetsInlineLimit` are inlined as base64 ([Vite docs](https://vite.dev/guide/features.html#webassembly)).
- Graphite ships a custom Vite plugin `wasmEditorReload`: when the wasm-bindgen glue file changes it sends a **full page reload** and suppresses HMR for the package ([vite.config.ts](https://raw.githubusercontent.com/GraphiteEditor/Graphite/master/frontend/vite.config.ts)). So expect: Rust edit → rebuild → full reload, not state-preserving HMR.
- KittyCAD has separate scripts: `build-wasm-dev.sh` (`--dev`, no wasm-opt) vs `build-wasm.sh` (`--release`, `SKIP_WASM_OPT=1` on preview deploys). I.e. wasm-opt is slow enough that they skip it in previews.
- Next 16 uses Turbopack by default; a third-party tutorial says WASM support "remains limited", but its failure mode is Emscripten-style `new URL("x.wasm", import.meta.url)` ([Riku Block](https://rikublock.dev/docs/tutorials/nextjs-turbo-wasm)). `wasm-bindgen --target web` + copy `.wasm` to `public/` + `init('/x_bg.wasm')` is the KittyCAD pattern and avoids bundler resolution `[INFERENCE]` — untested under your Next 16.4.3.
- No published rebuild-time numbers found. "insufficient data".

**Debugging:** wasm panics need `console_error_panic_hook` (default feature in `ruff_wasm`). Native debugging of the same crate with `cargo test` is the main advantage: the rules run natively in tests, so you rarely debug in the browser `[INFERENCE]`. DWARF-in-browser debugging: not researched.

**Python side (PyO3 + maturin) — packaging cost:**

| Package (latest on PyPI today) | Wheels | Size range | Note |
|---|---|---|---|
| pydantic-core 2.50.4 | 139 | 1.5–2.5 MB | per-CPython-version wheels (not abi3) |
| ruff 0.17.4 | 17 | 9.4–11.4 MB | `maturin` `bindings = "bin"` (binary, no ABI issue) |
| orjson 3.13.0 | 58 | 0.1–0.2 MB | |
| tokenizers 0.23.3 | 23 | 2.6–10.3 MB | |
| cryptography 50.0.2 | 58 | 3.8–5.5 MB | `cp311-abi3` wheels for macOS arm64, Linux x86_64/aarch64, Windows amd64 |
| kcl-lib 0.13.2 (KittyCAD) | 29 | 8–16 MB | cp310–cp315 + pp311 (not abi3) |
| loro 1.17.1 | 98 | — | |
| polars runtime | `pyo3` with `abi3-py311` | — | [Cargo.toml](https://raw.githubusercontent.com/pola-rs/polars/main/py-polars/runtime/polars-runtime-32/Cargo.toml) |

- `abi3` reduces wheels to one per OS/arch ([PyO3 guide](https://raw.githubusercontent.com/PyO3/pyo3/main/guide/src/building-and-distribution.md)); cryptography and Polars use it, pydantic-core and KittyCAD do not. Your Python is pinned `>=3.12,<3.14`, so `abi3-py312` → about 4 wheels (macOS arm64, Linux x86_64, Linux aarch64 for Docker on Apple Silicon, Windows x64) `[INFERENCE]`.
- Linux wheels must be built in a manylinux container or with zig ([maturin README](https://raw.githubusercontent.com/PyO3/maturin/main/README.md)).
- `pydantic-core` repo is archived (2026-01-07) and its code now lives in the `pydantic/pydantic` monorepo (`pydantic-core/` dir).
- Local dev with Python is `maturin develop` / `uv`; CI minutes for 3 OSes unmeasured. "insufficient data".
- Cost story (2021): after `cryptography` 3.4 added a Rust dependency, Gentoo reported that packaging became impossible on architectures Rust does not support (alpha, hppa, ia64, m68k, s390) ([pyca/cryptography#5771](https://github.com/pyca/cryptography/issues/5771)). Irrelevant to macOS/Windows/Linux x86_64/arm64 today, but it is the canonical "Rust in a Python wheel" complaint.

**Failure stories:** see §4.

### Option B — Rust native only, browser asks the server

- **OpenModelica OMEdit** is a C++/Qt GUI whose preferences speak of the "OMC API for graphical annotations": the GUI asks the compiler process for model facts rather than re-implementing them ([OMEdit docs](https://openmodelica.org/doc/OpenModelicaUsersGuide/v1.26.3/omedit.html)).
- **Figma** rewrote its *multiplayer server* from TypeScript to Rust ([Figma blog](https://www.figma.com/blog/rust-in-production-at-figma/); the text I read says the TS server was "launched two years ago", post date not shown, so ~2018 is `[INFERENCE]`); the client was C++→WASM. Whether server and client share a crate is not stated.
- xyflow gives you a synchronous `isValidConnection` callback on `<ReactFlow>`; the docs say to prefer it over the per-handle prop for performance ([reactflow.dev](https://reactflow.dev/api-reference/react-flow)). Async server round-trips cannot answer it; only local code can. This is why B alone fails "instant validation while dragging".
- Fit: fine for validate-on-commit, plus a local data table for hover. Good fallback; weaker primary.

### Option C — Schema-first (JSON Schema / OpenAPI / Protobuf / TypeSpec) + declarative rules

- **Kubernetes CRDs**: OpenAPI v3 structural schema plus CEL rules in `x-kubernetes-validations`; rules are "scoped to the current object: no cross-object or stateful validation", have a cost budget, and "transition rules" use `oldSelf` ([K8s docs](https://kubernetes.io/docs/tasks/extend-kubernetes/custom-resources/custom-resource-definitions/#validation-rules)).
- **Buf protovalidate**: standard annotations + CEL; implementations in Go, Java, Python, C++, and JS/TS (`protovalidate-es`) — Rust is not in that README list ([README](https://github.com/bufbuild/protovalidate)).
- CEL runtimes for your three languages exist: Rust `cel` 0.15.0 (2026-10-06, `cel-rust`, with bounded evaluation/interrupt), Python `common-expression-language` (wraps the Rust `cel` crate per its README) and `cel-python`/`cel-expr-python`, JS `@bufbuild/cel` 0.6.2 (0.9 MB unpacked on npm).
- **TypeSpec** has standard emitters for OpenAPI 3 and JSON Schema ([emitters docs](https://typespec.io/docs/extending-typespec/emitters-basics)). Python/Rust emitters: not checked. "insufficient data".
- JSON Schema validators: Rust `jsonschema` 0.61.2 has Python and Ruby bindings and a WASM playground ([README](https://raw.githubusercontent.com/Stranger6667/jsonschema/master/README.md)).
- Fit: good for *shape* (required fields, enums, ranges) — you get that for free from `schemars`. Poor for graph rules (every terminal connected once, carrier match, cycles, transformer capacity ≥ sum of loads): K8s explicitly restricts rules to one object and caps cost; CEL has no graph traversal `[INFERENCE]`. 50 rules in CEL strings also lose Rust types and `cargo test` ergonomics `[INFERENCE]`.

### Option D — TypeScript owns

- **tldraw** ships `@tldraw/validate`, `tlschema`, `store`, `sync-core` as TypeScript packages; repo has no Rust bytes (GitHub languages API: TypeScript 16.9 MB, no `Rust` key). **Excalidraw**: TypeScript 8.6 MB, no `Rust` key. Both keep model + validation in TS because their servers are also TS (tldraw's `validate` is used for API requests too, per its README).
- **Prisma** is the best published TS-owns story (see §4): Rust engine → TS + a Rust-built WASM compiler.
- Fit: you would need the same rules again in Rust (`emsd`, agent approvals) and Python (workers). That is the exact double-write you want to avoid.

### Option E — Python owns

- Pydantic's own core is Rust (`pydantic-core`, PyO3). Owning the model in Pydantic means the Rust backend must re-implement or call Python. Contradicts the migration direction. No further research.

### Option F — hand-ported rules + golden fixtures

- The grid-data world does this by exchange format, not shared code: CGMES defines profiles (EQ, TP, SSH, SV, SC, DY, DL, GL) and every tool re-implements import/validate ([PowerFactory CIM paper](https://www.digsilent.de/en/paper-reader-pf-en/cim-and-cgmes-capabilities-of-powerfactory-to-support-the-cim-standard.html)). Works because the model changes rarely and vendors are separate organisations. Your team is 1–3 people and the model will churn.

---

## 4. Failure stories (teams that removed or avoided WASM / Rust cores)

| Story | What happened | Lesson for you | Source |
|---|---|---|---|
| **Prisma**, 2025 | Moved query execution from a Rust engine to TypeScript; kept a Rust-built **WASM query compiler**. Reasons given: skillset barrier (Rust + TS), per-OS/OpenSSL binaries, incompatibility with edge/serverless; multi-language clients no longer a goal. Claims `[vendor]`: ~14 MB → 1.6 MB (7 MB → 600 kB gz), `findMany` 25k rows 185 → 55 ms because JS↔Rust serialization disappeared. GA in v6.16.0, 2025-09-10. | Their pain was *native binaries + cross-language data volume*, not WASM itself (they still ship WASM). You avoid binaries on the browser side; you take a native-binary-like cost only in the Python wheel (§3A). Large payloads across the boundary are the real risk; a `SiteModel` is KBs, not 25k rows. | [Prisma blog](https://www.prisma.io/blog/from-rust-to-typescript-a-new-chapter-for-prisma-orm), [GA post](https://www.prisma.io/blog/rust-free-prisma-orm-is-ready-for-production) |
| **OpenUI**, 2026-03 | Rust→WASM LLM-UI parser rewritten in TS. Measured: `serde-wasm-bindgen` returning a JS object was 30% *slower* than returning a JSON string; removing the boundary plus an O(N²)→O(N) streaming fix gave 2.2–4.6× faster per call. HN thread argued most of the win was the algorithm. | Per-call parse+return cost, not compute, dominated. Cross the boundary with one JSON string per `validate()`; do not chat across it. | [OpenUI](https://www.openui.com/blog/rust-wasm-parser), [HN distilled](https://hndistilled.com/story/47461094) |
| **Discourse comments**, 2026-02 | Rust/WASM HTTP client rewritten in TS: bundle 742 kB → 18.5 kB; build chain `cargo + wasm-pack + tsc + esbuild` → `tsc + esbuild`; author lists what was lost (compile-time type guarantees, `Result`). | WASM for glue code that `fetch` already does is waste. Your validator is pure logic with typed Issues — the case where Rust guarantees pay. | [Goldsborough](https://jakegoldsborough.com/blog/2026/rewriting-discourse-comments-in-typescript) |
| **Ywasm vs Yjs** | Same algorithm, Rust-WASM vs JS: Ywasm 349 kB gz vs Yjs 23.7 kB gz; per-transaction crossing makes B4 replay 16.9 s vs 2.56 s; inside one transaction Ywasm is 3–4× faster. | Batch work per call. Validate the whole model per frame, not per field edit. | [CRDT benchmarks](https://kizakicorp.github.io/crdt-benchmarks) |
| **Automerge 3** | Slowest in 22/23 rows of that benchmark; cost proportional to document size inside the WASM core per applied change. | Heavy WASM cores can still be slow if the call pattern is wrong; a design problem, not a language problem. | same |
| **cryptography**, 2021 | New Rust dependency broke packaging on architectures Rust doesn't support. | Rust in a Python wheel narrows your platform set; ship prebuilt wheels, not sdists. | [#5771](https://github.com/pyca/cryptography/issues/5771) |
| **rustwasm org**, 2025 | Working group archived 2024; org to be archived Sept 2025; `wasm-bindgen` transferred to a new org with new maintainers; `wasm-pack` and other repos "archived or transferred". Today `wasm-pack` lives under `wasm-bindgen/wasm-pack` with one named maintainer in its README. | Pin `wasm-bindgen` exactly; budget for a tooling swap (`wasm-bindgen-cli` direct). | [Inside Rust](https://blog.rust-lang.org/inside-rust/2025/07/21/sunsetting-the-rustwasm-github-org/), [wasm-pack](https://github.com/wasm-bindgen/wasm-pack) |

Not a failure but relevant: Figma's 2017 WASM move improved load time >3×, yet bundle size "didn't shrink by much" ([Figma](https://madebyevan.com/figma/webassembly-cut-figmas-load-time-by-3x)). The case for WASM is startup/speed on big apps; yours is *single source of rules*.

---

## 5. How power/energy tools keep one model across UI and engine

- **PyPSA**: the model is a Python `Network` over pandas DataFrames; it reads/writes CSV folder, netCDF, HDF5, Excel, and imports from pandapower and PYPOWER ([IO docs](https://docs.pypsa.org/latest/api/networks/io), [v0.25.2 import/export](https://docs.pypsa.org/v0.25.2/import_export.html)). One language owns it; there is no browser editor. Lesson: the cheapest "single model" is a single-language engine; you are not in that world.
- **pandapower**: `pandapower.to_json` saves the whole `pandapowerNet` as JSON; elements whose names start with `_` and standard types are not saved ([docs](https://pandapower.readthedocs.io/en/latest/file_io.html)). JSON is the interchange; Python is the engine and owner. Lesson: a JSON document with a Python owner is common in this field; yours will have a Rust owner.
- **CIM/CGMES + PowerFactory**: CGMES splits equipment (EQ) from topology (TP), steady state (SSH), results (SV), dynamics (DY), **diagram layout (DL)** and geographic location (GL) ([PowerFactory CIM paper](https://www.digsilent.de/en/paper-reader-pf-en/cim-and-cgmes-capabilities-of-powerfactory-to-support-the-cim-standard.html); DL profile = IEC 61970-453 per [ENTSO-E CGMES 2.4.15](https://eepublicdownloads.entsoe.eu/clean-documents/CIM_documents/Grid_Model_CIM/140807_ENTSOE_CGMES_v2.4.15.pdf)). PowerFactory imports in three steps: Import → **Validation** → Conversion. This matches your split: equipment model separate from per-view layout records, validate before use. `pypowsybl` wraps a Java framework for Python via GraalVM native compilation ([README](https://raw.githubusercontent.com/powsybl/pypowsybl/main/README.md)) — another "core in one language, thin Python binding" case.
- **Modelica / OMEdit**: the model is Modelica text; graphics live in the same file as `annotation(...)` (Icon, graphics) and the spec requires tools to preserve unknown vendor annotations ([Modelica spec ch. 18](https://specification.modelica.org/maint/3.6/annotations.html)). OMEdit (C++/Qt) uses the OpenModelica compiler's API for graphical annotations ([OMEdit docs](https://openmodelica.org/doc/OpenModelicaUsersGuide/v1.26.3/omedit.html)). Lesson: UI is a client of the compiler's model API; layout is data attached to, not inside, the semantic model (contrast: Modelica embeds it; CGMES separates it — you chose separate, which CGMES supports).
- **PowerFactory** (proprietary): one internal node-breaker data model; import/export through CGMES; automation via a scripting interface ([same paper](https://www.digsilent.de/en/paper-reader-pf-en/cim-and-cgmes-capabilities-of-powerfactory-to-support-the-cim-standard.html)). No public detail on how its GUI shares validation with the engine. "insufficient data".
- **HOMER**: product pages were not readable (page returned only template CSS). "insufficient data".

---

## 6. Recommendation in detail

### 6.1 Shape

```
desktop/ezc-site/            (new member of the existing desktop/ Cargo workspace)
  src/model.rs               SiteModel, Asset (enum, ~30 kinds), Terminal{carrier,dir}, Connection, ViewLayout{view_id, node_id→Point}
  src/issue.rs               Issue{ code, severity, path (JSON Pointer), message, related[] }
  src/validate.rs            validate(&SiteModel) -> Vec<Issue>; can_connect(a,b) -> Result<(),IssueCode>
  src/spec.rs                asset registry: AssetSpec{ kind, terminals, param ranges } (one table → rules + form schema)
  src/migrate.rs             schema_version N → N+1
ezc-site-wasm/               cdylib: validate(json)->json, can_connect(...), schema_version()
ezc-site-py/                 cdylib via pyo3 abi3-py312: validate(json_str)->str
fixtures/site/*.json         input + expected issues (shared by Rust/TS/Python tests)
```

- **Layout records are not in `SiteModel`.** Separate `ViewLayout` type (per-view, keyed by node id) so layout edits never trigger validation, and so Python workers never see it `[INFERENCE]`; supported by CGMES keeping DL separate.
- **Asset registry as data.** ~30 asset types × (terminals + parameter ranges) lives in one Rust table; both the rules and the JSON-Schema forms derive from it `[INFERENCE]`. That is what keeps 50 rules from becoming 50 hand-written TS/Python checks.
- **Boundary rule.** One JSON string per whole-model `validate()` (OpenUI + Ywasm evidence). Hover during drag uses `can_connect(carrier, dir, carrier, dir)` — a few small values, no JSON — called from xyflow's `isValidConnection`. Whole-model `validate()` runs on rAF/debounce after each commit and on save. `[INFERENCE]` thresholds: if a 200-asset `validate()` is > 4 ms, move it to a Web Worker.
- **Ids:** string ULID/UUID, never `u64` (BigInt gotcha). **No `chrono`/`regex`/`rand`/`uuid` in the core** (size + `getrandom` wasm friction).
- **Python trust boundary:** FastAPI validates once at the edge by calling `ezc_site.validate`; workers receive an already-valid `SiteModel` JSON and do not revalidate. Pydantic models generated from the schema are types only.

### 6.2 What is built in phase 1 (weeks 1–6), in order, nothing written twice

| Week | Build | Exit check |
|---|---|---|
| 1 | `rustup target add wasm32-unknown-unknown`; crate `ezc-site` with 3 asset kinds + `Terminal`/`Carrier`/`Connection`/`Issue` + `validate()` with 5 rules; **WASM spike**: `wasm-bindgen 0.2.130` `--target web`, copy `.wasm` to `frontend/public/`, `init('/…_bg.wasm')`; Vitest in Node loads the same package | measured on this machine: `.wasm` size raw + gzip, round-trip ms for a 200-asset model, loads under `next dev` (Turbopack) and `next build` standalone; `[INFERENCE]` budget: ≤ 500 kB gz, ≤ 4 ms. If it fails → §7 fallback |
| 2 | `ts-rs` export to `frontend/lib/site-model/generated/*.ts` (checked in) + `schemars` → `schemas/site-model.schema.json` (checked in); CI step regenerates and fails on `git diff`; fixtures corpus + `cargo test` runner | a type change in Rust breaks `tsc` without touching TS by hand |
| 3 | xyflow wiring: node/edge ↔ `SiteModel` adapter, `isValidConnection` → `can_connect`; `useSiteIssues()` hook (rAF-throttled `validate`); `ViewLayout` stored separately | dragging a heat-pump terminal onto an electricity terminal is refused with the Rust `Issue.code`, no TS rule code written |
| 4 | Python: `datamodel-code-generator` → `backend/app/schemas/site_generated.py` (Pydantic v2, no rules); `ezc-site-py` abi3-py312 wheel via `maturin`; FastAPI `POST /sites/validate` calls it; `pytest` runs the shared fixtures | same fixture corpus passes in Rust, Vitest, and pytest; wheel installs with `uv` on macOS arm64 + Linux x86_64 |
| 5 | Registry for all ~30 asset kinds (`AssetSpec` table); grow rules to the full ~50 (each = one function + one fixture pair); schema-driven forms read the generated JSON Schema | rule count in code == fixture count; forms render from schema |
| 6 | `emsd` / `ezc-agent` depend on `ezc-site` by path: MCP tool `site.validate` and approval payloads carry `Issue.code`; `migrate()` + `schema_version` in the stored JSONB; CI matrix for wheel (macOS, Windows, Linux) and a wasm size budget | agent and UI report identical issues for the same model |

Not built in phase 1: a TypeScript validator, Pydantic validators with business rules, hand-written TS/Python model types, a CEL rule DSL, a Python rewrite of existing services, a CRDT layer.

### 6.3 When to reverse the decision `[INFERENCE]`

- Spike fails the size/latency budget and a Worker does not fix it → use fallback tier 1 or 2 in §7.
- Wheel CI on Windows costs more than ~1 day to stabilise → drop the wheel; use the CLI/HTTP fallback for Python (it only needs to live 6–12 months).

---

## 7. Fallback ladder if WASM tooling gets in the way

1. **WASM in a Worker, same crate.** If main-thread latency is the issue.
2. **No WASM in the browser, same crate server-side.** Desktop (Tauri 2): `invoke('validate_site')` calls the native crate (IPC). Web: `POST /sites/validate` on `emsd`/FastAPI, debounced ~150 ms and on commit. For instant drag feedback, `build.rs` emits a **data table** (carrier × direction compatibility) as `ts-rs`-typed JSON consumed by `isValidConnection`. The rule stays in Rust; TS holds data, not logic `[INFERENCE]`. Costs: one extra generated artifact; full-model issues arrive after a round trip.
3. **Last resort: TS validator + Rust validator + golden corpus** (Option F / Option D shape). Allowed only with the shared fixture corpus already built in week 2; accepts double maintenance of ~50 rules.

Python fallback (independent): `ezc-site` CLI over stdin, or `emsd` HTTP, instead of a PyO3 wheel.

---

## 8. Gaps (looked and did not resolve)

1. No measured `.wasm` size or latency for *this* crate; wasm32 target is not installed and the brief bans large builds. Week-1 spike must produce them.
2. `wasm-bindgen --target web` under Next 16.4.3 / Turbopack is untested; evidence is a third-party Emscripten-focused tutorial.
3. Tauri 2 / Electron specifics not researched: CSP `wasm-unsafe-eval`, WebView WASM support, Tauri IPC latency. Flagged, unverified.
4. No published rebuild/HMR timings for wasm-pack/wasm-bindgen workflows; only Graphite's full-reload plugin and KittyCAD's dev/release script split.
5. `specta` 1.0.5 (2026-11-05): non-TS exporters labelled "partial" in its README; feature completeness and any 1.0 breaking changes not checked. I recommend `ts-rs` partly for that reason.
6. TypeSpec Python/Rust emitters not checked.
7. HOMER internals: no usable source. PowerFactory GUI↔engine validation sharing: no public detail.
8. Biome, SWC, Typst, Rerun: only npm unpacked sizes seen (SWC wasm-web 18.4 MB, Biome wasm-web 68.8 MB, typst-ts compiler 28.4 MB, Rerun web viewer 72.3 MB, Loro 21.9 MB, Automerge 47.5 MB; these include several build targets, so they are not download sizes). Their architecture and failure stories were not read. For scale: `@bufbuild/cel` 0.9 MB, ajv 1.0 MB, valibot 1.9 MB, zod 6.1 MB unpacked.
9. Prisma: not verified whether the remaining WASM query compiler was later replaced by pure TS.
10. Figma's post-2018 public statements on Rust/WASM: not found.
11. PyO3 0.30 + `abi3-py312` + macOS/Windows/Linux CI minutes: not built, not measured. `ezcross-engine` supports 3.11, which `abi3-py312` excludes.
12. Penpot "model shared via `common/`" is `[INFERENCE]` from the directory layout.
13. CEL's inability to express graph rules is `[INFERENCE]`; I did not test it.
14. DWARF/source-map debugging of Rust in the browser: not researched.

---

## 9. Sources opened this session

**Rust↔WASM / tooling**
- Prisma: https://www.prisma.io/blog/from-rust-to-typescript-a-new-chapter-for-prisma-orm ; https://www.prisma.io/blog/rust-free-prisma-orm-is-ready-for-production
- Sunsetting rustwasm: https://blog.rust-lang.org/inside-rust/2025/07/21/sunsetting-the-rustwasm-github-org/
- wasm-pack repo: https://github.com/wasm-bindgen/wasm-pack ; wasm-bindgen changelog: https://raw.githubusercontent.com/wasm-bindgen/wasm-bindgen/main/CHANGELOG.md
- crates.io API for versions/downloads: wasm-bindgen, wasm-pack, ts-rs, specta, typeshare-cli, tsify, tsify-next, schemars, pyo3, maturin, garde, validator, jsonschema, uniffi, typify, serde-wasm-bindgen, cel, cel-interpreter, utoipa, progenitor (https://crates.io/api/v1/crates/<name>)
- Vite WASM: https://vite.dev/guide/features.html#webassembly
- Next/Turbopack + WASM (third-party): https://rikublock.dev/docs/tutorials/nextjs-turbo-wasm
- xyflow `isValidConnection`: https://reactflow.dev/api-reference/react-flow

**Real apps**
- KittyCAD modeling-app: https://github.com/KittyCAD/modeling-app (`scripts/build-wasm.sh`, `scripts/build-wasm-dev.sh`, `rust/kcl-wasm-lib/Cargo.toml`, `rust/kcl-lib/Cargo.toml`, `rust/kcl-python-bindings/pyproject.toml`)
- Graphite: https://github.com/GraphiteEditor/Graphite (`frontend/wrapper/Cargo.toml`, `frontend/vite.config.ts`)
- Penpot render-wasm: https://raw.githubusercontent.com/penpot/penpot/develop/render-wasm/README.md
- Ruff/ty playground: https://raw.githubusercontent.com/astral-sh/ruff/main/playground/package.json ; https://raw.githubusercontent.com/astral-sh/ruff/main/crates/ruff_wasm/Cargo.toml ; https://play.ruff.rs ; https://play.ty.dev
- Loro: https://raw.githubusercontent.com/loro-dev/loro/main/README.md ; Automerge: https://raw.githubusercontent.com/automerge/automerge/main/README.md
- CRDT benchmarks (bundle sizes, boundary cost): https://kizakicorp.github.io/crdt-benchmarks
- tldraw: https://github.com/tldraw/tldraw (`packages/validate/README.md`); Excalidraw: https://github.com/excalidraw/excalidraw; GitHub languages API for both
- Figma: https://madebyevan.com/figma/webassembly-cut-figmas-load-time-by-3x ; https://www.figma.com/blog/rust-in-production-at-figma/

**Failure stories**
- OpenUI: https://www.openui.com/blog/rust-wasm-parser ; https://hndistilled.com/story/47461094
- Discourse comments: https://jakegoldsborough.com/blog/2026/rewriting-discourse-comments-in-typescript
- cryptography: https://github.com/pyca/cryptography/issues/5771

**Python packaging**
- PyPI JSON API: pydantic-core, ruff, polars, orjson, tokenizers, cryptography, maturin, kcl-lib, loro (https://pypi.org/pypi/<name>/json)
- PyO3 build guide: https://raw.githubusercontent.com/PyO3/pyo3/main/guide/src/building-and-distribution.md ; maturin: https://raw.githubusercontent.com/PyO3/maturin/main/README.md
- pydantic-core manifest: https://raw.githubusercontent.com/pydantic/pydantic-core/main/Cargo.toml (repo archived 2026-01-07)
- Polars PyO3: https://raw.githubusercontent.com/pola-rs/polars/main/py-polars/runtime/polars-runtime-32/Cargo.toml
- pyo3-stub-gen: https://raw.githubusercontent.com/Jij-Inc/pyo3-stub-gen/main/README.md
- datamodel-code-generator: https://raw.githubusercontent.com/koxudaxi/datamodel-code-generator/main/README.md

**Type generation / schema-first**
- ts-rs: https://github.com/Aleph-Alpha/ts-rs ; typeshare: https://github.com/1Password/typeshare ; tsify: https://raw.githubusercontent.com/madonoharu/tsify/main/README.md ; schemars: https://raw.githubusercontent.com/GREsau/schemars/master/README.md ; specta: https://specta.dev/docs/specta ; uniffi: https://raw.githubusercontent.com/mozilla/uniffi-rs/main/README.md
- Kubernetes CRD validation rules: https://kubernetes.io/docs/tasks/extend-kubernetes/custom-resources/custom-resource-definitions/#validation-rules
- Buf protovalidate: https://github.com/bufbuild/protovalidate ; cel-rust: https://github.com/cel-rust/cel-rust ; python CEL: https://raw.githubusercontent.com/hardbyte/python-common-expression-language/main/README.md
- Rust jsonschema: https://raw.githubusercontent.com/Stranger6667/jsonschema/master/README.md
- TypeSpec emitters: https://typespec.io/docs/extending-typespec/emitters-basics

**Energy tools**
- PyPSA: https://docs.pypsa.org/latest/api/networks/io ; https://docs.pypsa.org/v0.25.2/import_export.html
- pandapower: https://pandapower.readthedocs.io/en/latest/file_io.html
- CGMES: https://eepublicdownloads.entsoe.eu/clean-documents/CIM_documents/Grid_Model_CIM/140807_ENTSOE_CGMES_v2.4.15.pdf ; PowerFactory: https://www.digsilent.de/en/paper-reader-pf-en/cim-and-cgmes-capabilities-of-powerfactory-to-support-the-cim-standard.html ; pypowsybl: https://raw.githubusercontent.com/powsybl/pypowsybl/main/README.md
- Modelica spec ch. 18: https://specification.modelica.org/maint/3.6/annotations.html ; OMEdit: https://openmodelica.org/doc/OpenModelicaUsersGuide/v1.26.3/omedit.html

**Local repo (read only):** `desktop/Cargo.toml`, `desktop/emsd/Cargo.toml`, `desktop/proto/Cargo.toml`, `frontend/package.json`, `frontend/next.config.mjs`, `backend/pyproject.toml`, `packages/ezcross-engine/pyproject.toml`.
