//! What a building is and what it has. The panel beside the canvas changes it; what is changed
//! shows at once, and is kept in the order it was made, one request at a time.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value, json};
use weft::prelude::*;
use weft_kit::{NumberEvent, NumberInput, NumberModel, Toast, Tone, snap_and_clamp};

use crate::api::{Api, ApiError, Asset, Building, Dataset};
use crate::app::{App, Editor, Loaded, Screen, place_of};
use crate::editor_screen;
use crate::profiles::{Profile, ProfileKind};
use crate::shapes::LonLat;

/// The types of a building: what the API calls them, and what people do.
pub const TYPES: [(&str, &str); 8] = [
    ("RESIDENTIAL", "Residential"),
    ("OFFICE", "Office"),
    ("SCHOOL", "School"),
    ("RETAIL", "Retail"),
    ("HOTEL", "Hotel"),
    ("WAREHOUSE", "Warehouse"),
    ("PRODUCTION", "Production"),
    ("MIXED", "Mixed use"),
];

/// How people write the efficiency of a kind of asset, which the API has as a share of one.
pub struct Efficiency {
    pub label: &'static str,
    pub unit: &'static str,
    times: f64,
    least: f64,
    most: f64,
}

/// A kind of energy asset.
pub struct Kind {
    pub asset_type: &'static str,
    pub name: &'static str,
    pub power: (&'static str, &'static str),
    pub storage: bool,
    pub efficiency: Option<Efficiency>,
    /// The power, the storage and the efficiency that one is added with, as in the web app.
    starts: (f64, Option<f64>, f64),
}

const COP: Efficiency = Efficiency { label: "COP", unit: "", times: 10.0, least: 1.0, most: 10.0 };
const SHARE: Efficiency =
    Efficiency { label: "Efficiency", unit: "%", times: 100.0, least: 1.0, most: 100.0 };

const fn kind(
    asset_type: &'static str,
    name: &'static str,
    power: (&'static str, &'static str),
    efficiency: Option<Efficiency>,
    starts: (f64, Option<f64>, f64),
) -> Kind {
    Kind { asset_type, name, power, storage: starts.1.is_some(), efficiency, starts }
}

pub const KINDS: [Kind; 7] = [
    kind("SOLAR_PV", "Solar PV", ("Peak power", "kWp"), None, (10.0, None, 0.96)),
    kind("BATTERY", "Battery", ("Power", "kW"), None, (20.0, Some(40.0), 0.95)),
    kind("HEAT_PUMP", "Heat pump", ("Heat output", "kW"), Some(COP), (12.0, None, 0.35)),
    kind("BOILER", "Boiler", ("Heat output", "kW"), Some(SHARE), (20.0, None, 0.9)),
    kind("EV_CHARGER", "EV charger", ("Power", "kW"), None, (11.0, None, 0.92)),
    kind("SOLAR_THERMAL", "Solar thermal", ("Heat output", "kW"), None, (15.0, None, 0.75)),
    kind("CHP", "CHP", ("Power", "kW"), None, (50.0, None, 0.85)),
];

/// An asset of a kind this app does not know.
const OTHER: Kind = kind("", "", ("Power", "kW"), None, (1.0, None, 1.0));

pub fn kind_of(asset: &Asset) -> &'static Kind {
    KINDS.iter().find(|k| k.asset_type == asset.asset_type).unwrap_or(&OTHER)
}

/// What the person types in.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Field {
    Name,
    Address,
    Area,
    Floors,
    Built,
    /// Of the asset with this id.
    Power(i64),
    Storage(i64),
    Efficiency(i64),
}

/// The least and the most the API takes, and how many decimals are kept.
pub struct Limits {
    pub least: f64,
    pub most: f64,
    pub decimals: usize,
}

/// `value` without digits that are not there: `85`, `3.5`.
pub fn plain_number(value: f64) -> String {
    ((value * 100.0).round() / 100.0).to_string()
}

