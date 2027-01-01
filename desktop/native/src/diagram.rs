//! An environment's network diagram: read from what the API keeps, shown on a [`BoardModel`],
//! and written back in the form the web editor reads.
//!
//! The standard network (grid, buses, a transformer for each zone, a tap for each building) is
//! laid out from the buildings, as `frontend/components/energy-system/flow-builders.ts` does.
//! `grid_canvas_state` holds only what the person changed of it. What this file does not know of
//! that object it leaves as it was.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value, json};
use weft::Point;
use weft_kit::{
    BoardItem, BoardModel, BoardPort, BoardTool, BoardWire, CanvasBox, JoinRule, PortFlow,
    PortSide, WireEnd, WireLook,
};

use crate::api::{Asset, Building};

/// Positions saved under another version are of another layout, and are not read.
const LAYOUT_VERSION: u64 = 3;
const DEFAULT_GRID_SCALE_METERS: f64 = 10.0;

const BUILDING_SPACING: f32 = 120.0;
const BUILDING_WIDTH: f32 = 80.0;
const ZONE_PADDING: f32 = 60.0;
const ZONE_GAP: f32 = 100.0;
const GRID_SIZE: f32 = 63.0;
const BUS_HEIGHT: f32 = 6.0;
const TRANSFORMER: (f32, f32) = (48.0, 89.0);
const TAP: f32 = 16.0;
const MV_BUS_Y: f32 = 110.0;
const TRANSFORMER_Y: f32 = 220.0;
const LV_BUS_Y: f32 = 380.0;
const TAP_Y: f32 = LV_BUS_Y + 16.0;
const BUILDING_Y: f32 = 530.0;

const CUSTOM_TRANSFORMER: &str = "transformer-custom-";
const BUS_HANDLES: [&str; 3] = ["bottom-left", "bottom-center", "bottom-right"];
const ZONES: [(&str, &[&str]); 3] = [
    ("Residential", &["resid", "house", "apart", "home", "dwell", "flat"]),
    ("Industrial", &["indust", "office", "warehou", "factor", "logistic", "manufactur"]),
    ("Commercial", &["commer", "retail", "shop", "store", "hotel", "restaur"]),
];

/// What is drawn for an item.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Symbol {
    Grid,
    Bus,
    Transformer,
    Tap,
    Building,
}

pub struct Part {
    pub symbol: Symbol,
    pub label: String,
    pub badges: Vec<&'static str>,
}

/// Why an edit was taken back.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    /// It can not be, and this says so.
    Said(&'static str),
    /// It deletes this building, which is not the diagram's to do.
    Building(i64),
}

const COPY: &str = "Parts of the network can't be duplicated.";
const REMOVE: &str =
    "The standard network can't be removed, and buildings are deleted one at a time.";
const BEND: &str = "Standard lines can't be bent. Lines you draw yourself can.";

/// The id of the building that this item is.
pub fn building_of(item: &str) -> Option<i64> {
    item.strip_prefix("building-")?.parse().ok()
}

pub struct Diagram {
    pub board: BoardModel,
    pub parts: HashMap<String, Part>,
    /// `grid_canvas_state` as it was read; what is written is this with the edits made to it.
    source: Map<String, Value>,
    /// Where each item was when it was read.
    placed: HashMap<String, CanvasBox>,
    /// The lines the person drew, as the API has them, by their ids. One that was taken off the
    /// board stays here: an undo may bring it back.
    drawn: HashMap<String, Value>,
    /// The standard lines this network has, on the board or not.
    standard: HashSet<String>,
    buildings: Vec<Building>,
    /// The lines drawn since this was read. Only they connect buildings: the API has the word on
    /// what a line it already had did.
    fresh: HashSet<String>,
    /// The buildings that were off the network when this was read, and whether the API was told
    /// of one that it is on.
    off_grid: HashMap<i64, bool>,
}

struct Zone<'a> {
    index: usize,
    buildings: Vec<&'a Building>,
    x: f32,
    width: f32,
}

fn zone_of(building: &Building) -> usize {
    let kind = building.building_type.to_lowercase();
    ZONES
        .iter()
        .position(|(_, words)| words.iter().any(|w| kind.contains(w)))
        .unwrap_or(building.id.rem_euclid(ZONES.len() as i64) as usize)
}

