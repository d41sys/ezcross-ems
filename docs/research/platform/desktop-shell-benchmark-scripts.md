# D4 benchmark scripts (verbatim copies of /tmp/shell-bench sources, deleted after the run)

## page/package.json
```
{
  "name": "shell-bench-page",
  "private": true,
  "type": "module",
  "scripts": { "build": "vite build" },
  "dependencies": {
    "@xyflow/react": "12.12.1",
    "echarts": "6.1.0",
    "framer-motion": "14.12.0",
    "react": "19.3.1",
    "react-dom": "19.3.1"
  },
  "devDependencies": {
    "@vitejs/plugin-react": "6.3.0",
    "vite": "8.3.8"
  }
}

```

## page/vite.config.js
```
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({ base: './', plugins: [react()], build: { outDir: 'dist', chunkSizeWarningLimit: 5000, modulePreload: false } });

```

## page/index.html
```
<!doctype html>
<html><head><meta charset="utf-8"><title>shell-bench</title>
<style>html,body,#root{margin:0;height:100%;overflow:hidden;background:#fff;font-family:system-ui,sans-serif}</style>
</head><body><div id="root"></div><script type="module" src="./src/main.jsx"></script></body></html>

```

## page/src/bridge.js
```
// Unified result/IPC bridge across shells. Page code is identical in every shell.
export const shellKind = () => (window.__TAURI__ ? 'tauri' : window.benchElectron ? 'electron' : 'browser');
export const params = () => new URLSearchParams(location.search);
export function collectorBase() {
  const p = params().get('collector');
  return p || (location.protocol.startsWith('http') ? location.origin : null);
}
export async function post(kind, obj) {
  const json = JSON.stringify(obj);
  if (kind === 'tauri') return window.__TAURI__.core.invoke('report', { json });
  if (kind === 'electron') return window.benchElectron.report(json);
  await fetch(collectorBase() + '/result', { method: 'POST', body: json });
}

export const runId = () => window.__BENCH_RUN || params().get('run') || '0';
export const sceneName = () => window.__BENCH_SCENE || (location.hash || '#idle').slice(1);

```

## page/src/stats.js
```
const pct = (a, p) => a[Math.min(a.length - 1, Math.floor((p / 100) * a.length))];
export function summarize(deltas, longtasks, durationMs) {
  const s = [...deltas].sort((a, b) => a - b);
  const r = (x) => Math.round(x * 100) / 100;
  return {
    frames: deltas.length,
    fps_avg: r((deltas.length / durationMs) * 1000),
    p50_ms: r(pct(s, 50)), p95_ms: r(pct(s, 95)), p99_ms: r(pct(s, 99)), max_ms: r(s[s.length - 1]),
    frames_gt_50ms: s.filter((d) => d > 50).length,
    frames_gt_33ms: s.filter((d) => d > 33.4).length,
    longtasks: longtasks === null ? null : longtasks.count,
    longtask_total_ms: longtasks === null ? null : r(longtasks.total),
  };
}
// Runs a rAF loop for durationMs, calling step(elapsedMs) inside each frame.
export function runLoop(step, durationMs) {
  return new Promise((resolve) => {
    const deltas = [];
    let lt = null, obs = null;
    if (window.PerformanceObserver && (PerformanceObserver.supportedEntryTypes || []).includes('longtask')) {
      lt = { count: 0, total: 0 };
      obs = new PerformanceObserver((l) => { for (const e of l.getEntries()) { lt.count++; lt.total += e.duration; } });
      obs.observe({ entryTypes: ['longtask'] });
    }
    let prev = null, t0 = null;
    const tick = (ts) => {
      if (t0 === null) t0 = ts;
      if (prev !== null) deltas.push(ts - prev);
      prev = ts; window.__nf = deltas.length; window.__last = deltas[deltas.length-1];
      const el = ts - t0;
      if (el >= durationMs) { if (obs) obs.disconnect(); resolve(summarize(deltas, lt, el)); return; }
      step(el);
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

```

