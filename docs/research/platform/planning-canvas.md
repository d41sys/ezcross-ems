# R1 — Planning editor for power/energy systems: 2D / geo / 3D, libraries, data model, recommendation for ezcross-ems

Research date: 2026-11-11. Repo facts are from this repo (file paths given). Every external claim has a link; **[vendor]** = vendor-reported, **[INFERENCE]** = my reasoning, not observed, "insufficient data" = could not find it.

---

## 0. Bottom line (read this first)

1. **Keep xyflow (`@xyflow/react` 12.12.1) for the schematic / energy-flow view.** Your sites are tens of nodes and your largest case (a LEC with buildings in zones) is hundreds. That is inside xyflow's comfort range. xyflow is not an SLD engine, but you are not drawing substations; you are drawing a *multi-carrier site schematic* (electricity + heat + gas, PV/BESS/EV/HP/buildings/grid). A strict IEC single-line-diagram editor (JointJS+, yFiles, GoJS) would cost more than it returns.
2. **The biggest quality lever is not the library, it is the data model.** Today the "model" is split between Postgres rows (`Environment`, `Building`, `Asset`, `LEC`), a boolean `SystemConfig` (`hasPv/hasBess/...`) and a JSON blob `metadata.grid_canvas_state` that mixes view state (positions, sizes, viewport, selected tool) with model state (`customEdges`, `deletedEdgeIds`, `deletedNodeIds`). Every mature power tool does the opposite: one network model, many diagrams that only store layout. Fix this first (≈5–6 weeks); every view below then becomes cheap.
3. **Add a geo view (MapLibre GL JS + deck.gl) as the second view. Do not build a 3D editor.** Geo view is where established tools (PowerFactory, NEPLAN, ETAP, SINCAL, PyPSA) put their second diagram, and your `Building` rows already have `latitude/longitude`. 3D is valuable only for PV roof layout/shading, and the existing react-three-fiber building scene (`frontend/components/building-panel/building-scene.tsx`, 519 lines) already covers the "what is installed around this building" preview. Keep it read-only and drive it from the model.
4. **Freeze the wgpu 2D site-plan prototype as a rendering path; harvest its state/undo/collision logic into a UI-free Rust crate.** The owner's direction is "Rust core + JS view layer"; a native Rust canvas re-implements forms, text editing, accessibility, ports, routing and marquee selection that xyflow already gives you, for no measured gain at your scale.
5. Effort (1 senior engineer, calendar weeks): model + views separation **5–6 w**; xyflow hardening **3–4 w**; geo view **4–6 w** (read-only overlay 2–3 w); 3D re-wiring to the model **1 w**; Rust model crate extraction **1–2 w**. Full table in §7.

---

## 1. How established tools present network/system models

### 1.1 Pattern across tools: one model, several diagram *views*, layout stored separately