/// The number in what a person typed: `85,5`, `1,200` or `1.200,5`. A mark with three digits after
/// it is between thousands where a field takes those.
pub fn typed_number(words: &str, most: f64) -> Option<f64> {
    const MARKS: [char; 2] = ['.', ','];
    let mut plain: String =
        words.chars().filter(|c| !c.is_whitespace() && !matches!(c, '\'' | '’')).collect();
    if let Some(at) = plain.rfind(MARKS) {
        let (whole, part) = (&plain[..at], &plain[at + 1..]);
        let parts = |mark: char| whole.contains(mark) && plain[at..].starts_with(mark);
        let digits = whole.trim_start_matches('-');
        let thousands = MARKS.into_iter().any(parts)
            || (!whole.contains(MARKS)
                && most >= 1000.0
                && part.len() == 3
                && (1..=3).contains(&digits.len())
                && !digits.starts_with('0'));
        let whole = whole.replace(MARKS, "");
        plain = if thousands { whole + part } else { format!("{whole}.{part}") };
    }
    plain.parse().ok().filter(|n: &f64| n.is_finite())
}

/// Has a field show `model` and change it. By itself it shows `1,000`, and reads that as 1.
pub fn number_of(
    input: NumberInput<App>,
    model: &NumberModel,
    (least, most): (f64, f64),
    decimals: usize,
    of: fn(&mut App) -> &mut NumberModel,
) -> NumberInput<App> {
    let shown = model.draft().map_or_else(|| plain_number(model.value()), Into::into);
    input.range(least, most).decimals(decimals).value(model.value()).draft(Some(&shown)).on_event(
        move |s: &mut App, _, event| {
            let model = of(s);
            let typed = match event {
                NumberEvent::Commit(_) | NumberEvent::Revert => model.draft(),
                _ => None,
            };
            match typed.and_then(|words| typed_number(words, most)) {
                Some(n) => model.set(snap_and_clamp(n, least, most, decimals)),
                None => model.apply(event),
            }
        },
    )
}

/// A text that is being typed, and is not kept yet.
pub struct Draft {
    building: i64,
    field: Field,
    text: String,
}

pub enum Address {
    Asking,
    Known(String),
    Failed,
}

/// The panel of an open environment.
#[derive(Default)]
pub struct Panel {
    /// The list of the buildings is open.
    pub listed: bool,
    /// What the chosen building is can be changed.
    pub settings: bool,
    /// The assets whose sizes can be.
    pub opened: HashSet<i64>,
    draft: Option<Draft>,
    /// The street address of each building that was looked at.
    pub addresses: HashMap<i64, Address>,
    /// The place of each building that an address is being looked up for.
    pub seeking: HashMap<i64, LonLat>,
    /// The profiles of each building that was looked at.
    pub profiles: HashMap<i64, Loaded<Vec<Profile>>>,
    /// How often the profiles of each building were asked for.
    pub reads: HashMap<i64, u64>,
    /// What a profile can be taken from, once that was asked.
    pub datasets: Option<Loaded<Vec<Dataset>>>,
    /// What this profile can be taken from is being looked through.
    pub picking: Option<ProfileKind>,
    /// The profile that the person chooses a file for.
    pub wanted: Option<(i64, ProfileKind)>,
    /// The types of a building are being looked through.
    pub choosing_type: bool,
    /// The kinds of asset that can be added are.
    pub adding: bool,
    /// The asset the person is asked about.
    pub removing: Option<i64>,
}

impl Panel {
    pub fn new(listed: bool) -> Panel {
        Panel { listed, ..Panel::default() }
    }

    pub fn draft(&self, building: i64, field: Field) -> Option<&str> {
        let d = self.draft.as_ref()?;
        (d.building == building && d.field == field).then_some(&d.text)
    }