## page/src/charts.jsx
```
import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import { runLoop, sleep } from './stats.js';

let seed = 12345;
const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
function series(n, name, hours) {
  const d = new Array(n);
  const ph = rnd() * 6.28, amp = 20 + rnd() * 80, base = 100 + rnd() * 200;
  let walk = 0;
  for (let i = 0; i < n; i++) {
    walk += (rnd() - 0.5) * 2;
    d[i] = [i * 3600e3 + 1.7e12, base + amp * Math.sin((i / 24) * 6.28 + ph) + 0.3 * amp * Math.sin((i / 8760) * 6.28 * (hours / 8760)) + walk * 0.2 + rnd() * 10];
  }
  return { name, type: 'line', showSymbol: false, data: d, animation: false, lineStyle: { width: 1 }, large: false };
}
function option(nSeries, n, title) {
  return {
    animation: false, title: { text: title, textStyle: { fontSize: 12 }, top: 0 },
    grid: { left: 50, right: 20, top: 24, bottom: 24 },
    xAxis: { type: 'time' }, yAxis: { type: 'value', scale: true },
    tooltip: { trigger: 'axis' },
    dataZoom: [{ type: 'inside', filterMode: 'filter', throttle: 0 }],
    series: Array.from({ length: nSeries }, (_, i) => series(n, 's' + i, n)),
  };
}
export default function Charts({ onReady, onDone }) {
  const refs = useRef([]);
  useEffect(() => {
    let dead = false;
    (async () => {
      const tInit = performance.now();
      const firstRender = [];
      const charts = refs.current.map((el, i) => {
        const c = echarts.init(el, null, { renderer: 'canvas' });
        firstRender.push(new Promise((r) => c.on('finished', () => r(performance.now() - tInit))));
        c.setOption(i < 4 ? option(12, 8760, `Chart ${i + 1}: 12 series x 8,760 pts`) : option(1, 87600, 'Chart 5: 10-year hourly, 87,600 pts'));
        return c;
      });
      const fr = await Promise.all(firstRender);
      const init_render_ms = Math.round(Math.max(...fr));
      await sleep(1000);
      onReady();
      const res = await runLoop((el) => {
        const t = el / 1000;
        charts.forEach((c, i) => {
          // zoom width oscillates 8%..45%, pan sweeps across the full range
          const w = 8 + 18 * (1 + Math.sin(t * 1.3 + i));
          const center = 50 + (50 - w / 2) * Math.sin(t * 0.9 + i * 0.7);
          c.dispatchAction({ type: 'dataZoom', start: Math.max(0, center - w / 2), end: Math.min(100, center + w / 2) });
        });
      }, 10000);
      if (!dead) onDone({ ...res, init_render_ms });
    })();
    return () => { dead = true; };
  }, []);
  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
      {[0, 1, 2, 3, 4].map((i) => <div key={i} ref={(e) => (refs.current[i] = e)} style={{ flex: 1, minHeight: 0 }} />)}
    </div>
  );
}

```

## page/src/flow.jsx
```
import React, { useEffect, useMemo, useState } from 'react';
import { ReactFlow, ReactFlowProvider, Handle, Position, useReactFlow } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { runLoop, sleep } from './stats.js';

function Card({ data }) {
  return (
    <div style={{ width: 170, padding: 8, background: '#fff', border: '1px solid #cbd5e1', borderRadius: 8, boxShadow: '0 1px 3px rgba(0,0,0,.15)', fontSize: 11 }}>
      <Handle type="target" position={Position.Left} />
      <div style={{ fontWeight: 600 }}>{data.title}</div>
      <div>P: {data.p} kW</div>
      <div>SoC: {data.soc} %</div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
const nodeTypes = { card: Card };
const COLS = 25, ROWS = 20;
function build() {
  const nodes = [];
  for (let i = 0; i < COLS * ROWS; i++) nodes.push({ id: 'n' + i, type: 'card', position: { x: (i % COLS) * 240, y: Math.floor(i / COLS) * 120 }, data: { title: 'Asset ' + i, p: (i * 7) % 500, soc: (i * 13) % 100 } });
  const edges = [];
  for (let i = 0; i < 600; i++) {
    const s = i % (COLS * ROWS - 1);
    const t = (s + 1 + (i % 5 === 0 ? COLS : 0)) % (COLS * ROWS);
    edges.push({ id: 'e' + i, source: 'n' + s, target: 'n' + t });
  }
  return { nodes, edges };
}
function Inner({ onReady, onDone }) {
  const init = useMemo(build, []);
  const [nodes, setNodes] = useState(init.nodes);
  const rf = useReactFlow();
  useEffect(() => {
    let dead = false;
    (async () => {
      await sleep(1500);
      rf.setViewport({ x: 0, y: 0, zoom: 0.5 });
      await sleep(300);
      onReady();
      const res = await runLoop((el) => {
        const t = el / 1000;
        const zoom = 0.7 + 0.3 * Math.sin(t * 1.1); // 0.4..1.0
        rf.setViewport({ x: -1500 * (1 + Math.sin(t * 0.8)) , y: -700 * (1 + Math.cos(t * 0.6)), zoom });
        const k = 12 * 25 + 12; // node near viewport centre area
        setNodes((ns) => { const c = ns.slice(); const n = c[k]; c[k] = { ...n, position: { x: (k % COLS) * 240 + 60 * Math.cos(t * 4), y: Math.floor(k / COLS) * 120 + 40 * Math.sin(t * 4) } }; return c; });
      }, 10000);
      if (!dead) onDone(res);
    })();
    return () => { dead = true; };
  }, []);
  return <ReactFlow nodes={nodes} edges={init.edges} nodeTypes={nodeTypes} minZoom={0.05} defaultViewport={{ x: 0, y: 0, zoom: 0.5 }} proOptions={{ hideAttribution: true }} />;
}
export default function Flow(p) { return <div style={{ width: '100%', height: '100%' }}><ReactFlowProvider><Inner {...p} /></ReactFlowProvider></div>; }

```