fn zones(buildings: &[Building]) -> (Vec<Zone<'_>>, f32) {
    let mut zones = Vec::new();
    let mut x = 0.0;
    for index in 0..ZONES.len() {
        let of: Vec<_> = buildings.iter().filter(|b| zone_of(b) == index).collect();
        if of.is_empty() {
            continue;
        }
        let width = (of.len() - 1) as f32 * BUILDING_SPACING + BUILDING_WIDTH + 2.0 * ZONE_PADDING;
        zones.push(Zone { index, buildings: of, x, width });
        x += width + ZONE_GAP;
    }
    let total = if zones.is_empty() { 520.0 } else { x - ZONE_GAP };
    (zones, total)
}

fn badge(asset_type: &str) -> Option<&'static str> {
    Some(match asset_type {
        "SOLAR_PV" => "PV",
        "BATTERY" => "BESS",
        "HEAT_PUMP" => "HP",
        "BOILER" => "Boiler",
        "EV_CHARGER" => "EV",
        _ => return None,
    })
}

fn ports(symbol: Symbol) -> Vec<BoardPort> {
    let input = |id: &str, side| BoardPort::new(id, side).flow(PortFlow::In);
    let output = |id: &str, side| BoardPort::new(id, side).flow(PortFlow::Out);
    match symbol {
        Symbol::Grid => vec![output("elec-out", PortSide::Bottom)],
        Symbol::Bus => [("left", 0.2), ("center", 0.5), ("right", 0.8)]
            .into_iter()
            .flat_map(|(name, at)| {
                [
                    input(&format!("top-{name}"), PortSide::Top).at(at).slides(),
                    output(&format!("bottom-{name}"), PortSide::Bottom).at(at).slides(),
                ]
            })
            .collect(),
        Symbol::Transformer | Symbol::Tap => {
            vec![input("top", PortSide::Top), output("bottom", PortSide::Bottom)]
        }
        Symbol::Building => vec![
            input("top", PortSide::Top),
            output("bottom", PortSide::Bottom),
            input("left", PortSide::Left),
            output("right", PortSide::Right),
        ],
    }
}

/// How tall a building is drawn: its tile, its badges and its name.
fn building_height(badges: usize, name: &str) -> f32 {
    let lines = if name.chars().count() > 16 { 2.0 } else { 1.0 };
    42.0 + badges as f32 * 28.0 + 6.0 + lines * 18.0
}

fn standard_look() -> WireLook {
    WireLook { width: 2.0, corner: 0.0, ..WireLook::default() }
}

fn wire(id: String, from: (&str, &str), to: (&str, &str)) -> BoardWire {
    BoardWire {
        look: standard_look(),
        ..BoardWire::new(id, WireEnd::new(from.0, from.1), WireEnd::new(to.0, to.1))
    }
}

/// The lines every network of these buildings has.
fn standard_wires(buildings: &[Building]) -> Vec<BoardWire> {
    let mut wires = vec![wire(
        "e-gridSource-mvBus".into(),
        ("gridSource", "elec-out"),
        ("mvBus", "top-center"),
    )];
    for zone in zones(buildings).0 {
        let z = zone.index;
        let (transformer, bus) = (format!("transformer-{z}"), format!("lvBus-{z}"));
        wires.push(wire(
            format!("e-mvBus-tx-{z}"),
            ("mvBus", BUS_HANDLES[z]),
            (&transformer, "top"),
        ));
        if !zone.buildings.iter().any(|b| b.connected_to_network) {
            continue;
        }
        wires.push(wire(format!("e-tx-lvBus-{z}"), (&transformer, "bottom"), (&bus, "top-center")));
        for (i, b) in zone.buildings.iter().enumerate() {
            if !b.connected_to_network {
                continue;
            }
            let (tap, building) = (format!("tap-{}", b.id), format!("building-{}", b.id));
            wires.push(wire(
                format!("e-lv-tap-{}", b.id),
                (&bus, BUS_HANDLES[i.min(2)]),
                (&tap, "top"),
            ));
            wires.push(wire(format!("e-tap-bldg-{}", b.id), (&tap, "bottom"), (&building, "top")));
        }
    }
    wires
}

fn point(v: &Value) -> Option<Point> {
    Some(Point::new(v["x"].as_f64()? as f32, v["y"].as_f64()? as f32))
}

fn strings(v: Option<&Value>) -> Vec<String> {
    let list = v.and_then(Value::as_array).into_iter().flatten();
    list.filter_map(|s| s.as_str().map(String::from)).collect()
}

/// `v` to a hundredth of a unit: finer than anyone can place a thing.
fn number(v: f32) -> Value {
    json!((f64::from(v) * 100.0).round() / 100.0)
}