    /// Whether the address and the profiles of a building are still to be asked for.
    pub fn lacks(&self, building: i64) -> [bool; 2] {
        [!self.addresses.contains_key(&building), !self.profiles.contains_key(&building)]
    }

    /// What was asked with the session that ended is asked again.
    pub fn ask_again(&mut self) {
        self.addresses.retain(|_, a| matches!(a, Address::Known(_)));
        // One may have been saved without an answer.
        self.profiles.clear();
        self.datasets = None;
    }
}

/// Something that is changed here and not kept by the backend yet, with what was there before.
#[derive(Clone)]
pub enum Edit {
    Building { id: i64, changes: Map<String, Value>, before: Building },
    Address { id: i64, address: String, before: String },
    Asset { id: i64, changes: Map<String, Value>, before: Asset },
    Add { environment: i64, building: i64, kind: &'static Kind },
    Remove { at: usize, asset: Asset },
}

impl Edit {
    /// Takes `next` in, when one request can tell of both.
    fn join(&mut self, next: &Edit) -> bool {
        match (self, next) {
            (Edit::Building { id, changes, .. }, Edit::Building { id: of, changes: more, .. })
            | (Edit::Asset { id, changes, .. }, Edit::Asset { id: of, changes: more, .. })
                if id == of =>
            {
                changes.extend(more.clone());
                true
            }
            (Edit::Address { id, address, .. }, Edit::Address { id: of, address: next, .. })
                if id == of =>
            {
                address.clone_from(next);
                true
            }
            _ => false,
        }
    }

    /// Returns the asset that was added, if this adds one.
    fn send(self, api: &Api) -> Result<Option<Asset>, ApiError> {
        match self {
            Edit::Building { id, changes, .. } => api.change_building(id, changes)?,
            Edit::Address { id, address, .. } => api.set_address(id, &address)?,
            Edit::Asset { id, changes, .. } => api.change_asset(id, changes)?,
            Edit::Remove { asset, .. } => api.remove_asset(asset.id)?,
            Edit::Add { environment, building, kind } => {
                let (power, storage, efficiency) = kind.starts;
                let asset = json!({ "name": kind.name, "asset_type": kind.asset_type,
                    "building_id": building, "capacity_kw": power, "storage_kwh": storage,
                    "efficiency": efficiency });
                return api.add_asset(environment, &asset).map(Some);
            }
        }
        Ok(None)
    }

    fn undo(self, e: &mut Editor) {
        match self {
            Edit::Building { id, before, .. } => {
                if let Some(b) = e.building_mut(id) {
                    // Its place is not changed here.
                    let (latitude, longitude) = (b.latitude, b.longitude);
                    *b = Building { latitude, longitude, ..before };
                }
                e.show_site();
            }
            Edit::Address { id, before, .. } => {
                e.panel.addresses.insert(id, Address::Known(before));
            }
            Edit::Asset { id, before, .. } => {
                if let Some(asset) = e.assets.iter_mut().find(|a| a.id == id) {
                    *asset = before;
                }
            }
            Edit::Remove { at, asset } => e.assets.insert(at.min(e.assets.len()), asset),
            Edit::Add { .. } => {}
        }
        e.outdated = true;
    }
}

impl Editor {
    fn building_mut(&mut self, id: i64) -> Option<&mut Building> {
        self.site.buildings.iter_mut().find(|b| b.id == id)
    }

    pub fn building(&self, id: i64) -> Option<&Building> {
        self.site.buildings.iter().find(|b| b.id == id)
    }

    /// An asset is being added.
    pub fn adds(&self) -> bool {
        self.edits.iter().any(|e| matches!(e, Edit::Add { .. }))
    }

    fn keep(&mut self, edit: Edit) {
        // The first one may be on its way, and can not take more in.
        let waits = self.edits.len() > usize::from(self.sending);
        if waits && self.edits.back_mut().is_some_and(|last| last.join(&edit)) {
            return;
        }
        self.edits.push_back(edit);
    }