## page/src/ui.jsx
```
import React, { useEffect, useRef } from 'react';
import { motion } from 'framer-motion';
import { runLoop, sleep } from './stats.js';

const items = Array.from({ length: 2000 }, (_, i) => ({ i, title: 'Dispatch event ' + i, body: 'Battery ' + (i % 17) + ' charge schedule; expected saving EUR ' + ((i * 37) % 900) + '. Grid import limited to ' + ((i * 11) % 250) + ' kW.' }));
const hue = (i) => `hsl(${(i * 37) % 360} 70% 55%)`;
export default function UI({ onReady, onDone }) {
  const box = useRef(null);
  useEffect(() => {
    let dead = false;
    (async () => {
      await sleep(1500);
      onReady();
      const el = box.current;
      const res = await runLoop((e) => {
        const max = el.scrollHeight - el.clientHeight;
        const span = 20000; // px per sweep
        const x = ((e / 1000) * 3000) % (2 * span);
        el.scrollTop = Math.min(max, x < span ? x : 2 * span - x);
      }, 10000);
      if (!dead) onDone(res);
    })();
    return () => { dead = true; };
  }, []);
  return (
    <div ref={box} style={{ height: '100%', overflowY: 'auto', background: 'linear-gradient(180deg,#e0f2fe,#fce7f3)', position: 'relative' }}>
      <div style={{ position: 'sticky', top: 0, zIndex: 10, height: 64, padding: '0 24px', display: 'flex', alignItems: 'center', backdropFilter: 'blur(12px)', WebkitBackdropFilter: 'blur(12px)', background: 'rgba(255,255,255,.35)', borderBottom: '1px solid rgba(0,0,0,.08)', fontWeight: 700 }}>EMS Event Log (2,000 cards)</div>
      <div style={{ padding: 24, maxWidth: 900, margin: '0 auto' }}>
        {items.map((it) => (
          <motion.div key={it.i} initial={{ opacity: 0, y: 24, scale: 0.97 }} whileInView={{ opacity: 1, y: 0, scale: 1 }} viewport={{ once: true, root: box }} transition={{ duration: 0.35 }}
            style={{ display: 'flex', gap: 12, marginBottom: 12, padding: 16, background: '#fff', borderRadius: 12, boxShadow: '0 4px 14px rgba(0,0,0,.08)' }}>
            <div style={{ width: 44, height: 44, borderRadius: 22, background: hue(it.i), flex: 'none' }} />
            <div><div style={{ fontWeight: 600 }}>{it.title}</div><div style={{ fontSize: 13, color: '#475569' }}>{it.body}</div></div>
          </motion.div>
        ))}
      </div>
    </div>
  );
}

```

## page/src/ipc.js
```
import { post, shellKind, collectorBase } from './bridge.js';
import { sleep } from './stats.js';
const N = 1250000; // 10 MB of float64
const chk = (f) => f.length === N ? f[0] + f[N >> 1] + f[N - 1] : NaN;
async function timeIt(name, fn, runs = 5) {
  const out = [];
  for (let r = 0; r < runs; r++) {
    const t0 = performance.now();
    const f = await fn();
    const t1 = performance.now();
    out.push({ ms: Math.round((t1 - t0) * 100) / 100, ok: f.length === N, sum: chk(f) });
    await sleep(100);
  }
  return { name, runs: out };
}
export async function runIpc(onDone) {
  const kind = shellKind();
  const tests = [];
  const cb = collectorBase();
  if (cb) tests.push(['http-fetch-localhost', async () => new Float64Array(await (await fetch(cb + '/buf')).arrayBuffer())]);
  if (kind === 'tauri') {
    const { invoke, Channel } = window.__TAURI__.core;
    tests.push(['tauri-invoke-Response(raw bytes)', async () => new Float64Array(await invoke('get_buf'))]);
    tests.push(['tauri-Channel(raw bytes)', () => new Promise((res, rej) => { const ch = new Channel(); ch.onmessage = (m) => res(new Float64Array(m instanceof ArrayBuffer ? m : m.buffer)); invoke('stream_buf', { ch }).catch(rej); })]);
    tests.push(['tauri-invoke-Vec<u8>(JSON array, naive)', async () => { const a = await invoke('get_buf_json'); return new Float64Array(Uint8Array.from(a).buffer); }]);
  }
  if (kind === 'electron') {
    const e = window.benchElectron;
    const view = (u8) => new Float64Array(u8.buffer.slice(u8.byteOffset, u8.byteOffset + u8.byteLength));
    tests.push(['electron-ipcRenderer.invoke(Buffer)', async () => view(await e.getBuf())]);
    tests.push(['electron-MessagePort(Buffer)', () => e.getBufPort().then(view)]);
  }
  const results = [];
  for (const [n, fn] of tests) { try { results.push(await timeIt(n, fn)); } catch (err) { results.push({ name: n, error: String(err) }); } }
  onDone({ ipc: results });
}

```