fn position(x: f32, y: f32) -> Value {
    json!({ "x": number(x), "y": number(y) })
}

fn differs(a: f32, b: f32) -> bool {
    (a - b).abs() > 0.01
}

/// The object under `key`, made when there is none.
fn object<'a>(of: &'a mut Map<String, Value>, key: &str) -> &'a mut Map<String, Value> {
    let v = of.entry(key).or_insert_with(|| json!({}));
    if !v.is_object() {
        *v = json!({});
    }
    v.as_object_mut().expect("it was made an object")
}

pub fn distance_words(meters: f64) -> String {
    if meters.round() < 1000.0 {
        format!("{:.0}m", meters.round())
    } else {
        format!("{:.2}km", meters / 1000.0)
    }
}

/// A line the person drew. `None` when it has not what the web editor asks of one.
fn drawn_wire(edge: &Value) -> Option<BoardWire> {
    let word = |key| edge[key].as_str().filter(|s| !s.trim().is_empty());
    let mut w = wire(
        word("id")?.into(),
        (word("source")?, word("sourceHandle")?),
        (word("target")?, word("targetHandle")?),
    );
    w.bends = edge["waypoints"].as_array().into_iter().flatten().filter_map(point).collect();
    w.label = edge["label"]
        .as_str()
        .filter(|l| !l.is_empty())
        .map(String::from)
        .or_else(|| edge["distance_meters"].as_f64().filter(|m| *m > 0.0).map(distance_words));
    w.look.dash = match edge["cable_type"].as_str() {
        Some("underground") => vec![6.0, 4.0],
        Some("submarine") => vec![2.0, 6.0],
        _ => Vec::new(),
    };
    Some(w)
}

/// Takes a building out of a `grid_canvas_state`: where it was, and the lines drawn to it.
fn forget(state: &mut Value, building: i64) {
    let (item, tap) = (format!("building-{building}"), format!("tap-{building}"));
    for places in ["nodePositions", "buildingNodePositions"] {
        if let Some(places) = state.get_mut(places).and_then(Value::as_object_mut) {
            places.retain(|id, _| *id != item && *id != tap && *id != building.to_string());
        }
    }
    if let Some(lines) = state.get_mut("customEdges").and_then(Value::as_array_mut) {
        lines.retain(|line| {
            [&line["source"], &line["target"]].iter().all(|end| **end != item && **end != tap)
        });
    }
}

/// Two items are joined at most once, whichever way round.
fn may_join(board: &BoardModel, from: &WireEnd, to: &WireEnd) -> bool {
    from.item != to.item
        && !board.wires.iter().any(|w| {
            (w.from.item == from.item && w.to.item == to.item)
                || (w.from.item == to.item && w.to.item == from.item)
        })
}