    fn change_building(
        &mut self,
        id: i64,
        key: &str,
        value: Value,
        to: impl FnOnce(&mut Building),
    ) {
        let Some(b) = self.building_mut(id) else { return };
        let before = b.clone();
        to(b);
        if *b == before {
            return;
        }
        let drawn = b.name != before.name || b.building_type != before.building_type;
        let changes = Map::from_iter([(key.to_string(), value)]);
        self.keep(Edit::Building { id, changes, before });
        if drawn {
            self.show_site();
            self.outdated = true;
            self.admit();
        }
    }

    fn change_asset(&mut self, id: i64, key: &str, value: f64, to: impl FnOnce(&mut Asset)) {
        let Some(asset) = self.assets.iter_mut().find(|a| a.id == id) else { return };
        let before = asset.clone();
        to(asset);
        if *asset != before {
            let changes = Map::from_iter([(key.to_string(), value.into())]);
            self.keep(Edit::Asset { id, changes, before });
        }
    }

    pub fn set_type(&mut self, building: i64, at: usize) {
        let (word, _) = TYPES[at];
        self.change_building(building, "building_type", word.into(), |b| {
            b.building_type = word.into();
        });
    }

    pub fn add_asset(&mut self, building: i64, kind: &'static Kind) {
        self.keep(Edit::Add { environment: self.id, building, kind });
    }

    pub fn remove_asset(&mut self, id: i64) {
        let Some(at) = self.assets.iter().position(|a| a.id == id) else { return };
        let asset = self.assets.remove(at);
        self.keep(Edit::Remove { at, asset });
        self.outdated = true;
        self.admit();
    }

    fn efficiency_of(&self, asset: i64) -> Option<&'static Efficiency> {
        kind_of(self.assets.iter().find(|a| a.id == asset)?).efficiency.as_ref()
    }

    pub fn limits(&self, field: Field) -> Limits {
        let (least, most, decimals) = match field {
            Field::Name | Field::Address => (0.0, 0.0, 0),
            Field::Area => (0.01, 1e6, 2),
            Field::Floors => (1.0, 200.0, 0),
            Field::Built => (1800.0, 2100.0, 0),
            Field::Power(_) => (0.01, 1e6, 2),
            Field::Storage(_) => (0.0, 1e7, 2),
            Field::Efficiency(id) => {
                self.efficiency_of(id).map_or((0.0, 0.0, 0), |e| (e.least, e.most, 2))
            }
        };
        Limits { least, most, decimals }
    }

    /// The number in a field, as people write it.
    pub fn number(&self, building: i64, field: Field) -> Option<f64> {
        let asset = |id| self.assets.iter().find(|a| a.id == id);
        match field {
            Field::Name | Field::Address => None,
            Field::Area => self.building(building)?.floor_area_m2,
            Field::Floors => self.building(building)?.num_floors,
            Field::Built => self.building(building)?.construction_year,
            Field::Power(id) => asset(id)?.capacity_kw,
            Field::Storage(id) => asset(id)?.storage_kwh,
            Field::Efficiency(id) => Some(asset(id)?.efficiency? * self.efficiency_of(id)?.times),
        }
    }

    /// `value` is in the limits of the field.
    fn set_number(&mut self, building: i64, field: Field, value: f64) {
        match field {
            Field::Name | Field::Address => {}
            Field::Area => self.change_building(building, "floor_area_m2", value.into(), |b| {
                b.floor_area_m2 = Some(value);
            }),
            Field::Floors => {
                self.change_building(building, "num_floors", (value as i64).into(), |b| {
                    b.num_floors = Some(value);
                });
            }
            Field::Built => {
                self.change_building(building, "construction_year", (value as i64).into(), |b| {
                    b.construction_year = Some(value);
                });
            }
            Field::Power(id) => {
                self.change_asset(id, "capacity_kw", value, |a| a.capacity_kw = Some(value));
            }
            Field::Storage(id) => {
                self.change_asset(id, "storage_kwh", value, |a| a.storage_kwh = Some(value));
            }
            Field::Efficiency(id) => {
                let Some(efficiency) = self.efficiency_of(id) else { return };
                let share = (value / efficiency.times * 1e6).round() / 1e6;
                self.change_asset(id, "efficiency", share, |a| a.efficiency = Some(share));
            }
        }
    }