## page/src/main.jsx
```
import React, { useState, lazy, Suspense } from 'react';
import { createRoot } from 'react-dom/client';
import { post, shellKind, runId, sceneName } from './bridge.js';

const scene = sceneName();
const run = runId();
const Scenes = { charts: lazy(() => import('./charts.jsx')), flow: lazy(() => import('./flow.jsx')), ui: lazy(() => import('./ui.jsx')) };
const kind = shellKind();
const t = { load: null, fcp: null };
new PerformanceObserver((l) => { for (const e of l.getEntries()) if (e.name === 'first-contentful-paint') t.fcp = e.startTime; }).observe({ type: 'paint', buffered: true });

const env = () => ({ ua: navigator.userAgent, innerWidth: innerWidth, innerHeight: innerHeight, dpr: devicePixelRatio, vis: document.visibilityState, focus: document.hasFocus() });
function App() {
  const [msg, setMsg] = useState('loading ' + scene);
  const S = Scenes[scene];
  const onReady = () => setMsg('running ' + scene);
  const onDone = async (res) => { setMsg('done'); await post(kind, { shell: kind, scene, run, ...res, env: env() }); };
  if (!S) return <div style={{ padding: 20 }}>idle — scene "{scene}"</div>;
  return <Suspense fallback={null}><S onReady={onReady} onDone={onDone} /><div id="hud" style={{ position: 'fixed', right: 8, bottom: 8, background: '#000a', color: '#fff', padding: '2px 6px', fontSize: 11, zIndex: 99 }}>{msg}</div></Suspense>;
}
createRoot(document.getElementById('root')).render(<App />);

addEventListener('load', async () => {
  const wall = Date.now();
  t.load = performance.now();
  if (scene === 'idle') {
    await new Promise((r) => setTimeout(r, 300));
    await post(kind, { shell: kind, scene, run, load_wall_ms: wall, load_perf_ms: t.load, fcp_ms: t.fcp, time_origin: performance.timeOrigin, env: env() });
  } else if (scene === 'ipc') {
    const { runIpc } = await import('./ipc.js');
    await runIpc((r) => post(kind, { shell: kind, scene, run, ...r, env: env() }));
  }
});

```

## electron/package.json
```
{ "name": "shell-bench-electron", "version": "1.0.0", "main": "main.js", "private": true, "devDependencies": { "electron": "45.3.0" } }

```

## electron/main.js
```
const { app, BrowserWindow, ipcMain, MessageChannelMain } = require('electron');
const path = require('path');
const COLLECTOR = process.env.BENCH_COLLECTOR || 'http://127.0.0.1:7777';
const SCENE = process.env.BENCH_SCENE || 'idle';
const RUN = process.env.BENCH_RUN || '0';
const N = 1250000;
const buf = Buffer.from(new Float64Array(N).map(() => Math.random()).buffer);
ipcMain.handle('report', async (_e, json) => { await fetch(COLLECTOR + '/result', { method: 'POST', body: json }); });
ipcMain.handle('buf', () => buf); // structured clone of Buffer/Uint8Array
ipcMain.handle('buf-port', (e) => {
  const { port1, port2 } = new MessageChannelMain();
  port1.postMessage(buf); port1.start();
  e.sender.postMessage('buf-port', null, [port2]);
});
app.whenReady().then(() => {
  const win = new BrowserWindow({ width: 1440, height: 900, useContentSize: true, x: 0, y: 30, show: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: false, additionalArguments: ['--bench-run=' + RUN, '--bench-scene=' + SCENE] } });
  win.loadFile(path.join(__dirname, 'dist', 'index.html'), { hash: SCENE });
  win.focus();
});
app.on('window-all-closed', () => app.quit());

```

## electron/preload.js
```
const { contextBridge, ipcRenderer } = require('electron');
const arg = (k) => (process.argv.find((a) => a.startsWith('--' + k + '=')) || '').split('=')[1];
contextBridge.exposeInMainWorld('__BENCH_RUN', arg('bench-run'));
contextBridge.exposeInMainWorld('__BENCH_SCENE', arg('bench-scene'));
contextBridge.exposeInMainWorld('benchElectron', {
  report: (json) => ipcRenderer.invoke('report', json),
  getBuf: () => ipcRenderer.invoke('buf'),
  getBufPort: () => new Promise((res) => { ipcRenderer.once('buf-port', (e) => { const p = e.ports[0]; p.onmessage = (m) => { res(m.data); p.close(); }; p.start(); }); ipcRenderer.invoke('buf-port'); }),
});

```

## tauri-app/package.json
```
{ "name": "shell-bench-tauri", "private": true, "devDependencies": { "@tauri-apps/cli": "2.12.4" } }

```

## tauri-app/src-tauri/Cargo.toml
```
[package]
name = "shell-bench-tauri"
version = "0.1.0"
edition = "2021"

[build-dependencies]
tauri-build = { version = "2", features = [] }

[dependencies]
tauri = { version = "2", features = [] }
serde_json = "1"

[profile.release]
opt-level = "s"
lto = true
codegen-units = 1
panic = "abort"
strip = true

```

## tauri-app/src-tauri/build.rs
```
fn main() { tauri_build::build() }

```

## tauri-app/src-tauri/tauri.conf.json
```
{
  "$schema": "https://schema.tauri.app/config/2",
  "productName": "shell-bench-tauri",
  "version": "0.1.0",
  "identifier": "nl.tue.shellbench",
  "build": { "frontendDist": "../../page/dist" },
  "app": { "withGlobalTauri": true, "windows": [], "security": { "csp": null } },
  "bundle": { "active": true, "targets": ["app"], "icon": ["icons/icon.png"] }
}

```