impl Diagram {
    /// Reads the diagram of an environment with these buildings and assets. `state` is its
    /// `metadata.grid_canvas_state`, which one that was never edited has not.
    pub fn read(state: Option<&Value>, buildings: Vec<Building>, assets: &[Asset]) -> Diagram {
        let mut source = state.and_then(Value::as_object).cloned().unwrap_or_default();
        if source.get("layoutVersion").and_then(Value::as_u64) != Some(LAYOUT_VERSION) {
            for old in [
                "buildingNodePositions",
                "nodePositions",
                "nodeSizes",
                "customEdges",
                "deletedEdgeIds",
                "deletedNodeIds",
            ] {
                source.remove(old);
            }
            source.insert("layoutVersion".into(), LAYOUT_VERSION.into());
        }
        source.entry("version").or_insert_with(|| 1.into());

        let saved = |id: &str| point(&source.get("nodePositions")?[id]);
        let saved_building = |b: &Building, id: &str| {
            let of = source.get("buildingNodePositions")?;
            point(&of[id]).or_else(|| point(&of[b.id.to_string()]))
        };
        let width = |id: &str| {
            let w = source.get("nodeSizes")?[id]["width"].as_f64()?;
            (w > 0.0).then_some(w as f32)
        };

        let mut items = Vec::new();
        let mut parts = HashMap::new();
        let mut put = |id: String, symbol, label: String, at: Point, size: (f32, f32), badges| {
            // A bus is thinner than `CanvasBox::new` allows.
            let frame = CanvasBox { x: at.x, y: at.y, w: size.0, h: size.1, rotation_deg: 0.0 };
            items.push(
                BoardItem::new(&id, &label, frame)
                    .ports(ports(symbol))
                    .resizes(symbol == Symbol::Bus, false),
            );
            parts.insert(id, Part { symbol, label, badges });
        };

        let (zones_of, total) = zones(&buildings);
        put(
            "gridSource".into(),
            Symbol::Grid,
            "Grid source".into(),
            saved("gridSource").unwrap_or(Point::new((total - GRID_SIZE) / 2.0, 0.0)),
            (GRID_SIZE, GRID_SIZE),
            Vec::new(),
        );
        put(
            "mvBus".into(),
            Symbol::Bus,
            "MV bus".into(),
            saved("mvBus").unwrap_or(Point::new(0.0, MV_BUS_Y)),
            (width("mvBus").unwrap_or(total), BUS_HEIGHT),
            Vec::new(),
        );
        for zone in &zones_of {
            let id = format!("transformer-{}", zone.index);
            let feed = zone.x + ZONE_PADDING + BUILDING_WIDTH / 2.0;
            let at = saved(&id).unwrap_or(Point::new(feed - TRANSFORMER.0 / 2.0, TRANSFORMER_Y));
            let label = format!("{} transformer", ZONES[zone.index].0);
            put(id, Symbol::Transformer, label, at, TRANSFORMER, Vec::new());
        }
        for zone in &zones_of {
            let id = format!("lvBus-{}", zone.index);
            let at = saved(&id).unwrap_or(Point::new(zone.x, LV_BUS_Y));
            let size = (width(&id).unwrap_or(zone.width), BUS_HEIGHT);
            let label = format!("{} LV bus", ZONES[zone.index].0);
            put(id, Symbol::Bus, label, at, size, Vec::new());
        }
        let positions = source.get("nodePositions").and_then(Value::as_object);
        for (id, at) in positions.into_iter().flatten() {
            if id.starts_with(CUSTOM_TRANSFORMER)
                && let Some(at) = point(at)
            {
                let label = "Transformer".into();
                put(id.clone(), Symbol::Transformer, label, at, TRANSFORMER, Vec::new());
            }
        }
        let hidden = strings(source.get("deletedNodeIds"));
        for zone in &zones_of {
            for (i, b) in zone.buildings.iter().enumerate() {
                let (tap, id) = (format!("tap-{}", b.id), format!("building-{}", b.id));
                if hidden.contains(&tap) || hidden.contains(&id) {
                    continue;
                }
                let x = zone.x + ZONE_PADDING + i as f32 * BUILDING_SPACING;
                let at = saved(&tap).unwrap_or(Point::new(x + (BUILDING_WIDTH - TAP) / 2.0, TAP_Y));
                put(tap, Symbol::Tap, format!("{} tap", b.name), at, (TAP, TAP), Vec::new());
                let badges: Vec<_> = assets
                    .iter()
                    .filter(|a| a.building_id == Some(b.id))
                    .filter_map(|a| badge(&a.asset_type))
                    .collect();
                let at = saved(&id)
                    .or_else(|| saved_building(b, &id))
                    .unwrap_or(Point::new(x, BUILDING_Y));
                let size = (BUILDING_WIDTH, building_height(badges.len(), &b.name));
                put(id, Symbol::Building, b.name.clone(), at, size, badges);
            }
        }

        let deleted = strings(source.get("deletedEdgeIds"));
        let mut wires = standard_wires(&buildings);
        let standard: HashSet<String> = wires.iter().map(|w| w.id.clone()).collect();
        let mut drawn = HashMap::new();
        for edge in source.get("customEdges").and_then(Value::as_array).into_iter().flatten() {
            if let Some(w) = drawn_wire(edge)
                && !standard.contains(&w.id)
                && !drawn.contains_key(&w.id)
            {
                drawn.insert(w.id.clone(), edge.clone());
                wires.push(w);
            }
        }
        wires.retain(|w| !deleted.contains(&w.id));

        let placed = items.iter().map(|i| (i.id.clone(), i.frame)).collect();
        let off_grid =
            buildings.iter().filter(|b| !b.connected_to_network).map(|b| (b.id, false)).collect();
        let mut board = BoardModel::wired(items, wires);
        board.new_wires = standard_look();
        board.may_join = JoinRule(may_join);
        board.tool = BoardTool::Select;
        board.view.min_zoom = 0.1;
        board.view.max_zoom = 1.8;
        Diagram {
            board,
            parts,
            source,
            placed,
            drawn,
            standard,
            buildings,
            fresh: HashSet::new(),
            off_grid,
        }
    }