| Tool | How the model is shown | Evidence |
|---|---|---|
| **DIgSILENT PowerFactory** | Two diagram families: single-line (schematic **and** geographic, GPS-based with OSM/Esri/Google/Bing/IGN/WMS backgrounds) and block diagrams for dynamic models. "An element can be represented in several diagrams and it's possible to easily switch between the different representations." Diagram Layout Tool auto-draws full network, k-neighbourhood, feeders, substations; substations have three detail levels (composite node / design view / detailed). Colouring by voltage, owner or results (heatmap); line width by loading; arrows for flow direction; diagram layers with opacity; global template libraries (substation configurations, WTGs, PV systems). | [Network Model Diagrams in PowerFactory](https://www.digsilent.de/en/paper-reader-pf-en/network-model-diagrams-in-powerfactory.html), [Network diagrams and graphic features](https://www.digsilent.de/en/network-diagrams-and-graphic-features.html) |
| **ETAP** | "Intelligent" single-line diagram (iSLD) on a multi-dimensional database/digital twin: Auto-Build with rule-based alignment, themes (colour by phase/voltage/area/feeder/grounding), result **datablocks** on the diagram, zoom-dependent detail ("Auto-Range"), composite (nested) networks, circuit continuity (de-energized elements drawn semi-transparent), templates, and "Synchronized GIS & one-line views". **[vendor]** | [ETAP intelligent single-line diagram](https://etap.com/solutions/intelligent-single-line-diagram) |
| **PSS/E** | The one-line diagram is a **separate file** (`*.sld`, "Slider") bound to the data file (`*.sav`); the handout warns that deleting a *bound* item in the diagram deletes it from the data file, so you switch "bind items" off before rearranging. Diagram is grown from a bus ("Grow N levels") and tidied by hand (knee points on lines); colour by voltage thresholds. | [CSU ECE461 Lab 2 handout](https://www.engr.colostate.edu/ECE461/labs/lab2_1LineDiagram.pdf) |
| **PSCAD** | Schematic (EMT) editor; PRSIM importer converts PSS/E and PowerFactory data and "import[s] location data for automatic schematic expansion", i.e. the schematic is *generated* from a model plus location data. **[vendor]** | [PSCAD V5 features](https://www.pscad.com/software/pscad/v5-features) |
| **NEPLAN** | GIS-driven: GIS import with plausibility check and optional simplification, WMS background maps (public or in-house), per-point "show in Google Maps", KML export. Same interface for gas, water, district heating. **[vendor]** | [NEPLAN geographical data and maps](https://neplan.ch/description/geographical-data-and-maps/) |
| **Siemens PSS®SINCAL** | Electrical **and pipe networks (gas, water, heating/cooling)** in one platform; GIS interfaces (Smallworld, Esri ArcMap/ArcGIS Pro Utility Network, Shape, spatial DB, Smallworld CIM15), CIM import (10–16 profiles), "Graphical Model Builder", COM API, multi-user master DB. Closest conceptual match to your electricity + heat requirement. **[vendor]** | [PSS®SINCAL 21.0 technical description](https://assets.new.siemens.com/siemens/assets/api/uuid:aa3817b6-d53e-4603-9748-9960594f0dd9/pss-sincal-platform-21-0-technical-description.pdf) |
| **MATLAB Simscape Electrical** | Schematic with **typed ports**: conserving ports connect only to the same port type; three-phase composite ports only to composite ports; physical signal ports reach Simulink only through converter blocks; each physical network needs exactly one Solver Configuration block and (electrical) a Reference block. This is the model for *connection validation*. | [Essential electrical modeling techniques](https://www.mathworks.com/help/simscape-electrical/ug/essential-electrical-modeling-techniques.html) |
| **OpenModelica (OMEdit) / Modelica** | Connections are semantics; graphics are **annotations**: an `Icon` layer (view from outside) and a `Diagram` layer (view from inside), each with its own coordinate system, graphic items and `Placement`. Layout is data attached to, but not part of, the model. | [Modelica by Example: graphical annotations](https://mbe.modelica.university/components/connectors/annotations/), [OMEdit user guide](https://openmodelica.org/doc/OpenModelicaUsersGuide/latest/omedit.html) |
| **HOMER Pro** | Design page "showing the Schematic on the left. You can add and edit loads, components, and resources." Component settings are forms; the schematic is a summary. Beyond that: insufficient data on how interactive the schematic is. | [HOMER Pro: Design](https://support.ul-renewables.com/homer-manual-pro/design.html) |
| **PLEXOS** | Object model of regions, zones, nodes, lines, resources (training course outline); GUI diagram capabilities: insufficient data (course content is behind a login). | [PLEXOS System Topology course](https://xpert.energyexemplar.com/2-system-topology) |
| **pandapower** | Matplotlib and Plotly plotting. When a network has no geo coordinates, `create_generic_coordinates()` invents them with igraph (recommended) or graphviz/networkx, and can plot either a geographic plan or a *structural* plan (`respect_switches=True`). | [pandapower plotting](https://pandapower.readthedocs.io/en/latest/plotting.html), [Generic coordinates](https://pandapower.readthedocs.io/en/stable/plotting/matplotlib/generic.html) |
| **PyPSA** | `n.explore()` returns a `pydeck.Deck` (deck.gl): buses as circles scaled by value, lines/links/transformers with width, colour, flow arrows, tooltips, HTML export. Positions are plain `x,y` columns on buses. Latest PyPSA 1.4.0; pandapower 3.5.6. Precedent for deck.gl in an energy-modelling tool. | [PyPSA interactive maps](https://docs.pypsa.org/latest/user-guide/plotting/explore/) |
| **Grid2Op (RTE)** | Model = physical graph (buses, lines; networkx via `get_energy_graph()`). Plotting (`PlotMatplot`, `PlotPlotly`, `EpisodeReplay` gif) takes an optional `grid_layout` dict; if none, uses the one stored in the observation space. Layout is external, model topology is immutable. | [Grid2Op plotting](https://github.com/rte-france/Grid2Op/blob/dev_multiagent/docs/plot.rst), [grid graph](https://grid2op.readthedocs.io/en/stable/grid_graph.html), [BasePlot source](https://github.com/Grid2op/grid2op/blob/master/grid2op/PlotGrid/BasePlot.py) |

### 1.2 What this tells you

* **Single-line (schematic) and geographic are the two standard views; a "network area"/overview graph is the third** (PowerFactory interchange diagrams; PowSyBl NAD). **None of them treats 3D as a network view.** 3D appears in PV design tools (§3).
* **Result overlays are a first-class feature of the diagram, not a separate chart**: colour/width by loading, flow arrows, datablocks, heatmaps (PowerFactory, ETAP, PSS/E "animate flows", PyPSA `explore`). In your repo results live in `OneLineDiagram` props (`dispatchData`) and separate KPI panels; an overlay layer keyed by element id would serve all views.
* **Generated diagrams are normal**: PowerFactory Diagram Layout Tool, PSCAD PRSIM, pandapower generic coordinates, PowSyBl auto layout, Elia's SLD generator. Users do not expect to hand-place every symbol; they expect *auto-layout then tweak*.
* **Typed connection rules + continuity checks are standard**: Simscape port types; ETAP circuit continuity; PSS/E voltage colour thresholds.

### 1.3 IEC 60617 and CIM/CGMES Diagram Layout

* **IEC 60617** is the symbol standard (~1,900 symbols). The database is **subscription-only**, and the IEC copyright notice says "duplication of the databases or the extraction of substantial portions of them for commercial exploitation or for free sharing is prohibited without the explicit, written approval of the IEC" ([IEC 60617 database](https://library.iec.ch/iec60617)). Free "IEC 60617 SVG" packs exist ([deskely](https://deskely.com/resources/sld-symbols/iec-60617), [powston/electrical-symbols](https://github.com/powston/electrical-symbols)); I did not verify their licences. **Practical rule:** draw your own small SVG set that follows IEC glyph conventions (transformer, busbar, breaker, inverter/converter, battery, meter, generator) and use plain pictograms for what IEC does not cover as electrical symbols (EV charger, heat pump, boiler: [INFERENCE: I did not search the database for these]). A strict IEC look is a regulatory need for substation permits (Elia case), not for an energy-planning lab tool.
* **CIM Diagram Layout (DL)**, IEC 61970-453:2014 ed. 2: "Diagram layout profile", part of the EMS-API series; the 2014 edition replaced the earlier SVG-based approach with a Diagram Layout package integrated in the CIM model (IEC 61970-301). Spec costs CHF 210 ([IEC webstore](https://webstore.iec.ch/en/publication/6213)). Concepts (from SOPTIM's open-source editor README): `Diagram` (orientation, initial view window), `DiagramObject` (drawingOrder, isPolygon, offsetX/Y, rotation, link to the IdentifiedObject it depicts, style), `DiagramObjectPoint` (sequenceNumber, x, y, optional z), `DiagramObjectGluePoint` (points of different objects that are logically glued), `VisibilityLayer`, `DiagramStyle` ([SOPTIM CIMDiagramLayoutEditor](https://github.com/SOPTIM/CIMDiagramLayoutEditor), Apache-2.0, 3 stars, "proof of concept, not for production").
* CGMES profiles are `EQ` (equipment), `SSH`, `TP`, `SV`, **`DL`** (diagram layout) and **`GL`** (geographical layout); EQ can be node/breaker or bus/branch ([PowSyBl CGMES docs](https://github.com/powsybl/powsybl-core/blob/main/docs/grid_exchange_formats/cgmes/index.md)). PowSyBl's single-line diagram supports "fully automatic, semi-automatic (relative positions for busbar sections and feeders), CGMES DL" layout modes and renders SVG ([powsybl-diagram](https://github.com/powsybl/powsybl-diagram), MPL-2.0, 134 stars; Java).
* **Verdict on CGMES DL as storage:** no. It is RDF/XML over a full CIM EQ model and your entities (EV charger, heat pump, building with demand profile, carrier-agnostic) are not in CGMES EQ. **Do borrow the shape**: a diagram is a list of objects, each referencing a model element id, each with points + rotation + drawing order, optionally "glued" points for connections, in a separate `Diagram`/`View` record; electrical *layout* and *geographic* layout are separate profiles. Design your layout record so it can be exported to DL/GL later (1:1 field mapping) without making CIM your database.

---

## 2. Library options and limits

### 2.1 xyflow / React Flow (what you have)

* `@xyflow/react` **12.12.1** (2026-11-02), MIT, ~39.0k stars ([xyflow/xyflow](https://github.com/xyflow/xyflow)). Repo uses 12.12.0 in `frontend/package.json:57`; 26 files import it; `components/energy-system/` is ~7k lines (15 node components, `energy-system-flow.tsx` 515 lines, `flow-builders.ts` 676 lines, hook `use-grid-canvas.ts` 268 lines).
* **Scaling evidence.**
  * Maintainer: "React Flow is DOM based and therefore not the best choice for displaying thousands of nodes"; stress example: "450 basic nodes are no issue at all"; issue #3044 with 10k nodes/20k handles was unusable ([xyflow issue #3044](https://github.com/xyflow/xyflow/issues/3044)).
  * Synergy Codes benchmark (**biased: they sell JointJS/GoJS/React Flow services**): React Flow initial render 4 s at 5,000 nodes and 9.7 s at 10,000, but "started losing smoothness around 2,000 to 3,000 nodes without aggressive optimization"; JointJS loaded slower (15 s at 5k, 62 s at 10k) but interaction stayed smoother because rendering is outside React ([Large graph visualization in JavaScript](https://www.synergycodes.com/blog/large-graph-visualization-in-javascript)). One controlled benchmark, not a universal limit; node complexity matters more than count.
  * Official guidance: memoize node/edge components and handlers, do not read `nodes` in components, collapse trees via `hidden`, simplify shadows/gradients/animations ([Performance](https://reactflow.dev/learn/advanced-use/performance)); `onlyRenderVisibleElements` "might improve performance … but also adds an overhead" ([ReactFlow props](https://reactflow.dev/api-reference/react-flow)); contextual zoom example shows node content only when zoomed in ([example](https://reactflow.dev/examples/interaction/contextual-zoom)).
* **Editor features already available**: `snapToGrid/snapGrid`, `isValidConnection` (prefer the prop on `<ReactFlow>` over per-Handle for performance), `onReconnect`, `onBeforeDelete`, `connectionRadius`, keyboard a11y, `nodeExtent`, sub-flows ([props](https://reactflow.dev/api-reference/react-flow)). You already built alignment guides (`alignment-guides.tsx`) and a custom history hook (`use-canvas-history.ts`).
* **Gaps vs an SLD engine**: no built-in auto layout (docs recommend dagre/d3-hierarchy/d3-force/ELK), no edge routing (Pro example uses libavoid), no terminals/busbar semantics, no symbol library ([Layouting overview](https://reactflow.dev/learn/layouting/layouting)). Undo/redo is not built in (the Pro example exists; you have your own).
* **Licence note**: MIT; the project asks commercial users to subscribe (Starter $169/month, Professional $289/month) and says to remove the attribution only with a subscription ([React Flow Pro](https://reactflow.dev/pro)). Your code sets `proOptions={{ hideAttribution: true }}` in `energy-system-flow.tsx:444` and `__fixtures__/flow-canvas.tsx:40`. Not a licence breach (MIT), but decide knowingly.

### 2.2 Candidate table

Stars/dates from the GitHub API on 2026-11-11 (`gh api`); licences from the repo LICENSE files.

| Option | Version / activity | Licence | Rendering | Power/SLD fit | Cost for THIS codebase |
|---|---|---|---|---|---|
| **xyflow React** | 12.12.1, 2026-11-02, 39.0k★ | MIT | React DOM nodes, SVG edges | Rich React nodes, forms inside nodes, no SLD semantics | 0 (current) |
| **JointJS (core) / JointJS+** | core v4.2.6 (2026-10-27) MPL-2.0, 5.4k★; JointJS+ commercial | MPL-2.0 / commercial | SVG, own engine outside React | Vendor page claims terminal-level connections, IEC 60617/ANSI symbols, voltage-level styling, CIM binding, viewport culling + LOD + async layout, "thousands of buses and branches per view" **[vendor]** ([energy network diagrams](https://www.jointjs.com/energy-network-diagrams)); Elia (Belgian TSO) uses it to generate SLDs for work permits **[vendor]** ([story](https://www.jointjs.com/success-stories/elia-automates-single-line-diagrams-for-work-permits)). Has SCADA and electric-generator demos ([demos](https://www.jointjs.com/demos/scada)). | JointJS+ Standard listed at $3,468 regular (perpetual, 12 months updates, JointJS for React included; Black Friday −50% on the vendor page as of today). Rewrite of 15 node components + flow-builders: [INFERENCE] 8–12 weeks. Worth it only if IEC-grade SLDs become a requirement. |
| **GoJS** | commercial (Northwoods) | Team $6,990 (≤3 devs), Individual $3,995, perpetual distribution ([pricing](https://gojs.net/latest/pricing)) | Canvas | Built-in layouts, undo/redo transactions, groups; Synergy reports a 10k-object PoC with virtualization at ~60 FPS **[vendor/biased]**. Electrical samples: not verified. | Same rewrite effort as JointJS+; no React-native nodes. Not recommended. |
| **yFiles for HTML** | commercial (yWorks) | quote-based; price: insufficient data ([KB](https://kb.yworks.com/article/27/How-much-does-a-yFiles-license-cost)) | SVG/Canvas/WebGL | Broadest layout/routing library (orthogonal, hierarchic); no energy-specific content verified. | Highest cost, only for serious auto-layout/routing needs. |
| **maxGraph** | v0.25.1 (2026-10-21), 1.15k★, pre-1.0 | Apache-2.0 | SVG | Descendant of the mxGraph engine behind draw.io (lineage from project description, not re-verified) ; undo manager, shapes; no React-node model. | Imperative API, weak fit for React form-nodes. Not recommended. |
| **Rete.js** | `rete` core, last GitHub release v2.0.6 (2025-06-30), 12.3k★ | MIT | pluggable (React plugin) | Dataflow/visual-programming editor; no electrical semantics. | Lateral move from xyflow. Not recommended. |
| **tldraw SDK** | v5.6.0 (2026-10-28), 51.5k★ | Custom licence: production use requires a licence key, 100-day trial, "value-based pricing" ([LICENSE](https://github.com/tldraw/tldraw/blob/main/LICENSE.md), [pricing](https://tldraw.dev/pricing)) | Canvas/DOM hybrid | Whiteboard with freeform shapes; no typed ports/connectivity. | Wrong abstraction for a typed graph. Not recommended. |
| **PixiJS / Konva** | PixiJS v8.22.0 (2026-10-01) MIT 48.7k★; Konva 10.9.1 (2026-10-31) MIT 14.9k★ | MIT | WebGL / 2D canvas | Fast renderer; you build ports, hit-testing, routing, selection, undo, text editing yourself. | [INFERENCE] 8–12 weeks to xyflow parity; only justified for >5k elements or animated flows. |
| **ELK (elkjs)** | 0.12.1 (2026-10-28), 2.9k★ | EPL-2.0 | n/a (layout) | Layered layout with ports and orthogonal routing, async; ~1.4 MB bundle per React Flow docs ([layouting](https://reactflow.dev/learn/layouting/layouting)); complexity "difficult for us to support" per xyflow team. | Add for an "Auto layout" button, run in a Web Worker, lazy-loaded. |
| **dagre** | 5.9k★, pushed 2026-10-24 | MIT | n/a | Simple hierarchical layout, ~40 KB, no edge routing, sub-flow bug with cross-group edges ([layouting](https://reactflow.dev/learn/layouting/layouting)) | Fine for feeder trees; ELK for ports/busbars. |
| **libavoid-js** | 48★, last push 2026-09-06 | LGPL-2.1 | n/a | Orthogonal edge routing around nodes; React Flow Pro example uses it | Small project, LGPL: check static-bundling implications. Optional. |
| **MapLibre GL JS** | v6.17.0 (2026-11-07), 12.1k★ | BSD-3-Clause | WebGL vector tiles | 2D/2.5D map, fill-extrusion buildings | Geo view base map. |
| **deck.gl** | v9.3.12 (2026-10-30), 14.8k★ | MIT | WebGL2/WebGPU layers | Lines, icons, arcs, trips (flow animation), 3D tiles layer; **PyPSA `explore()` is built on it** | Geo view data layers. |
| **Leaflet / react-leaflet** | already in `package.json` (leaflet ^1.9.4, react-leaflet ^5.0.0) | licences not re-verified here (Leaflet is, to my knowledge, BSD-2-Clause) | DOM/canvas raster tiles | Adequate for a few hundred markers/polylines; no vector tiles, no 3D, no WebGL flow animation | Cheapest geo v1 (1.5–2.5 w) but dead-ends before 2.5D. |
| **Kepler.gl** | v3.3.0-alpha.20, 12.1k★, MIT | MIT | deck.gl app | Exploratory analysis app, not an editor | Not for embedding as editor. |
| **three.js + react-three-fiber (+drei)** | three r187 (2026-10-30), r3f v9.8.2 (2026-10-15) | MIT | WebGL | **Already in repo** (`three ^0.186.1`, `@react-three/fiber ^9.8.2`, drei ^10.7.9) | Keep. |
| **Babylon.js** | 9.35.0 (2026-11-06), 26.3k★ | Apache-2.0 | WebGL/WebGPU | Full engine; switching from r3f buys nothing here | Not recommended. |
| **CesiumJS** | 1.147 (2026-11-02), 15.9k★ | Apache-2.0 | WebGL globe | Terrain, 3D Tiles streaming, Bentley acquired Cesium in Sept 2024; hybrid Cesium + deck.gl pattern for digital twins ([article](https://afterrealism.com/blog/digital-twin-cities-cesiumjs-deck-gl)) | Only for a campus/city digital twin with real 3D data. Cesium ion pricing: insufficient data. |
| **wgpu custom (Rust)** | wgpu v30.0.1 (2026-08-22) | MIT/Apache | native GPU | Total control; you own everything above the GPU | See §6. |
| **Bevy** | v0.20.1 (2026-10-28), 49.7k★ | Apache-2.0/MIT | ECS + wgpu | Game engine; UI/text-input/forms immature relative to the web; pre-1.0 [INFERENCE: version number <1.0] | Wrong tool for a forms-heavy editor. |
| **egui + egui-snarl / egui_graphs** | egui 0.37.0 (2026-10-15); egui-snarl 609★ (pushed 2026-08-26, MIT/Apache); egui_graphs 713★ MIT | permissive | immediate-mode on wgpu | `egui-snarl` gives typed-data node graphs with pins, context menus, scaling ([README](https://github.com/zakarumych/egui-snarl)). Would be a **second UI toolkit** inside `emswin`, which has its own gfx/glyphon layer (ADR 0008) [INFERENCE: styling/token mismatch]. | Best Rust-native shortcut, still ≥10 w for parity with the xyflow editor [INFERENCE]. |

---

## 3. 2D vs 3D: when 3D earns its keep

**What the best tools do (all vendor-reported):**

* **PV\*SOL premium 3D**: up to 5,000 modules in a project, automatic module placement on roofs, shading objects (chimneys, dormers, trees, houses) placed anywhere, mutual shading, shade frequency per PV area and shadow track over day/year ([3D Planning](https://3d-help.valentin-software.com/pvsol/en/html/en/3D-Planung.htm)). The 3D scene exists to compute shading and place modules.
* **Aurora Solar / HelioScope**: LIDAR-based shading (trees, neighbouring buildings), CAD-style layout, automatic array layout, per-module shading analysis; LIDAR coverage is not universal ("LIDAR is not available for this location") ([Aurora LIDAR shading](https://help.aurorasolar.com/hc/en-us/articles/4409331096851-LIDAR-Shading), [HelioScope design](https://helioscope.aurorasolar.com/design-solutions/)).
* **PVsyst**: a 3D "near shadings" scene to build obstructions and PV fields ([PVsyst near shadings](https://www.pvsyst.com/help/project-design/shadings/near-shadings-main-dialog/near-shadings-tutorial.html)).
* **Power-system tools (PowerFactory, ETAP, NEPLAN, SINCAL, PSS/E)**: schematic + geographic only (§1). I found no 3D network view in their feature pages.

**Conclusion: 3D adds decision value for PV geometry and shading only.** For battery sizing, EV charger count, heat-pump capacity and grid-connection limits, the decision inputs are kW/kWh/profiles; geometry is noise. A campus digital twin (CesiumJS/3D Tiles + deck.gl overlays) is valuable when stakeholders need to *see* the campus and you have real 3D data and an owner for keeping it current; the Cesium/deck.gl article itself says "the harder problem is governance … who maintains the twin" ([article](https://afterrealism.com/blog/digital-twin-cities-cesiumjs-deck-gl)). For a TU/e lab EMS the cost/benefit is poor today.

**What you already have:** `building-scene.tsx` (r3f scene of a building with PV array on roof via `planRoofPv`, battery cabinet, EV charger, heat pump, pylon) fed by `SiteAsset[]` (`site-assets.ts`, derived from API `Asset` or boolean flags). Keep it as a **read-only preview**, but feed it from the canonical model rather than from `siteAssetFromApi` + boolean flags (§4).

**When to revisit 3D:** if you need *annual PV yield with shading for a specific roof*, build it as a PV-layout tool (roof polygon + obstructions + horizon/sun-position ray casting, using pvlib-style physics server-side) and display it in the existing r3f scene. [INFERENCE] 4–6 weeks for roof polygon import, module placement and a shading factor; I did not benchmark any library.

---

## 4. Data model: canonical network model, separate views

### 4.1 Current state in the repo (facts)

* Rows: `Environment` (`latitude`, `longitude`, JSON `metadata_`), `Building` (`latitude`, `longitude`, `height_m`, `floor_area_m2`, `connected_to_network`, `lec_id`), `Asset` (`asset_type`, `capacity_kw`, `storage_kwh`, `efficiency`, JSON `metadata_`, `building_id`), `LEC` (`transformer_capacity_kw`, JSONB `topologies`) in `backend/app/models/`. **No `Asset` coordinates, no terminals, no connection table.**
* Front-end "models": (a) `SystemConfig` with booleans `hasPv/hasBess/hasHeatPump/hasBoiler` + `nodeStates` + `nodePositions` (guided mode, `flow-types.ts:5`); (b) the grid canvas, whose state is `metadata.grid_canvas_state` (`types/environment-metadata.ts:130`): `buildingNodePositions`, `nodePositions`, `nodeSizes`, `customEdges`, `deletedEdgeIds`, `deletedNodeIds`, `expandedBuildingId`, `selectedTool`, `annotations`, `grid_scale_meters`, `viewport`, with `layoutVersion` migrations (currently 3). Edges are *derived* (`buildGridCanvasEdges`) and then patched by `customEdges`/`deletedEdgeIds`.
* Undo/redo: snapshot stacks of the whole `SystemConfig` in refs (`use-canvas-history.ts`).
* Already installed: `immer ^11.2.9`, `zustand ^5.0.16`, `zod ^4.6.7`.

Consequence [INFERENCE]: the same fact ("PV at building B1 connects to bus X") is representable in three places; geo and 3D views have nowhere to read it from; the agent (ADR 0007, `ezc-server`) cannot edit "the model" without editing UI state.

### 4.2 Recommended structure

```
SiteModel (canonical, persisted, versioned, no pixels)
  elements:   { id, kind, name, params{...}, carrier-typed terminals[] }
              kinds: grid_connection, transformer, bus (busbar), feeder/cable,
                     building (+ load profile ref), pv, battery, ev_charger, heat_pump,
                     boiler, heat_demand, meter, switch
  connections: { id, from:(elementId,terminalId), to:(elementId,terminalId), carrier, params(length_m, ampacity, ...) }
  terminals:  { id, carrier: electricity|heat|gas, voltage_kv?/level?, direction: in|out|bidir }
  geometry:   OPTIONAL physical facts, not layout: lat/lon, footprint polygon, height, azimuth/tilt, cable route polyline
Views (separate records, layout only; never read by the solver)
  SchematicView { id, elementRefs→{x,y,w,h,rotation,z}, edgeRoutes→points[], collapsed[] }
  PlanView      { elementRefs→{x_m,y_m,rotation}, local ENU origin, scale }    (what the wgpu prototype draws)
  GeoView       { elementRefs→{lat,lon}, routes→LineString }                   (≈ CGMES GL)
  Scene3D       derived: footprint + height + roof planes; no stored layout except overrides
Overlays (ephemeral, per run) { elementId|connectionId → values } : flow, loading, SoC, violations
```

* **Why this shape.** It is what PSS/E (`.sav` ↔ `.sld`), PowerFactory (element in several diagrams), CGMES (EQ vs DL vs GL), Modelica (connections vs graphics annotation) and PyPSA/pandapower (model vs optional x,y/geodata, generic coordinates when missing) already do (§1).
* **Physical geometry is model, layout is view.** Cable length and building lat/lon *are* model facts (they feed losses and cost); where a symbol sits on the schematic is not. This resolves the geo question: geo view edits `geometry`, schematic view edits only layout.
* **Interchange:** keep layout records field-compatible with CGMES DL (`Diagram`, `DiagramObject{rotation,drawingOrder}`, `DiagramObjectPoint{seq,x,y,z}`, glue points) so a CIM export is a mapping, not a redesign. Do not store CIM.
* **Mapping to current Postgres schema [INFERENCE]:** keep `Building/Asset/LEC` rows as the system of record for parameters; add `connection` (or a `site_model` JSONB document with `schema_version`, validated by Pydantic and generated JSON Schema) and `view` documents. Migrate `grid_canvas_state` v3 → views (positions) + connections (customEdges) + tombstones removed. JSON Schema is also the natural bridge to the Rust agent core and TS types (e.g. `schemars` in Rust, `zod`/generated types in TS): [INFERENCE], not evaluated here.

### 4.3 Undo/redo, snapping, validation

* **Undo/redo on the model, not on the view.** Mutations are commands/patches against `SiteModel` (+ `View` layout when it is a layout edit). Use immer patches (`produceWithPatches`, immer 11 already installed) to store inverse patches; coalesce a drag into one entry at drag-stop (your hook already commits on drag end). Exclude pan/zoom/selection from history. `zundo` (zustand middleware, <700 B, MIT, 899★, last push 2026-01-30) is the lighter snapshot alternative ([zundo](https://github.com/charkour/zundo)); snapshots of a model with 100–500 elements are small enough that either works [INFERENCE]; patches win because **agent edits then use the same path and are individually undoable** (important for the approval flow in ADR 0007).
* **Snapping.** Schematic: `snapToGrid` + your alignment guides (already built). Plan view: snap to metric grid and object edges; geo: snap vertices to buildings/other routes. Connection snapping = React Flow's `connectionRadius` (default 20 px) plus terminal-type filter.
* **Validation as one pure function** `validate(model) -> Issue[]` in a shared package, called from: `isValidConnection` (block impossible edges while dragging), the backend (before queueing a run), and the agent tool (explain why an edit was rejected). Rules, taken from what the established tools enforce:
  1. Terminal compatibility: same carrier, compatible direction (Simscape port rules).
  2. Voltage-level compatibility: joins between different voltage levels only through a transformer element (PSS/E voltage colour thresholds imply levels are first-class).
  3. Exactly one reference/grid connection per island (Simscape reference block; ETAP continuity); islands reported (ETAP: de-energized drawn semi-transparent).
  4. Capacity/limit sanity (asset ≤ transformer/feeder rating) as warnings, not blockers.
  5. Required parameters/profile links present (what the Rust prototype calls `readiness`).
* **Auto-layout fallback** for models without view data (pandapower `create_generic_coordinates`, PowerFactory Diagram Layout Tool): ELK (layered, ports, orthogonal) in a worker for schematic; k-neighbourhood/feeder-only sub-views when the model is large (PowerFactory).

---

## 5. What to do with xyflow, geo, and 3D in THIS repo

### 5.1 Keep xyflow for the schematic. Ranked reasons

1. Scale fits: [INFERENCE] sites ≤ ~100 elements, LECs ≤ low hundreds with zone collapsing (`expandedBuildingId` already exists); below the 2–3k node pain threshold reported by Synergy and the 450-node "no issue" statement from the maintainers.
2. Rich React nodes: you render forms, badges, live values and charts inside nodes (15 node components, `properties-panel.tsx`); canvas/WebGL libraries make that expensive.
3. No licence cost, and you own ~7k lines tuned to your design tokens.
4. The real gaps (typed ports, auto layout, symbol set, result overlay, LOD) are additive, not rewrites.

**Trigger to leave xyflow:** a requirement for substation-grade, IEC-60617-symbol SLDs with busbar sections, bays and protection (permit/regulatory deliverable) or >2–3k visible elements. Then evaluate JointJS+ (vendor claims terminals, voltage encoding, culling/LOD; $3,468 list) with a 2-week spike on your real data before committing.

### 5.2 xyflow hardening list (3–4 weeks)

* Typed handles (`handle id = carrier:voltage:direction`) and a single `isValidConnection` prop backed by `validate()`.
* Own SVG symbol set (IEC-style for electrical primitives; pictograms for HP/EV/boiler); do not copy IEC database images.
* Auto layout: ELK in a Web Worker (lazy chunk, ~1.4 MB) behind an "Auto layout" button; dagre for feeder trees.
* LOD via contextual zoom; `onlyRenderVisibleElements` only above a measured threshold (it has overhead).
* Result overlay layer: edge width/colour by loading, flow direction markers, per-node datablocks (PowerFactory/ETAP/PSS-E pattern).
* Remove the `hideAttribution` decision from code review limbo: either subscribe or show attribution.

### 5.3 Geo view (4–6 weeks; do after §4)

* **Stack:** MapLibre GL JS 6.x (BSD-3) + deck.gl 9.3 (MIT) overlay layers (`GeoJsonLayer` for feeders, `IconLayer` for assets, `ArcLayer`/`TripsLayer` for flows), with `react-map-gl`-style React binding (not evaluated). Precedent: PyPSA `explore()` uses deck.gl. It gives 2.5D building extrusion from `Building.height_m` for free, so "3D campus" is incremental, not a separate project.
* **Why not Leaflet:** it is already in `package.json`, so a v1 is cheapest (1.5–2.5 weeks), but it has no vector tiles/3D/WebGL animation and you would rebuild it. If calendar pressure is high, start with react-leaflet and keep the view abstraction (GeoView record) so the renderer can be swapped.
* **Editing scope:** read-only overlay + select/inspect: 2–3 w. Editable (move building, draw/modify feeder polyline with computed `length_m` feeding the model, snap to buildings): +2–3 w; geometry editing needs a draw plugin (not evaluated).
* **Desktop/offline:** tiles need a source. PowerFactory lists provider-specific licence agreements for Google/Esri maps ([PowerFactory features](https://www.digsilent.de/en/network-diagrams-and-graphic-features.html)); for an offline desktop app plan PMTiles/vector-tile extracts (a Hobart digital-twin write-up used PMTiles on object storage: [article](https://afterrealism.com/blog/digital-twin-cities-cesiumjs-deck-gl)). Tile ToS/offline packaging: not researched.

### 5.4 3D view (1 week now; PV layout later)

* Re-wire `building-scene.tsx` from `SiteAsset[]` (booleans/API assets) to `SiteModel` elements: 1 week. Read-only; selection syncs with the other views via element id.
* PV roof/shading tool: only on explicit product need (see §3), 4–6 weeks [INFERENCE].
* CesiumJS campus twin: not now (6–10 weeks [INFERENCE] plus data and maintenance).

---

## 6. The wgpu 2D prototype (`desktop/emswin/src/plan/`)

**Facts:** two files, 1,082 lines: `plan/mod.rs` (722; `Kind` enum Building/Pv/Battery/EvCharger/HeatPump/Grid, `Asset`, `Env`, cell-grid occupancy `is_free/free_cell`, drag/undo, `Job` queue, "readiness") and `plan/site.rs` (360; `Camera` with pan/zoom/`ground()`, triangle `Mesh`, flat top-down cards and cables from the grid connection). State is example data in memory; nothing saved; jobs are never executed (`mod.rs` header; `desktop/README.md:113`). ADR 0008 (untracked draft) says pages move to native "only when a native implementation is measurably better" and that the window "has no layout engine or CSS".

**Assessment against the owner's direction (Rust core, JS view layer):**

| | Keep wgpu canvas | Webview canvas (xyflow + geo) |
|---|---|---|
| Text editing, forms, inspector, a11y | Must build; ADR notes no layout engine/CSS | Free |
| Typed ports, edge routing, marquee, minimap | Must build | xyflow/ELK |
| Perf headroom (10k+ elements, animated flows) | Yes | WebGL (deck.gl/PixiJS) first, native only after that [INFERENCE] |
| Same code in web product | No (two editors to maintain) | Yes (ADR 0008: "one backend and one frontend") |
| Known integration risk | Child `WKWebView` always paints above the wgpu layer (ADR 0008) | Slot sizing/auth cookie (ADR 0008) |
| Measured advantage | None recorded | n/a |

**Recommendation:** (1) **Freeze `site.rs` rendering** (do not extend); (2) **extract the UI-free parts** (entity kinds, occupancy/collision, undo stack, readiness rules, job state) into a Rust `site-model` crate with serde + JSON Schema, which becomes the Rust-side implementation of `SiteModel` and `validate()` that the Rust agent core engine can use (same test vectors as the TS/Python implementation); (3) keep the wgpu path only for the chat shell it already serves. Revisit a native canvas only with a measured webview failure (frame time on a real 500-node LEC in the child WKWebView; insufficient data today). Effort: crate extraction 1–2 weeks; a full native editor at xyflow parity [INFERENCE] 16–24 weeks (text input, ports, routing, selection, a11y, theming), or ≥10 weeks with `egui-snarl` plus token-matching [INFERENCE].

---

## 7. Plan and effort (calendar weeks, one senior engineer; estimates are [INFERENCE] scaled from repo size: 26 xyflow files, ~7k lines energy-system, 3 persistence paths)

| # | Work | Depends on | Weeks | Notes |
|---|---|---|---|---|
| A | **`SiteModel` + `View` separation**: Pydantic/JSON-Schema model, typed terminals, `connections`, geometry; migrate `grid_canvas_state` v3 and `SystemConfig`; immer-patch history; `validate()` shared | – | **5–6** | Breakdown: schema+API 1.5, migration of both canvas modes 1.5–2, patch history 1, validation+tests 1, agent tool surface 0.5–1 |
| B | xyflow hardening (typed handles, ELK worker layout, own symbol set, LOD, result overlay) | A (partial) | **3–4** | Can start in parallel on layout/symbols |
| C | Geo view (MapLibre + deck.gl): read-only + overlay | A | **2–3** | Leaflet v1 alternative: 1.5–2.5 |
| C2 | Geo editing (move buildings, draw feeders with lengths, snapping) | C | **+2–3** | Feeds `length_m` into model |
| D | 3D preview driven by the model | A | **1** | Existing r3f scene |
| E | Rust `site-model` crate extraction + shared test vectors | A (schema) | **1–2** | Aligns with Rust agent core |
| F | (Optional) PV roof layout/shading tool | D | 4–6 | Only on product need |
| G | (Optional, not recommended) JointJS+/GoJS migration | – | 8–12 | + $3.5–7k licence |
| H | (Optional, not recommended) native wgpu editor | – | 16–24 | no measured benefit |

Recommended sequence: **A → (B ∥ E) → C → D → C2**. Total recommended scope A–E ≈ **12–17 weeks** for one engineer; two engineers can compress to ~8–10 calendar weeks since B/E/C partially parallelise after A's schema lands.

---

## 8. Risks and open points

* **Migration risk (A):** `grid_canvas_state` has live user data and `layoutVersion` 3; needs a forward-only migrator with fixtures from real environments and a read-compat window.
* **Model scope creep:** do not model protection, bays, switchgear in v1; add a `switch` element and `bus` only. SLD-grade detail is the trigger for G.
* **xyflow in child `WKWebView` (desktop):** performance and input latency unmeasured; insufficient data. Measure with a synthetic 500-node environment before the desktop slot spike closes.
* **Map data/licensing:** tile sources, offline packs, geocoding terms: not researched. PowerFactory notes extra licence agreements for Google/Esri.
* **Vendor-sourced claims** (JointJS energy page, Elia story, ETAP, NEPLAN, SINCAL, PV*SOL, Aurora, HelioScope) are marketing copy; none was verified by a trial.
* **Benchmarks** (Synergy Codes) are from a company selling competing products; treat as directional.
* **IEC 60617** and **IEC 61970-453** are paid standards; I read abstracts/database terms only, not the full documents.
* **React Flow attribution** is currently hidden without a subscription (maintainers' stated expectation).
* **egui/Bevy integration cost** with the existing `gfx`/glyphon layer is [INFERENCE]; I did not build a spike.

---

## 9. Sources

* https://www.digsilent.de/en/paper-reader-pf-en/network-model-diagrams-in-powerfactory.html — PowerFactory schematic/geographic/block diagrams, layout tool, colouring.
* https://www.digsilent.de/en/network-diagrams-and-graphic-features.html — PowerFactory diagram features, map providers, templates.
* https://etap.com/solutions/intelligent-single-line-diagram — ETAP iSLD: auto-build, themes, datablocks, continuity, GIS sync (vendor).
* https://www.engr.colostate.edu/ECE461/labs/lab2_1LineDiagram.pdf — PSS/E Slider (.sld) bound to .sav, grow N levels, voltage colours.
* https://www.pscad.com/software/pscad/v5-features — PSCAD PRSIM import with location data (vendor).
* https://neplan.ch/description/geographical-data-and-maps/ — NEPLAN GIS import, WMS, KML (vendor).
* https://assets.new.siemens.com/siemens/assets/api/uuid:aa3817b6-d53e-4603-9748-9960594f0dd9/pss-sincal-platform-21-0-technical-description.pdf — SINCAL electrical + pipe networks, GIS/CIM interfaces (vendor).
* https://www.mathworks.com/help/simscape-electrical/ug/essential-electrical-modeling-techniques.html — Simscape Electrical port-type rules, reference/solver blocks.
* https://mbe.modelica.university/components/connectors/annotations/ — Modelica Icon/Diagram graphical annotations.
* https://openmodelica.org/doc/OpenModelicaUsersGuide/latest/omedit.html — OMEdit user guide (search hit; not read in detail).
* https://support.ul-renewables.com/homer-manual-pro/design.html — HOMER Pro Design page (schematic + forms).
* https://xpert.energyexemplar.com/2-system-topology — PLEXOS topology course outline.
* https://pandapower.readthedocs.io/en/latest/plotting.html and https://pandapower.readthedocs.io/en/stable/plotting/matplotlib/generic.html — pandapower plotting, generic coordinates.
* https://docs.pypsa.org/latest/user-guide/plotting/explore/ — PyPSA `n.explore()` (pydeck/deck.gl).
* https://github.com/rte-france/Grid2Op/blob/dev_multiagent/docs/plot.rst, https://grid2op.readthedocs.io/en/stable/grid_graph.html, https://github.com/Grid2op/grid2op/blob/master/grid2op/PlotGrid/BasePlot.py — Grid2Op plotting, layout dict, physical graph.
* https://webstore.iec.ch/en/publication/6213 — IEC 61970-453 Diagram layout profile (abstract, price).
* https://github.com/powsybl/powsybl-core/blob/main/docs/grid_exchange_formats/cgmes/index.md — CGMES profiles incl. DL and GL.
* https://github.com/powsybl/powsybl-diagram — PowSyBl SLD/NAD, layout modes incl. CGMES DL.
* https://github.com/SOPTIM/CIMDiagramLayoutEditor — CGMES DL classes and web editor (PoC).
* https://library.iec.ch/iec60617 — IEC 60617 database scope, subscription, copyright terms.
* https://deskely.com/resources/sld-symbols/iec-60617, https://github.com/powston/electrical-symbols — third-party symbol sets (licences unverified).
* https://github.com/xyflow/xyflow — xyflow repo (MIT, 39.0k★, releases via `gh api`: @xyflow/react 12.12.1, 2026-11-02).
* https://reactflow.dev/learn/advanced-use/performance — React Flow performance guidance.
* https://reactflow.dev/api-reference/react-flow — props: snapGrid, isValidConnection, onlyRenderVisibleElements, connectionRadius.
* https://reactflow.dev/examples/interaction/contextual-zoom — contextual zoom (LOD) example.
* https://reactflow.dev/learn/layouting/layouting — dagre/ELK/d3 comparison, libavoid edge routing.
* https://reactflow.dev/pro — React Flow Pro pricing, attribution policy.
* https://github.com/xyflow/xyflow/issues/3044 — maintainers on DOM limits, 450-node stress example.
* https://www.synergycodes.com/blog/large-graph-visualization-in-javascript — node-count ladder, React Flow vs JointJS benchmark (biased).
* https://www.jointjs.com/energy-network-diagrams — JointJS+ energy features (vendor).
* https://www.jointjs.com/success-stories/elia-automates-single-line-diagrams-for-work-permits — Elia SLD generator (vendor).
* https://www.jointjs.com/demos/scada — JointJS SCADA demo (search hit). JointJS+ price banner at https://www.jointjs.com/success-stories/elia-automates-single-line-diagrams-for-work-permits.
* https://gojs.net/latest/pricing — GoJS pricing and built-ins.
* https://kb.yworks.com/article/27/How-much-does-a-yFiles-license-cost — yFiles pricing pointer (no figure).
* https://tldraw.dev/pricing and https://github.com/tldraw/tldraw/blob/main/LICENSE.md — tldraw production licence terms.
* https://maxgraph.github.io/maxGraph/ — maxGraph project (v0.25.1 via `gh api`).
* https://github.com/zakarumych/egui-snarl — egui node-graph crate.
* https://github.com/charkour/zundo — undo/redo middleware for zustand.
* https://3d-help.valentin-software.com/pvsol/en/html/en/3D-Planung.htm — PV*SOL 3D planning (vendor).
* https://help.aurorasolar.com/hc/en-us/articles/4409331096851-LIDAR-Shading and https://helioscope.aurorasolar.com/design-solutions/ — Aurora/HelioScope LIDAR shading and layout (vendor).
* https://www.pvsyst.com/help/project-design/shadings/near-shadings-main-dialog/near-shadings-tutorial.html — PVsyst near shadings (search hit).
* https://afterrealism.com/blog/digital-twin-cities-cesiumjs-deck-gl — Cesium + deck.gl digital twins, Bentley acquisition, PMTiles example.
* Repo files: `frontend/package.json`, `frontend/components/energy-system/*`, `frontend/types/environment-metadata.ts`, `frontend/lib/environment-metadata.ts`, `frontend/app/(dashboard)/environments/[id]/hooks/use-canvas-history.ts`, `frontend/components/building-panel/{building-scene,site-assets}.ts(x)`, `backend/app/models/{environment,asset,building,lec}.py`, `desktop/emswin/src/plan/{mod,site}.rs`, `desktop/README.md:113`, `docs/adr/0008-desktop-app-native-daemon-hybrid-window.md`.