## tauri-app/src-tauri/src/main.rs
```
use std::sync::Mutex;
use tauri::ipc::{Channel, InvokeResponseBody, Response};
use tauri::{State, WebviewUrl, WebviewWindowBuilder};

struct Buf(Vec<u8>);
struct Out(Mutex<String>);

#[tauri::command]
fn report(json: String, out: State<Out>) {
    let dir = std::env::var("BENCH_OUT_DIR").unwrap_or_else(|_| "/tmp/shell-bench/results/tauri-out".into());
    let _ = std::fs::create_dir_all(&dir);
    let v: serde_json::Value = serde_json::from_str(&json).unwrap_or_default();
    let run = v["run"].as_str().unwrap_or("x").to_string();
    let _ = std::fs::write(format!("{}/{}.json.tmp", dir, run), &json);
    let _ = std::fs::rename(format!("{}/{}.json.tmp", dir, run), format!("{}/{}.json", dir, run));
    *out.0.lock().unwrap() = run;
}

#[tauri::command]
fn get_buf(b: State<Buf>) -> Response { Response::new(b.0.clone()) }

#[tauri::command]
fn stream_buf(b: State<Buf>, ch: Channel<InvokeResponseBody>) { let _ = ch.send(InvokeResponseBody::Raw(b.0.clone())); }

#[tauri::command]
fn get_buf_json(b: State<Buf>) -> Vec<u8> { b.0.clone() } // naive: serialised as JSON array of numbers

fn main() {
    let scene = std::env::var("BENCH_SCENE").unwrap_or_else(|_| "idle".into());
    let run = std::env::var("BENCH_RUN").unwrap_or_else(|_| "0".into());
    // 10 MB = 1,250,000 float64
    let mut bytes = Vec::with_capacity(10_000_000);
    let mut x: u64 = 88172645463325252;
    for _ in 0..1_250_000u32 { x ^= x << 13; x ^= x >> 7; x ^= x << 17; bytes.extend_from_slice(&((x >> 11) as f64 / (1u64 << 53) as f64).to_le_bytes()); }
    tauri::Builder::default()
        .manage(Buf(bytes))
        .manage(Out(Mutex::new(String::new())))
        .invoke_handler(tauri::generate_handler![report, get_buf, stream_buf, get_buf_json])
        .setup(move |app| {
            let init = format!("window.__BENCH_RUN={:?};window.__BENCH_SCENE={:?};", run, scene);
            let w = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("bench").inner_size(1440.0, 932.0).position(0.0, 30.0).initialization_script(&init).build()?;
            let _ = w.set_position(tauri::LogicalPosition::new(0.0, 30.0)); let _ = w.set_size(tauri::LogicalSize::new(1440.0, 932.0)); let _ = w.set_focus();
            let _ = app.handle();
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error");
}

```

## collector.mjs
```
// Tiny HTTP collector: serves page/dist, POST /result stores JSON, GET /buf returns 10 MB Float64Array.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
const DIST = '/tmp/shell-bench/page/dist';
const N = 1250000;
const BUF = Buffer.from(new Float64Array(N).map(() => Math.random()).buffer);
const mime = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };
export function startCollector(port = 7777) {
  const results = new Map(); // key = shell|scene|run -> json
  const waiters = new Map();
  const srv = http.createServer((req, res) => {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Headers', '*');
    if (req.method === 'OPTIONS') { res.writeHead(204); return res.end(); }
    if (req.method === 'POST' && req.url === '/result') {
      let b = ''; req.on('data', (d) => (b += d)); req.on('end', () => {
        const j = JSON.parse(b); const k = String(j.run);
        results.set(k, j); const w = waiters.get(k); if (w) { waiters.delete(k); w(j); }
        res.writeHead(200); res.end('ok');
      }); return;
    }
    if (req.url === '/buf') { res.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Content-Length': BUF.length, 'Cache-Control': 'no-store' }); return res.end(BUF); }
    let p = req.url.split('?')[0]; if (p === '/') p = '/index.html';
    const f = path.join(DIST, p);
    if (!f.startsWith(DIST) || !fs.existsSync(f)) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'Content-Type': mime[path.extname(f)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
    fs.createReadStream(f).pipe(res);
  });
  srv.listen(port, '127.0.0.1');
  return {
    srv,
    wait: (key, ms) => new Promise((resolve, reject) => {
      if (results.has(key)) return resolve(results.get(key));
      const t = setTimeout(() => { waiters.delete(key); reject(new Error('timeout ' + key)); }, ms);
      waiters.set(key, (j) => { clearTimeout(t); resolve(j); });
    }),
  };
}

```

## runner.mjs
```
// Usage: node runner.mjs <shell> <plan>   shell: chrome|safari|electron|tauri   plan: all|idle|scenes|ipc
import { spawn, execSync } from 'node:child_process';
import fs from 'node:fs';
import { startCollector } from './collector.mjs';
const shell = process.argv[2]; const plan = process.argv[3] || 'all';
const OUT = `/tmp/shell-bench/results/${shell}.jsonl`;
fs.mkdirSync('/tmp/shell-bench/results', { recursive: true });
const PORT = 7777; const BASE = `http://127.0.0.1:${PORT}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const col = startCollector(PORT);
const sh = (c) => { try { return execSync(c, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout: 15000 }); } catch { return ''; } };

const psAll = () => sh('ps -axo pid=,ppid=,rss=,comm=').trim().split('\n').map((l) => { const m = l.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/); return m && { pid: +m[1], ppid: +m[2], rss: +m[3], comm: m[4] }; }).filter(Boolean);
const webkitPids = () => new Set(psAll().filter((p) => /com\.apple\.WebKit\.(WebContent|GPU|Networking)/.test(p.comm)).map((p) => p.pid));
function tree(root) { const all = psAll(); const set = new Set([root]); let grew = true; while (grew) { grew = false; for (const p of all) if (!set.has(p.pid) && set.has(p.ppid)) { set.add(p.pid); grew = true; } } return all.filter((p) => set.has(p.pid)); }
function footprintMB(pids) { // physical footprint (macOS `footprint`), best effort
  if (!pids.length) return null; const o = sh(`footprint ${pids.join(' ')} 2>/dev/null | grep -E "^\\s*TOTAL|Footprint:" | tail -2`);
  return o.trim() || null;
}