    /// This diagram with the buildings and the assets as they are now, laid out anew as when it
    /// is opened with them. Of a building that is gone nothing is kept. Edits stay, but can no longer be undone, and connections the API was
    /// not told of are lost: it is to be saved first. Which buildings are on the network the
    /// diagram knows best.
    pub fn with(&self, mut buildings: Vec<Building>, assets: &[Asset]) -> Diagram {
        for b in &mut buildings {
            if let Some(known) = self.buildings.iter().find(|k| k.id == b.id) {
                b.connected_to_network = known.connected_to_network;
            }
        }
        let mut state = self.write();
        for gone in self.buildings.iter().filter(|b| buildings.iter().all(|now| now.id != b.id)) {
            forget(&mut state, gone.id);
        }
        let mut next = Diagram::read(Some(&state), buildings, assets);
        next.board.view = self.board.view;
        next.board.selection = self.board.selection.clone();
        next
    }

    /// To be called after the person changed the board: takes back what the API cannot keep, and
    /// gives a line that was drawn its id and its length.
    pub fn settle(&mut self) -> Result<(), Refusal> {
        if let Some(why) = self.refusal() {
            self.board.undo();
            self.board.selection.retain(|id| self.parts.contains_key(id));
            return Err(why);
        }
        self.name_new_wire();
        self.connect_buildings();
        Ok(())
    }

    fn name_new_wire(&mut self) {
        let new = |w: &BoardWire| !self.standard.contains(&w.id) && !self.drawn.contains_key(&w.id);
        // An undo or a redo brings a standard line back before it is known again.
        let Some(i) = self.board.wires.iter().position(|w| new(w) && !w.id.starts_with("e-"))
        else {
            return;
        };
        let corner = |end: &WireEnd| {
            let item = self.board.items.iter().find(|i| i.id == end.item)?;
            Some((f64::from(item.frame.x), f64::from(item.frame.y)))
        };
        let w = &self.board.wires[i];
        let (from, to) = (w.from.clone(), w.to.clone());
        let id = format!("custom-{}-{}-{}-{}", from.item, from.port, to.item, to.port);
        let mut edge = json!({
            "id": id,
            "source": from.item,
            "sourceHandle": from.port,
            "target": to.item,
            "targetHandle": to.port,
        });
        if let (Some(a), Some(b)) = (corner(&from), corner(&to)) {
            let scale = self.source.get("grid_scale_meters").and_then(Value::as_f64);
            let scale = scale.filter(|s| *s > 0.0).unwrap_or(DEFAULT_GRID_SCALE_METERS);
            edge["distance_meters"] = json!((a.0 - b.0).hypot(a.1 - b.1) * scale);
        }
        let named = drawn_wire(&edge).expect("the edge has all its words");
        if self.board.wire.as_ref() == Some(&w.id) {
            self.board.wire = Some(id.clone());
        }
        self.board.wires[i] = named;
        self.fresh.insert(id.clone());
        self.drawn.insert(id, edge);
    }

    fn refusal(&self) -> Option<Refusal> {
        let here: HashSet<&str> = self.board.items.iter().map(|i| i.id.as_str()).collect();
        if here.iter().any(|id| !self.parts.contains_key(*id)) {
            return Some(Refusal::Said(COPY));
        }
        let gone =
            |id: &&String| !id.starts_with(CUSTOM_TRANSFORMER) && !here.contains(id.as_str());
        let mut gone = self.parts.keys().filter(gone);
        if let Some(first) = gone.next() {
            let one = building_of(first).filter(|_| gone.next().is_none());
            return Some(one.map_or(Refusal::Said(REMOVE), Refusal::Building));
        }
        let bent = |w: &BoardWire| !w.bends.is_empty() && self.standard.contains(&w.id);
        self.board.wires.iter().any(bent).then_some(Refusal::Said(BEND))
    }

    /// A new line to a building off the network connects it, as in the web editor: it then has
    /// the standard lines too. It stays connected when that line is deleted, and does not when
    /// the line is undone, which takes the standard ones with it.
    fn connect_buildings(&mut self) {
        let mut changed = false;
        for b in self.buildings.iter_mut().filter(|b| self.off_grid.contains_key(&b.id)) {
            let (item, feeder) = (format!("building-{}", b.id), format!("e-lv-tap-{}", b.id));
            let on = self.board.wires.iter().any(|w| {
                w.id == feeder
                    || (self.fresh.contains(&w.id) && (w.from.item == item || w.to.item == item))
            });
            changed |= on != b.connected_to_network;
            b.connected_to_network = on;
        }
        if !changed {
            return;
        }
        let now = standard_wires(&self.buildings);
        let ids: HashSet<String> = now.iter().map(|w| w.id.clone()).collect();
        self.board.wires.retain(|w| self.drawn.contains_key(&w.id) || ids.contains(&w.id));
        for w in now {
            if !self.standard.contains(&w.id) && !self.board.wires.iter().any(|o| o.id == w.id) {
                self.board.wires.push(w);
            }
        }
        self.standard = ids;
    }