    /// Gives a building the address of the place it got, unless it was moved on or the person typed
    /// an address meanwhile.
    pub fn found_address(&mut self, building: i64, at: LonLat, found: Option<String>) {
        if self.panel.seeking.get(&building) != Some(&at) {
            return;
        }
        self.panel.seeking.remove(&building);
        let Some(address) = found else { return };
        if self.panel.draft(building, Field::Address).is_some() {
            return;
        }
        let now = Address::Known(address.clone());
        let before = match self.panel.addresses.insert(building, now) {
            Some(Address::Known(before)) => before,
            _ => String::new(),
        };
        self.keep(Edit::Address { id: building, address, before });
    }

    /// Keeps what was typed. What can not be is dropped, and the field shows what was there.
    pub fn take_draft(&mut self) {
        let Some(Draft { building, field, text }) = self.panel.draft.take() else { return };
        let words = text.trim();
        match field {
            Field::Name if words.is_empty() => {}
            Field::Name => {
                let name: String = words.chars().take(200).collect();
                self.change_building(building, "name", name.clone().into(), |b| b.name = name);
            }
            Field::Address => {
                let Some(Address::Known(address)) = self.panel.addresses.get_mut(&building) else {
                    return;
                };
                if address != words {
                    self.panel.seeking.remove(&building);
                    let before = std::mem::replace(address, words.into());
                    self.keep(Edit::Address { id: building, address: words.into(), before });
                }
            }
            _ => {
                let Limits { least, most, decimals } = self.limits(field);
                if let Some(n) = typed_number(words, most) {
                    self.set_number(building, field, snap_and_clamp(n, least, most, decimals));
                }
            }
        }
    }
}

impl App {
    /// Changes what a building is or has, and has it kept.
    pub fn edit(&mut self, what: impl FnOnce(&mut Editor)) {
        let Some(e) = &mut self.editor else { return };
        what(e);
        self.send_edits();
    }

    /// The person typed in a field of the panel.
    pub fn typed(&mut self, building: i64, field: Field, text: String) {
        if let Some(e) = &mut self.editor {
            e.panel.draft = Some(Draft { building, field, text });
        }
    }

    /// The person went on from what they typed.
    pub fn keep_draft(&mut self) {
        self.edit(Editor::take_draft);
    }

    /// Takes back what is being typed. Returns whether there was something.
    pub fn drop_draft(&mut self) -> bool {
        self.editor.as_mut().is_some_and(|e| e.panel.draft.take().is_some())
    }

    pub fn number_event(&mut self, building: i64, field: Field, event: NumberEvent) {
        match event {
            NumberEvent::Edit(text) => self.typed(building, field, text),
            NumberEvent::Commit(_) | NumberEvent::Revert
                if self
                    .editor
                    .as_ref()
                    .is_some_and(|e| e.panel.draft(building, field).is_some()) =>
            {
                self.keep_draft();
            }
            NumberEvent::Commit(value) | NumberEvent::Step(value) => self.edit(|e| {
                e.panel.draft = None;
                e.set_number(building, field, value);
            }),
            _ => {
                self.drop_draft();
            }
        }
    }

    /// Sends the first change that waits, unless one is on its way.
    pub fn send_edits(&mut self) {
        let Some(e) = &mut self.editor else { return };
        // After a session ended they wait for the next one.
        if e.sending || self.screen != Screen::Diagram {
            return;
        }
        let Some(edit) = e.edits.front().cloned() else { return };
        e.sending = true;
        self.work(move |api| edit.send(api), App::edit_answered);
    }