const chromeBin = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const adapters = {
  chrome: {
    launch(scene, run) {
      const prof = '/tmp/shell-bench/prof-chrome-' + run.replace(/\W/g, '_');
      const p = spawn(chromeBin, [`--user-data-dir=${prof}`, '--no-first-run', '--no-default-browser-check', '--window-size=1440,900', '--window-position=0,0', '--disable-session-crashed-bubble', `--app=${BASE}/index.html?run=${run}#${scene}`], { stdio: 'ignore' });
      return { pid: p.pid, procs: () => tree(p.pid), kill: () => { try { process.kill(p.pid, 'SIGKILL'); } catch {} sh(`pkill -9 -f "${prof}"`); fs.rmSync(prof, { recursive: true, force: true }); } };
    },
  },
  electron: {
    launch(scene, run) {
      const p = spawn('/tmp/shell-bench/electron/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron', ['/tmp/shell-bench/electron'], { stdio: 'ignore', env: { ...process.env, BENCH_SCENE: scene, BENCH_RUN: run, BENCH_COLLECTOR: BASE } });
      return { pid: p.pid, procs: () => tree(p.pid), kill: () => { try { process.kill(p.pid, 'SIGKILL'); } catch {} sh('pkill -9 -f shell-bench/electron'); } };
    },
  },
  tauri: {
    launch(scene, run) {
      const before = webkitPids();
      const p = spawn('/tmp/shell-bench/tauri-app/src-tauri/target/release/shell-bench-tauri', [], { stdio: 'ignore', env: { ...process.env, BENCH_SCENE: scene, BENCH_RUN: run, BENCH_COLLECTOR: BASE } });
      return { pid: p.pid, procs: () => { const t = tree(p.pid); const ids = new Set(t.map((x) => x.pid)); const wk = psAll().filter((x) => /com\.apple\.WebKit\.(WebContent|GPU|Networking)/.test(x.comm) && !before.has(x.pid)); return [...t, ...wk.filter((x) => !ids.has(x.pid))]; }, kill: () => { try { process.kill(p.pid, 'SIGKILL'); } catch {} } };
    },
  },
  safari: {
    launch(scene, run) {
      const url = `${BASE}/index.html?run=${run}#${scene}`;
      sh(`osascript -e 'tell application "Safari" to quit'`); // ensure a cold Safari launch each run
      const before = webkitPids();
      const p = spawn('osascript', ['-e', 'tell application "Safari" to activate', '-e', `tell application "Safari" to make new document with properties {URL:"${url}"}`, '-e', 'delay 1', '-e', 'tell application "Safari" to set bounds of front window to {0, 30, 1440, 930}'], { stdio: 'ignore' });
      return { pid: null, procs: () => psAll().filter((x) => /Safari\.app\/Contents\/MacOS\/Safari$/.test(x.comm) || x.comm === 'Safari' || (/com\.apple\.WebKit\.(WebContent|GPU|Networking)/.test(x.comm) && !before.has(x.pid))), kill: () => { sh(`osascript -e 'tell application "Safari" to quit'`); } };
    },
  },
}[shell];

async function once(scene, run, timeout) {
  const t0 = Date.now();
  const h = adapters.launch(scene, run);
  const key = run;
  let res = null, err = null;
  try {
    if (shell === 'tauri') {
      const f = `/tmp/shell-bench/results/tauri-out/${run}.json`; fs.mkdirSync('/tmp/shell-bench/results/tauri-out', { recursive: true }); fs.rmSync(f, { force: true });
      const dl = Date.now() + timeout; while (Date.now() < dl && !fs.existsSync(f)) await sleep(100);
      if (!fs.existsSync(f)) throw new Error('timeout ' + key); await sleep(50); res = JSON.parse(fs.readFileSync(f, 'utf8'));
    } else res = await col.wait(key, timeout);
  } catch (e) { err = String(e); }
  await sleep(scene === "idle" ? 1500 : 800);
  const procs = h.procs();
  const rss_mb = Math.round(procs.reduce((a, p) => a + p.rss, 0) / 1024);
  const fp = footprintMB(procs.map((p) => p.pid));
  h.kill();
  await sleep(1500);
  const row = { shell, scene, run, launch_wall_ms: t0, rss_mb, nprocs: procs.length, footprint_raw: fp, result: res, error: err };
  fs.appendFileSync(OUT, JSON.stringify(row) + '\n');
  console.log(shell, scene, run, err ? 'ERR ' + err : 'ok', 'rss', rss_mb, 'procs', procs.length, res && res.p50_ms !== undefined ? `fps ${res.fps_avg} p50 ${res.p50_ms} p95 ${res.p95_ms} p99 ${res.p99_ms} >50:${res.frames_gt_50ms}` : '');
  return row;
}
const idleRuns = 5, sceneRuns = 3;
if (plan === 'warm') await once('idle', `${shell}-warm`, 40000);
if (plan === 'all' || plan === 'idle') { await once('idle', `${shell}-warm`, 40000); for (let i = 1; i <= idleRuns; i++) await once('idle', `${shell}-idle-${i}`, 40000); }
if (plan === 'all' || plan === 'scenes') for (const sc of ['charts', 'flow', 'ui']) for (let i = 1; i <= sceneRuns; i++) await once(sc, `${shell}-${sc}-${i}`, 90000);
if (plan === 'all' || plan === 'ipc') await once('ipc', `${shell}-ipc-1`, 120000);
if (plan.startsWith('one:')) { const [, sc] = plan.split(':'); await once(sc, `${shell}-${sc}-t`, 90000); }
col.srv.close(); process.exit(0);