    /// The buildings whose connection the API has to be told of, and what it is now.
    pub fn connections(&self) -> Vec<(i64, bool)> {
        let of = |b: &Building| {
            let told = *self.off_grid.get(&b.id)?;
            (told != b.connected_to_network).then_some((b.id, b.connected_to_network))
        };
        self.buildings.iter().filter_map(of).collect()
    }

    /// The API knows of these.
    pub fn told(&mut self, connections: &[(i64, bool)]) {
        self.off_grid.extend(connections.iter().copied());
    }

    /// Whether the chosen wire is one the person drew.
    pub fn chose_drawn(&self) -> bool {
        self.board.wire.as_ref().is_some_and(|id| self.drawn.contains_key(id))
    }

    /// Whether what is chosen can be deleted here.
    pub fn can_delete(&self) -> bool {
        self.board.wire.is_some()
            || self.board.selection.iter().all(|id| id.starts_with(CUSTOM_TRANSFORMER))
    }

    /// `grid_canvas_state` with the edits in it.
    pub fn write(&self) -> Value {
        let mut out = self.source.clone();

        for item in &self.board.items {
            let was = self.placed[&item.id];
            let f = item.frame;
            if differs(f.x, was.x) || differs(f.y, was.y) {
                let at = position(f.x, f.y);
                if let Some(id) = item.id.strip_prefix("building-") {
                    object(&mut out, "buildingNodePositions").insert(id.into(), at.clone());
                }
                object(&mut out, "nodePositions").insert(item.id.clone(), at);
            }
            if differs(f.w, was.w) {
                let size = object(object(&mut out, "nodeSizes"), &item.id);
                size.insert("width".into(), number(f.w));
                size.entry("height").or_insert_with(|| number(f.h));
            }
        }
        for id in self.parts.keys().filter(|id| id.starts_with(CUSTOM_TRANSFORMER)) {
            if !self.board.items.iter().any(|i| &i.id == id) {
                object(&mut out, "nodePositions").remove(id);
            }
        }

        let here: HashSet<&str> = self.board.wires.iter().map(|w| w.id.as_str()).collect();
        let edges = self.board.wires.iter().filter_map(|w| {
            let mut edge = self.drawn.get(&w.id)?.clone();
            let was: Vec<Point> =
                edge["waypoints"].as_array().into_iter().flatten().filter_map(point).collect();
            if was != w.bends {
                edge["waypoints"] = w.bends.iter().map(|p| position(p.x, p.y)).collect();
            }
            Some(edge)
        });
        let edges: Vec<Value> = edges.collect();
        if !edges.is_empty() || out.contains_key("customEdges") {
            out.insert("customEdges".into(), edges.into());
        }

        let mut deleted = strings(out.get("deletedEdgeIds"));
        deleted.retain(|id| !here.contains(id.as_str()));
        let mut newly: Vec<&String> = self
            .standard
            .iter()
            .filter(|id| !here.contains(id.as_str()) && !deleted.contains(id))
            .collect();
        newly.sort();
        deleted.extend(newly.into_iter().cloned());
        if !deleted.is_empty() || out.contains_key("deletedEdgeIds") {
            out.insert("deletedEdgeIds".into(), deleted.into());
        }
        out.into()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn building(id: i64, kind: &str, connected: bool) -> Building {
        let about = json!({ "id": id, "name": format!("Building {id}"), "building_type": kind,
                            "connected_to_network": connected });
        serde_json::from_value(about).unwrap()
    }

    fn two() -> Vec<Building> {
        vec![building(1, "RESIDENTIAL", true), building(2, "OFFICE", false)]
    }

    fn frame(d: &Diagram, id: &str) -> CanvasBox {
        d.board.items.iter().find(|i| i.id == id).unwrap().frame
    }

    fn wire_ids(d: &Diagram) -> Vec<&str> {
        d.board.wires.iter().map(|w| w.id.as_str()).collect()
    }

    #[test]
    fn an_environment_opened_and_not_edited_is_written_as_it_was() {
        let state = json!({
            "version": 2,
            "layoutVersion": 3,
            "nodePositions": { "building-1": { "x": 10.123456789, "y": 20.5 },
                               "transformer-custom-a": { "x": 1, "y": 2 } },
            "buildingNodePositions": { "1": { "x": 10.123456789, "y": 20.5 } },
            "nodeSizes": { "mvBus": { "width": 700.3333333, "height": 6 } },
            "customEdges": [{ "id": "custom-x", "source": "building-1", "sourceHandle": "bottom",
                "target": "building-2", "targetHandle": "top", "distance_meters": 1234.56789,
                "cable_type": "underground", "voltage_level": 10,
                "waypoints": [{ "x": 5.55555, "y": 6 }] }],
            "deletedEdgeIds": ["e-mvBus-tx-1", "e-of-a-building-that-is-gone"],
            "deletedNodeIds": [],
            "annotations": [{ "id": "n", "text": "kept" }],
            "something_newer": { "a": 1 }
        });
        assert_eq!(Diagram::read(Some(&state), two(), &[]).write(), state);
    }

    #[test]
    fn a_building_that_joins_changes_nothing_of_what_is_kept() {
        let mut d = Diagram::read(None, two(), &[]);
        d.board.items.iter_mut().find(|i| i.id == "building-1").unwrap().frame.y += 40.0;
        d.board.connect(&WireEnd::new("building-1", "right"), &WireEnd::new("building-2", "left"));
        d.settle().unwrap();
        d.told(&[(2, true)]);
        d.board.select("building-3", false);
        let mut now = two();
        now.push(building(3, "RESIDENTIAL", false));
        let next = d.with(now, &[]);
        assert_eq!(next.write(), d.write());
        assert_eq!(next.connections(), []);
        assert_eq!(next.board.selection, ["building-3"]);
        assert_eq!(frame(&next, "building-1").y, 570.0);
        assert_eq!(frame(&next, "building-3").x, 180.0);
        assert!(wire_ids(&next).contains(&"e-lv-tap-2"));
        assert!(!wire_ids(&next).contains(&"e-lv-tap-3"));
    }

    #[test]
    fn a_move_writes_that_item_alone() {
        let mut d = Diagram::read(None, two(), &[]);
        let before = d.write();
        let at = d.board.items.iter().position(|i| i.id == "building-1").unwrap();
        d.board.items[at].frame.x += 40.0;
        d.settle().unwrap();
        let after = d.write();
        assert_eq!(after["nodePositions"], json!({ "building-1": { "x": 100.0, "y": 530.0 } }));
        assert_eq!(after["buildingNodePositions"], json!({ "1": { "x": 100.0, "y": 530.0 } }));
        d.board.items[at].frame.x -= 40.0;
        assert_eq!(d.write(), before);
        let again = Diagram::read(Some(&after), two(), &[]);
        assert_eq!(frame(&again, "building-1").x, 100.0);
    }

    #[test]
    fn positions_of_another_layout_are_not_read() {
        let old = json!({ "layoutVersion": 2, "nodePositions": { "gridSource": { "x": 9, "y": 9 } },
                          "annotations": [1] });
        let d = Diagram::read(Some(&old), two(), &[]);
        assert_eq!(frame(&d, "gridSource").y, 0.0);
        assert_eq!(d.write()["annotations"], json!([1]));
    }

    #[test]
    fn a_line_to_a_building_off_the_grid_connects_it() {
        let mut d = Diagram::read(None, two(), &[]);
        assert!(!wire_ids(&d).contains(&"e-lv-tap-2"));
        let (a, b) = (WireEnd::new("building-1", "right"), WireEnd::new("building-2", "left"));
        assert!(d.board.connect(&a, &b));
        d.settle().unwrap();
        let id = "custom-building-1-right-building-2-left";
        assert_eq!(d.board.wire.as_deref(), Some(id));
        assert_eq!(d.connections(), [(2, true)]);
        for id in ["e-lv-tap-2", "e-tap-bldg-2", "e-tx-lvBus-1"] {
            assert!(wire_ids(&d).contains(&id), "{id}");
        }
        let out = d.write();
        assert_eq!(out["customEdges"][0]["id"], id);
        // 60 and 80 wide zones of one building are 300 apart, at 10 m a unit.
        assert_eq!(out["customEdges"][0]["distance_meters"], 3000.0);
        assert!(out.get("deletedEdgeIds").is_none());
        // The same two are not joined again, whichever way round.
        assert!(
            !d.board
                .connect(&WireEnd::new("building-2", "right"), &WireEnd::new("building-1", "left"))
        );
    }

    #[test]
    fn undoing_a_line_takes_the_connection_it_made_back() {
        let mut d = Diagram::read(None, two(), &[]);
        let before = (d.write(), d.board.wires.clone());
        d.board.connect(&WireEnd::new("building-1", "right"), &WireEnd::new("building-2", "left"));
        d.settle().unwrap();
        let after = (d.write(), d.board.wires.clone());
        d.told(&[(2, true)]);
        assert_eq!(d.connections(), []);

        d.board.undo();
        d.settle().unwrap();
        assert_eq!((d.write(), d.board.wires.clone()), before);
        assert_eq!(d.connections(), [(2, false)]);

        d.board.redo();
        d.settle().unwrap();
        assert_eq!((d.write(), d.board.wires.clone()), after);
        assert_eq!(d.connections(), []);

        // Deleting the line leaves the building on the network.
        d.board.select_wire("custom-building-1-right-building-2-left");
        d.board.delete_selection();
        d.settle().unwrap();
        assert_eq!(d.connections(), []);
        assert!(wire_ids(&d).contains(&"e-lv-tap-2"));
        assert!(d.write().get("deletedEdgeIds").is_none());
    }

    #[test]
    fn an_undone_line_can_be_redone() {
        let mut d = Diagram::read(None, two(), &[]);
        let before = d.write();
        d.board.connect(
            &WireEnd::new("transformer-0", "bottom"),
            &WireEnd::new("lvBus-1", "top-left"),
        );
        d.settle().unwrap();
        d.board.undo();
        d.settle().unwrap();
        assert_eq!(d.write(), before);
        d.board.redo();
        d.settle().unwrap();
        assert_eq!(d.write()["customEdges"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn deleted_lines_are_kept_by_kind() {
        let edge = json!({ "id": "custom-x", "source": "building-1", "sourceHandle": "right",
                           "target": "building-2", "targetHandle": "left" });
        let state = json!({ "version": 1, "layoutVersion": 3, "customEdges": [edge] });
        let mut d = Diagram::read(Some(&state), two(), &[]);
        for id in ["custom-x", "e-tap-bldg-1"] {
            d.board.select_wire(id);
            d.board.delete_selection();
            d.settle().unwrap();
        }
        let out = d.write();
        assert_eq!(out["customEdges"], json!([]));
        assert_eq!(out["deletedEdgeIds"], json!(["e-tap-bldg-1"]));
        assert!(!wire_ids(&Diagram::read(Some(&out), two(), &[])).contains(&"e-tap-bldg-1"));
    }

    #[test]
    fn what_the_api_cannot_keep_is_taken_back() {
        let mut d = Diagram::read(None, two(), &[]);
        let before = (d.board.items.clone(), d.board.wires.clone());

        d.board.select("building-1", false);
        d.board.delete_selection();
        assert_eq!(d.settle(), Err(Refusal::Building(1)));

        d.board.select("building-1", false);
        d.board.select("building-2", true);
        d.board.delete_selection();
        assert_eq!(d.settle(), Err(Refusal::Said(REMOVE)));

        d.board.select("mvBus", false);
        d.board.duplicate_selected();
        assert_eq!(d.settle(), Err(Refusal::Said(COPY)));

        d.board.push_undo();
        d.board.wires[0].bends.push(Point::new(1.0, 1.0));
        assert_eq!(d.settle(), Err(Refusal::Said(BEND)));

        assert_eq!((d.board.items.clone(), d.board.wires.clone()), before);
    }

    #[test]
    fn a_transformer_that_was_added_can_be_removed() {
        let state = json!({ "version": 1, "layoutVersion": 3,
            "nodePositions": { "transformer-custom-a": { "x": 1, "y": 2 } } });
        let mut d = Diagram::read(Some(&state), two(), &[]);
        d.board.select("transformer-custom-a", false);
        d.board.delete_selection();
        d.settle().unwrap();
        assert_eq!(d.write()["nodePositions"], json!({}));
    }

    #[test]
    fn distances_read_as_on_the_web() {
        assert_eq!(distance_words(85.4), "85m");
        assert_eq!(distance_words(999.6), "1.00km");
        assert_eq!(distance_words(1250.0), "1.25km");
    }
}