    fn edit_answered(&mut self, a: &mut Act, answer: Result<Option<Asset>, ApiError>) {
        let Some(e) = &mut self.editor else { return };
        // After a session ended it is sent again with the next one.
        e.sending = false;
        match answer {
            Ok(added) => {
                e.edits.pop_front();
                if let Some(asset) = added {
                    // Its sizes are those of no one in particular: they are to be looked at.
                    e.panel.opened.insert(asset.id);
                    e.assets.push(asset);
                    e.outdated = true;
                    e.admit();
                }
                self.send_edits();
                self.go_on(a);
            }
            Err(ApiError::SignedOut) => self.session_ended(a),
            Err(why) => {
                e.stay();
                // What came after was made on top of it.
                while let Some(edit) = e.edits.pop_back() {
                    edit.undo(e);
                }
                e.admit();
                let said = Toast::new(Tone::Danger, why.to_string());
                self.toasts.push(said.title(why.title("The change isn't saved")));
            }
        }
    }

    /// Asks for what is not known yet of a building that is looked at.
    pub fn look_into(&mut self, building: i64) {
        let Some(e) = &self.editor else { return };
        let [address, profiles] = e.panel.lacks(building);
        if address {
            self.ask_address(building);
        }
        if profiles {
            self.ask_profiles(building);
        }
    }

    pub fn ask_address(&mut self, building: i64) {
        let Some(e) = &mut self.editor else { return };
        e.panel.addresses.insert(building, Address::Asking);
        self.work(
            move |api| api.address(building),
            move |s, a, answer| {
                let Some(e) = &mut s.editor else { return };
                let address = match answer {
                    Ok(address) => Address::Known(address),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(_) => Address::Failed,
                };
                // The building may have been given one meanwhile.
                if let Some(slot @ Address::Asking) = e.panel.addresses.get_mut(&building) {
                    *slot = address;
                }
            },
        );
    }

    /// Chooses a building in the list of the panel, and shows where it is.
    pub fn go_to(&mut self, a: &mut Act, building: i64, canvas: weft::Size) {
        self.choose(Some(building));
        let Some(e) = &mut self.editor else { return };
        if e.tab == crate::app::Tab::Map {
            if let Some(place) = e.building(building).map(place_of) {
                self.on_map(a, |m| m.visit(place));
            }
            return;
        }
        let room = editor_screen::free(e, canvas);
        let board = &mut e.diagram.board;
        let name = format!("building-{building}");
        let Some(item) = board.items.iter().find(|i| i.id == name) else { return };
        let f = &item.frame;
        let corners = [Point::new(f.x, f.y), Point::new(f.x + f.w, f.y + f.h)];
        let [from, to] = corners.map(|p| board.to_screen(p, canvas));
        if from.x < room.x || from.y < room.y || to.x > room.right() || to.y > room.bottom() {
            editor_screen::frame_in(board, canvas, room);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_number_shows_no_digits_that_are_not_there() {
        assert_eq!(plain_number(0.29 * 100.0), "29");
        assert_eq!(plain_number(0.35 * 10.0), "3.5");
        assert_eq!(plain_number(1917.0), "1917");
    }

    #[test]
    fn a_number_is_read_as_people_write_it() {
        for (words, number) in [
            ("85,5", 85.5),
            ("3.25", 3.25),
            ("1,200", 1200.0),
            ("1.200", 1200.0),
            ("1 200,5", 1200.5),
            ("1,200.5", 1200.5),
            ("1.200,5", 1200.5),
            ("1,200,500", 1_200_500.0),
            ("0,125", 0.125),
            ("1500", 1500.0),
        ] {
            assert_eq!(typed_number(words, 1e6), Some(number), "{words}");
        }
        assert_eq!(typed_number("1.125", 10.0), Some(1.125), "no thousands fit in it");
        assert_eq!(typed_number("a lot", 1e6), None);
    }
}