```

## aggregate.mjs
```
// Reads results/*.jsonl, prints markdown tables. node aggregate.mjs > results/tables.md
import fs from 'node:fs';
const shells = ['tauri', 'electron', 'chrome', 'safari'];
const rows = [];
for (const s of shells) { const f = `/tmp/shell-bench/results/${s}.jsonl`; if (fs.existsSync(f)) for (const l of fs.readFileSync(f, 'utf8').trim().split('\n')) rows.push(JSON.parse(l)); }
const med = (a) => { a = a.filter((x) => x != null && !Number.isNaN(x)).sort((x, y) => x - y); if (!a.length) return null; const m = a.length >> 1; return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2; };
const f1 = (x) => (x == null ? 'n/a' : (Math.round(x * 10) / 10).toString());
const fpMB = (raw) => { if (!raw) return null; const m = raw.match(/Summary Footprint:\s*([\d.]+)\s*(KB|MB|GB)/); if (!m) { const m2 = raw.match(/Footprint:\s*([\d.]+)\s*(KB|MB|GB)/g); return null; } return +m[1] * ({ KB: 1 / 1024, MB: 1, GB: 1024 }[m[2]]); };
const pick = (s, sc, filter = () => true) => rows.filter((r) => r.shell === s && r.scene === sc && !r.run.endsWith('-warm') && filter(r));
let out = '';
const p = (x = '') => (out += x + '\n');
p('### Cold start (launch -> `load` event / first-contentful-paint), 5 runs after 1 discarded warm-up, ms');
p('| Shell | load median | load min–max | FCP median | idle RSS MB (tree) median | idle footprint MB median | #procs |');
p('|---|---|---|---|---|---|---|');
for (const s of shells) {
  const r = pick(s, 'idle').filter((x) => x.result);
  if (!r.length) { p(`| ${s} | no data | | | | | |`); continue; }
  const load = r.map((x) => x.result.load_wall_ms - x.launch_wall_ms);
  const fcp = r.map((x) => (x.result.fcp_ms != null ? x.result.time_origin + x.result.fcp_ms - x.launch_wall_ms : null));
  p(`| ${s} (n=${r.length}) | ${f1(med(load))} | ${Math.min(...load)}–${Math.max(...load)} | ${f1(med(fcp))} | ${f1(med(r.map((x) => x.rss_mb)))} | ${f1(med(r.map((x) => fpMB(x.footprint_raw))))} | ${med(r.map((x) => x.nprocs))} |`);
}
for (const sc of ['charts', 'flow', 'ui']) {
  p(); p(`### Scene \`#${sc}\` — median of 3 runs, 10 s scripted`);
  p('| Shell | frames | fps avg | p50 ms | p95 ms | p99 ms | max ms | frames>50ms | frames>33ms | longtasks (count / total ms) | RSS MB after | footprint MB after | procs | init render ms |');
  p('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|');
  for (const s of shells) {
    const r = pick(s, sc).filter((x) => x.result && x.result.frames);
    if (!r.length) { p(`| ${s} | no data |`); continue; }
    const m = (k) => med(r.map((x) => x.result[k]));
    const lt = r[0].result.longtasks == null ? 'unsupported' : `${f1(m('longtasks'))} / ${f1(m('longtask_total_ms'))}`;
    p(`| ${s} (n=${r.length}) | ${f1(m('frames'))} | ${f1(m('fps_avg'))} | ${f1(m('p50_ms'))} | ${f1(m('p95_ms'))} | ${f1(m('p99_ms'))} | ${f1(m('max_ms'))} | ${f1(m('frames_gt_50ms'))} | ${f1(m('frames_gt_33ms'))} | ${lt} | ${f1(med(r.map((x) => x.rss_mb)))} | ${f1(med(r.map((x) => fpMB(x.footprint_raw))))} | ${med(r.map((x) => x.nprocs))} | ${sc === 'charts' ? f1(m('init_render_ms')) : '–'} |`);
  }
  p(); p('Per-run fps / p95 / >50ms: ' + shells.map((s) => `${s}: ` + (pick(s, sc).filter((x) => x.result && x.result.frames).map((x) => `${x.result.fps_avg}/${x.result.p95_ms}/${x.result.frames_gt_50ms}`).join(', ') || 'n/a')).join(' | '));
}
p(); p('### IPC: 10 MB Float64Array (1,250,000 doubles) delivered to the page, 5 runs, ms (median [min–max]) and MB/s at median');
p('| Shell | Mechanism | median ms | min–max | MB/s | checksum ok |');
p('|---|---|---|---|---|---|');
for (const s of shells) {
  const r = pick(s, 'ipc').find((x) => x.result && x.result.ipc);
  if (!r) { p(`| ${s} | no data | | | | |`); continue; }
  for (const t of r.result.ipc) {
    if (t.error) { p(`| ${s} | ${t.name} | error: ${t.error} | | | |`); continue; }
    const ms = t.runs.map((x) => x.ms); const m = med(ms);
    p(`| ${s} | ${t.name} | ${f1(m)} | ${Math.min(...ms)}–${Math.max(...ms)} | ${f1(10 / (m / 1000))} | ${t.runs.every((x) => x.ok && Math.abs(x.sum - t.runs[0].sum) < 1e-9)} |`);
  }
}
p(); p('### Viewport actually seen by the page (innerWidth x innerHeight @dpr, visibility, hasFocus)');
for (const s of shells) { const r = rows.find((x) => x.shell === s && x.result && x.result.env); if (r) p(`- ${s}: ${r.result.env.innerWidth}x${r.result.env.innerHeight} @${r.result.env.dpr}, ${r.result.env.vis}, focus=${r.result.env.focus}; UA: \`${r.result.env.ua}\``); }
const errs = rows.filter((x) => x.error); p(); p('Errors/timeouts: ' + (errs.length ? errs.map((x) => `${x.run} (${x.error})`).join('; ') : 'none'));
console.log(out);

```

## run-all.sh
```
#!/bin/bash
# Runs every shell sequentially (one window at a time, frontmost). Log: /tmp/shell-bench/run-all.log
cd /tmp/shell-bench
for s in tauri electron chrome safari; do
  echo "=== $s $(date)"; node runner.mjs $s all
done
echo "=== done $(date)"

```

Note: `tauri-app/src-tauri/icons/icon.png` was a generated 256x256 solid-colour PNG (node zlib script); `page/electron/dist` was a symlink to `page/dist`.

## Follow-up 2026-11-12: plain WKWebView host with the 60 Hz preference toggle (`scene <url> [unlock]`)

Served `page/dist` over `http://127.0.0.1:4179` (static server that appends POSTed results to a JSONL file); 3 interleaved runs per scene.

```swift
import Cocoa
import WebKit

// usage: scene <url> [unlock]  -> opens the benchmark page in a plain WKWebView (1440x900) on the 120 Hz screen
let url = CommandLine.arguments[1]
let unlock = CommandLine.arguments.contains("unlock")
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let cfg = WKWebViewConfiguration()
if unlock {
  let prefs = cfg.preferences
  let fsel = NSSelectorFromString("_features"), ssel = NSSelectorFromString("_setEnabled:forFeature:")
  if let cls = NSClassFromString("WKPreferences") as? NSObject.Type, let feats = cls.perform(fsel)?.takeUnretainedValue() as? [NSObject] {
    for f in feats where (f.value(forKey: "key") as? String) == "PreferPageRenderingUpdatesNear60FPSEnabled" {
      typealias Fn = @convention(c) (AnyObject, Selector, Bool, AnyObject) -> Void
      unsafeBitCast(prefs.method(for: ssel), to: Fn.self)(prefs, ssel, false, f)
    }
  }
}
let scr = NSScreen.screens.max(by: { $0.maximumFramesPerSecond < $1.maximumFramesPerSecond })!
let win = NSWindow(contentRect: NSRect(x: scr.frame.minX + 20, y: scr.frame.minY + 20, width: 1440, height: 900), styleMask: [.titled], backing: .buffered, defer: false)
let wv = WKWebView(frame: win.contentView!.bounds, configuration: cfg)
win.contentView = wv
win.makeKeyAndOrderFront(nil)
win.setFrameOrigin(NSPoint(x: scr.frame.minX + 20, y: scr.frame.minY + 20))
app.activate(ignoringOtherApps: true)
wv.load(URLRequest(url: URL(string: url)!))
DispatchQueue.main.asyncAfter(deadline: .now() + 22) { exit(0) }
app.run()
```

Raw rows (run, fps, p50, p95, p99, max ms, frames > 50 ms, frames > 33 ms):

```
default-charts-1	59.57	17	18	22	38	0	1
default-charts-2	59.56	17	18	22	41	0	2
default-charts-3	59.6	17	18	20	50	0	2
default-flow-1	59.95	17	17	20	25	0	0
default-flow-2	59.91	17	18	18	31	0	0
default-flow-3	59.92	17	17	18	31	0	0
default-ui-1	59.73	17	23	25	60	1	1
default-ui-2	59.59	16	23	26	60	1	3
default-ui-3	59.64	16	23	25	63	1	2
unlock-charts-1	70.6	14	17	20	49	0	2
unlock-charts-2	72.22	14	17	19	53	1	1
unlock-charts-3	76.23	13	16	20	48	0	2
unlock-flow-1	116.48	8	11	13	36	0	1
unlock-flow-2	115.19	8	11	13	35	0	1
unlock-flow-3	116.19	8	11	12	26	0	0
unlock-ui-1	90.05	11	15	17	57	1	3
unlock-ui-2	89.86	11	15	18	59	1	1
unlock-ui-3	90.15	11	15	17	57	1	1
```
