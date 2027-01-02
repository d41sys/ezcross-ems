//! The card at the right of the canvas: the buildings of the site, or what the chosen one is and
//! has.

use weft::motion::Motion;
use weft::prelude::*;
use weft::{Cross, KeyEvent, Nav, Side, Size, Transition};
use weft_kit::{
    Button, ButtonVariant, Dropdown, InputSize, MenuOption, NumberInput, OptionRow, Popover,
    Select, Spinner, TextInput,
};

use crate::api::{Asset, Building};
use crate::app::{App, Editor, Loaded};
use crate::details::{Address, Field, KINDS, Kind, Limits, Panel, TYPES, kind_of, plain_number};
use crate::editor_screen::SECOND;
use crate::icons::art;
use crate::manage::Target;
use crate::map::community_colour;
use crate::profiles::{Filling, ProfileKind, Source};
use crate::symbols::tint_of;
use crate::ui::{self, CARD, GAP, Mark, NEAR, PART, Tint};

const WIDTH: f32 = 360.0;
/// From the side of the card to what is in it.
const SIDE: f32 = 14.0;
/// A field for a number at the end of a line.
const NUMBER: f32 = 112.0;

/// There is a card at the right.
pub fn shown(e: &Editor) -> bool {
    e.panel.listed || e.chosen_building().is_some_and(|id| e.building(id).is_some())
}

pub fn width(canvas: Size) -> f32 {
    WIDTH.min(canvas.w / 2.0)
}

/// The word of the API for a type of building, as people write it.
fn type_name(word: &str) -> String {
    TYPES.iter().find(|(t, _)| *t == word).map_or_else(|| word.to_string(), |t| t.1.to_string())
}

/// As high as what is in it, and at most as high as a canvas of this size lets it.
pub fn panel(e: &Editor, filling: Filling, canvas: Size, cx: &Cx) -> El<App> {
    let chosen = e.chosen_building().and_then(|id| e.building(id));
    let (key, name, head, body) = match chosen {
        Some(b) => (
            format!("details-{}", b.id),
            b.name.as_str(),
            head(e, b, cx),
            details(e, filling, b, cx),
        ),
        None => {
            let close = ui::tool("close-panel", "Close", Builtin::Close, cx, |b| {
                b.on_press(|s: &mut App, _| s.edit(|e| e.panel.listed = false))
            });
            let head = list_head("Buildings", e.site.buildings.len(), close, cx);
            ("buildings-list".into(), "Buildings", head, site(e, canvas, cx))
        }
    };
    let t = cx.theme();
    let high = canvas.h - SECOND - GAP;
    let ease = Motion::ease(t.motion.normal);
    ui::card(cx)
        .key(key)
        .role(Role::Group)
        .label(name)
        .absolute()
        .right(GAP)
        .top(SECOND)
        .w(width(canvas))
        .max_h(high)
        .clip()
        .enter(Transition::fade(ease).offset(8.0, 0.0))
        .exit(Transition::fade(Motion::ease(t.motion.fast)))
        .child(head)
        .child(ui::across(cx))
        .child(col().key("panel").w_full().shrink(1.0).scroll_y().child(body.w_full().shrink(0.0)))
}

/// The name of a list and how many are in it, with a button at the end.
fn list_head(words: &str, n: usize, button: El<App>, cx: &Cx) -> El<App> {
    row()
        .w_full()
        .shrink(0.0)
        .pad(NEAR)
        .pad_start(SIDE)
        .gap(NEAR)
        .align(Align::Center)
        .child(ui::name(words, cx).role(Role::Heading))
        .child(ui::count(n, cx))
        .child(el().grow(1.0))
        .child(button)
}

/// The buildings of the site, and the communities they are in.
fn site(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let empty = e.site.buildings.is_empty();
    let all = if empty {
        col().pad(SIDE).child(ui::prose("None yet. Add one on the map.", cx))
    } else {
        buildings(e, canvas, cx)
    };
    // A new community needs a building. One that is there can still be changed and deleted.
    if empty && e.site.communities.is_empty() {
        return all;
    }
    let add = ui::tool("add-community", "New community", Builtin::Plus, cx, |b| {
        b.disabled(empty).on_press(|s: &mut App, _| s.ask_about_community(None))
    });
    col()
        .child(all)
        .child(ui::across(cx))
        .child(list_head("Communities", e.site.communities.len(), add, cx))
        .child(ui::across(cx))
        .child(communities(e, cx))
}

fn communities(e: &Editor, cx: &Cx) -> El<App> {
    let all = &e.site.communities;
    if all.is_empty() {
        let words = "None yet. A community is some buildings behind one transformer.";
        return col().pad(SIDE).child(ui::note(words, cx));
    }
    let dark = cx.theme().scheme.is_dark();
    let list = all.iter().enumerate().map(|(at, c)| {
        let id = c.id;
        let buildings = match c.building_ids.len() {
            1 => "1 building".into(),
            n => format!("{n} buildings"),
        };
        let power = cx.number(c.transformer_capacity_kw, 0);
        let dot = el().size(8.0, 8.0).radius(4.0).fill(Color::hex(community_colour(at, dark)));
        let line = OptionRow::new(format!("community-{id}"), c.name.clone())
            .role(Role::Button)
            .lead(dot)
            .description(format!("{buildings} · {power} kW"))
            .focusable(true)
            .on_press(move |s: &mut App, _| s.ask_about_community(Some(id)))
            .build(cx);
        let bin = ui::tool(
            format!("delete-community-{id}"),
            &format!("Delete {}", c.name),
            Builtin::Trash,
            cx,
            |b| b.on_press(move |s: &mut App, _| s.ask_to_delete(Target::Community(id))),
        );
        row().w_full().gap(2.0).align(Align::Center).child(line.w(0.0).grow(1.0)).child(bin)
    });
    let inset = CARD - cx.theme().radii.small - 1.0;
    // The bins stand under the button of the head.
    let list = col().pad(inset).pad_end(NEAR).gap(2.0).hover_group().children(list);
    list.arrow_nav(Nav::Vertical)
}

fn buildings(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let all = &e.site.buildings;
    let list = all.iter().map(|b| {
        let id = b.id;
        let about = match b.floor_area_m2 {
            Some(area) => format!("{} · {} m²", type_name(&b.building_type), cx.number(area, 0)),
            None => type_name(&b.building_type),
        };
        OptionRow::new(format!("pick-{id}"), b.name.clone())
            .role(Role::Button)
            .icon(Builtin::Building)
            .description(about)
            .focusable(true)
            .on_press(move |s: &mut App, a| s.go_to(a, id, canvas))
            .build(cx)
    });
    // The rows' corners are those of the card less the room round them, its line included.
    let inset = CARD - cx.theme().radii.small - 1.0;
    col().pad(inset).gap(2.0).hover_group().arrow_nav(Nav::Vertical).children(list)
}

/// What the chosen building is.
fn head(e: &Editor, b: &Building, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let id = b.id;
    let under = match e.panel.addresses.get(&id) {
        Some(Address::Known(address)) if !address.is_empty() => Some(address.as_str()),
        _ => None,
    };
    // Its address and its profiles are asked for when it is first looked at.
    let ask = e.panel.lacks(id).contains(&true).then(|| {
        el().absolute().size(0.0, 0.0).on_interval(0.001, move |s: &mut App| s.look_into(id))
    });
    let hue = ui::Hue { ink: ui::chosen(t).ink, ..ui::quiet(t) };
    let names = row()
        .w_full()
        .align(Align::Center)
        .gap(NEAR)
        .child(
            ui::name(b.name.clone(), cx)
                .role(Role::Heading)
                .shrink(1.0)
                .max_lines(1)
                .tooltip_when_cut(),
        )
        .child(ui::badge(type_name(&b.building_type), Tint::Plain, Mark::Nothing, cx));
    let close = ui::tool("close-panel", "Close", Builtin::Close, cx, |b| {
        b.on_press(|s: &mut App, _| s.choose(None))
    });
    row()
        .w_full()
        .shrink(0.0)
        .pad(SIDE)
        .gap(PART)
        .align(Align::Center)
        .child(ui::tile(Builtin::Building, 32.0, 16.0, hue))
        .child(
            col()
                .grow(1.0)
                .w(0.0)
                .gap(2.0)
                .child(names)
                .children(under.map(|at| ui::note(at, cx).max_lines(1).tooltip_when_cut())),
        )
        .child(close)
        .children(ask)
}

fn details(e: &Editor, filling: Filling, b: &Building, cx: &Cx) -> El<App> {
    col()
        .pad(SIDE)
        .gap(PART)
        .child(ui::rule("Physical", cx))
        .child(physical(b, cx))
        .children(assets(e, b.id, cx))
        .children(profiles(e, filling, b.id, cx))
        .child(settings(e, b, cx))
}

/// What is known of its walls.
fn physical(b: &Building, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let number = |v: Option<f64>| v.map(plain_number).unwrap_or_else(|| "–".into());
    let mut facts = vec![
        ("Floor area", b.floor_area_m2.map_or("–".into(), |v| format!("{} m²", cx.number(v, 0)))),
        ("Floors", number(b.num_floors)),
        ("Built", number(b.construction_year)),
    ];
    facts.extend(b.height_m.map(|v| ("Height", format!("{} m", cx.number(v, 1)))));
    let columns = if facts.len() == 4 { 2 } else { 3 };
    let cells = facts.into_iter().map(|(name, value)| {
        col()
            .min_w(0.0)
            .pad_xy(PART, NEAR)
            .radius(8.0)
            .fill(t.colors.sunken)
            .child(ui::note(name, cx))
            .child(ui::name(value, cx).weight(t.text.weight.medium).max_lines(1))
    });
    el().w_full().grid(vec![Track::Fr(1.0); columns]).gap(NEAR).children(cells)
}

/// Escape in a field takes back what was typed there.
fn taken_back(field: El<App>) -> El<App> {
    field.on_key_with(|s: &mut App, _, ev: &KeyEvent| ev.key == "Escape" && s.drop_draft())
}

fn words_field(panel: &Panel, building: i64, field: Field, value: &str, cx: &Cx) -> El<App> {
    let (key, label) = match field {
        Field::Address => ("building-address", "Address"),
        _ => ("building-name", "Name"),
    };
    let input = ui::field(key, cx.theme().text.xs.size, cx, |cx| {
        TextInput::new(key, label, panel.draft(building, field).unwrap_or(value))
            .size(InputSize::Small)
            .placeholder(if field == Field::Address { "Street and number, city" } else { "" })
            .on_change(move |s: &mut App, _, v| s.typed(building, field, v))
            .on_submit(|s: &mut App, _| s.keep_draft())
            .build(cx)
            .on_focus_change(|s: &mut App, within| {
                if !within {
                    s.keep_draft();
                }
            })
    });
    ui::labelled(label, taken_back(input), cx)
}

/// A field for a number. `starts` is where the arrow keys begin in an empty one.
fn number_field(
    e: &Editor,
    building: i64,
    field: Field,
    (label, unit): (&str, &str),
    starts: f64,
    cx: &Cx,
) -> El<App> {
    let key = match field {
        Field::Power(id) => format!("asset-{id}-power"),
        Field::Storage(id) => format!("asset-{id}-storage"),
        Field::Efficiency(id) => format!("asset-{id}-efficiency"),
        f => format!("building-{}", format!("{f:?}").to_lowercase()),
    };
    let value = e.number(building, field);
    let kept = value.map(plain_number).unwrap_or_default();
    let Limits { least, most, decimals } = e.limits(field);
    taken_back(ui::field(&key, cx.theme().text.xs.size, cx, |cx| {
        NumberInput::new(key.clone(), label)
            .size(InputSize::Small)
            .range(least, most)
            .step(if most <= 10.0 { 0.1 } else { 1.0 })
            .decimals(decimals)
            .value(value.unwrap_or(starts))
            .draft(Some(e.panel.draft(building, field).unwrap_or(&kept)))
            .unit(unit)
            .value_text(format!("{kept} {unit}").trim().to_string())
            .on_event(move |s: &mut App, _, event| s.number_event(building, field, event))
            .build(cx)
    }))
}

/// A field at the end of the line with its name, on the quiet fill of an asset.
fn in_line(label: &str, control: El<App>, cx: &Cx) -> El<App> {
    let control = control.fill(cx.theme().colors.raised);
    row()
        .w_full()
        .align(Align::Center)
        .gap(PART)
        .child(ui::label(label, cx).grow(1.0).max_lines(1))
        .child(control.w(NUMBER).shrink(0.0))
}

/// The line that opens and closes what is under it.
fn opener(key: String, words: &str, open: bool, cx: &Cx) -> El<App> {
    let line = row().key(key).align(Align::Center).gap(PART).radius(6.0);
    ui::pressable(line, words, cx).expanded(open)
}

fn settings(e: &Editor, b: &Building, cx: &Cx) -> El<App> {
    let id = b.id;
    let open = e.panel.settings;
    let t = cx.theme();
    let head = opener("settings".into(), "Building settings", open, cx)
        .w_full()
        .h(ui::CONTROL)
        .child(ui::label("Building settings", cx).color(t.colors.text_strong).grow(1.0))
        .child(ui::arrow(open, cx))
        .on_press(|s: &mut App| {
            s.keep_draft();
            s.edit(|e| e.panel.settings = !e.panel.settings);
        });
    let fields = open.then(|| {
        let type_at = TYPES.iter().position(|(t, _)| *t == b.building_type);
        let types = ui::select(t.text.xs.size, e.panel.choosing_type, cx, |cx| {
            let mut types = Select::new("building-type", type_name(&b.building_type))
                .selected(type_at)
                .open(e.panel.choosing_type)
                .on_open(|s: &mut App, open| s.edit(|e| e.panel.choosing_type = open))
                .on_choose(move |s: &mut App, at| s.edit(|e| e.set_type(id, at)));
            for (_, name) in TYPES {
                types = types.option(name);
            }
            types.build(cx)
        });
        let number = |field, words: (&'static str, &'static str), starts| {
            ui::labelled(words.0, number_field(e, id, field, words, starts, cx), cx)
        };
        let size = el()
            .w_full()
            .grid(vec![Track::Fr(1.0); 3])
            .gap(NEAR)
            .child(number(Field::Area, ("Floor area", "m²"), 100.0))
            .child(number(Field::Floors, ("Floors", ""), 1.0))
            .child(number(Field::Built, ("Year built", ""), 2000.0));
        let delete = Button::new("delete-building", "Delete building")
            .danger(true)
            .icon(Builtin::Trash)
            .on_press(move |s: &mut App, _| s.ask_to_delete(Target::Building(id)));
        col()
            .w_full()
            .pad_edges(weft::Edges { top: NEAR, ..weft::Edges::default() })
            .gap(PART)
            .child(words_field(&e.panel, id, Field::Name, &b.name, cx))
            .child(ui::labelled("Type", types, cx))
            .child(size)
            .child(address(e, id, cx))
            .child(row().child(ui::second_button(delete, cx)))
    });
    col().w_full().child(ui::across(cx)).child(
        col()
            .w_full()
            .pad_edges(weft::Edges { top: NEAR, ..weft::Edges::default() })
            .child(head)
            .child(ui::fold("settings-fields".into(), fields)),
    )
}

fn address(e: &Editor, building: i64, cx: &Cx) -> El<App> {
    let waiting = || row().h(ui::CONTROL).align(Align::Center).gap(NEAR);
    match e.panel.addresses.get(&building) {
        Some(Address::Known(address)) => {
            words_field(&e.panel, building, Field::Address, address, cx)
        }
        Some(Address::Failed) => {
            let again = Button::new("address-again", "Try again")
                .variant(ButtonVariant::Ghost)
                .on_press(move |s: &mut App, _| s.ask_address(building));
            let said = waiting().child(ui::note("It couldn't be read.", cx));
            ui::labelled("Address", said.child(ui::button(again, cx)), cx)
        }
        _ => {
            let spinner = Spinner::new("address", "Reading").size(14.0).build(cx);
            ui::labelled("Address", waiting().child(spinner), cx)
        }
    }
}

fn assets(e: &Editor, building: i64, cx: &Cx) -> Vec<El<App>> {
    let own: Vec<&Asset> = e.assets.iter().filter(|a| a.building_id == Some(building)).collect();
    let more: Vec<_> = KINDS
        .iter()
        .filter(|k| own.iter().all(|a| a.asset_type != k.asset_type))
        .map(|k| {
            MenuOption::new(k.name)
                .on_press(move |s: &mut App, _| s.edit(|e| e.add_asset(building, k)))
        })
        .collect();
    let add = Dropdown::custom("add-asset", "Add asset", ui::second_face("Add asset", cx))
        .placement(Side::Bottom, Cross::End)
        .disabled(more.is_empty() || e.adds())
        .items(more)
        .open(e.panel.adding)
        .on_open(|s: &mut App, open| s.edit(|e| e.panel.adding = open))
        .build(cx);
    let head = row()
        .w_full()
        .align(Align::Center)
        .gap(NEAR)
        .child(
            ui::label("Energy assets", cx).role(Role::Heading).color(cx.theme().colors.text_muted),
        )
        .children((!own.is_empty()).then(|| ui::count(own.len(), cx)))
        .child(el().grow(1.0))
        .child(add);
    let list = if own.is_empty() {
        ui::note("None yet. What is added here is on the diagram too.", cx)
    } else {
        col().w_full().gap(NEAR).children(own.iter().map(|a| asset(e, building, a, cx)))
    };
    vec![head, list]
}

/// The years of hours it has, and what gives it one.
fn profiles(e: &Editor, filling: Filling, building: i64, cx: &Cx) -> [El<App>; 2] {
    let head = col()
        .w_full()
        .gap(2.0)
        .child(
            ui::label("Hourly profiles", cx)
                .role(Role::Heading)
                .color(cx.theme().colors.text_muted),
        )
        .child(ui::note("Only runs in the web app use them so far.", cx));
    let solar =
        e.assets.iter().any(|a| a.building_id == Some(building) && a.asset_type == "SOLAR_PV");
    let pv = solar || e.years(building, ProfileKind::Pv).is_some_and(|years| !years.is_empty());
    let kinds = [Some(ProfileKind::Demand), pv.then_some(ProfileKind::Pv)];
    let lines = kinds.into_iter().flatten().map(|kind| profile(e, filling, building, kind, cx));
    [head, col().w_full().gap(NEAR).children(lines)]
}

/// What a profile can be taken from, with what has to be known before one is chosen.
fn sources(e: &Editor, building: i64, kind: ProfileKind, has: bool, cx: &Cx) -> El<App> {
    let word = kind.word();
    let row = |key: String, words: &str| {
        OptionRow::new(key, words).role(Role::Button).in_menu(true).focusable(true)
    };
    let said = |words: &str| col().pad_xy(NEAR, 6.0).child(ui::note(words, cx));
    let needs = if has {
        "A CSV file with every hour or 15 minutes of one year, in kW. It replaces the profile of that \
         year for good."
    } else {
        "A CSV file with every hour or 15 minutes of one year, in kW."
    };
    let file = row(format!("{word}-file"), "Choose a file…").icon(art("upload")).on_press(
        move |s: &mut App, a| {
            s.pick_profile(None);
            s.browse_profile(a, building, kind);
        },
    );
    let datasets: Vec<_> = match &e.panel.datasets {
        Some(Loaded::Ready(_)) => e
            .profile_datasets(kind)
            .map(|d| {
                let id = d.id;
                row(format!("{word}-dataset-{id}"), &d.name)
                    .icon(art("database"))
                    .on_press(move |s: &mut App, _| {
                        s.pick_profile(None);
                        s.set_profile(building, kind, Source::Dataset(id));
                    })
                    .build(cx)
            })
            .collect(),
        Some(Loaded::Failed(_)) => vec![
            said("The datasets couldn't be read."),
            row(format!("{word}-datasets-again"), "Try again")
                .icon(Builtin::Refresh)
                .on_press(move |s: &mut App, _| s.pick_profile(Some(kind)))
                .build(cx),
        ],
        _ => vec![said("Reading the datasets")],
    };
    let list = col().w_full().children(datasets);
    col()
        .w(248.0)
        .child(said(needs))
        .child(file.build(cx))
        .child(col().key(format!("{word}-datasets")).w_full().max_h(196.0).scroll_y().child(list))
}

fn profile(e: &Editor, filling: Filling, building: i64, kind: ProfileKind, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let years = e.years(building, kind);
    let (glyph, hue) = match kind {
        ProfileKind::Demand => ("graph-up", ui::Hue { fill: t.colors.raised, ..ui::quiet(t) }),
        ProfileKind::Pv => tint_of("SOLAR_PV", t),
    };
    let saving = filling == Some((building, kind));
    let about = match (&years, e.panel.profiles.get(&building)) {
        _ if saving => "Saving".into(),
        (Some(years), _) if years.is_empty() => "None yet".into(),
        (Some(years), _) => years.iter().map(i32::to_string).collect::<Vec<_>>().join(", "),
        (None, Some(Loaded::Failed(_))) => "It couldn't be read.".into(),
        _ => "Reading".to_string(),
    };
    let word = kind.word();
    let control = if saving {
        Spinner::new(format!("saving-{word}"), "Saving").size(14.0).build(cx)
    } else if let Some(Loaded::Failed(_)) = e.panel.profiles.get(&building) {
        let again = Button::new(format!("{word}-again"), "Try again")
            .variant(ButtonVariant::Ghost)
            .on_press(move |s: &mut App, _| s.ask_profiles(building));
        ui::button(again, cx)
    } else {
        let has = years.as_ref().is_some_and(|years| !years.is_empty());
        let words = if has { "Update" } else { "Add" };
        let label = format!("{words} {}", kind.name());
        Dropdown::custom(format!("profile-{word}"), label, ui::second_face(words, cx))
            .placement(Side::Bottom, Cross::End)
            .disabled(years.is_none() || filling.is_some())
            .rows(sources(e, building, kind, has, cx))
            .open(e.panel.picking == Some(kind))
            .on_open(move |s: &mut App, open| s.pick_profile(open.then_some(kind)))
            .build(cx)
    };
    row()
        .w_full()
        .pad(PART)
        .gap(PART)
        .radius(CARD)
        .fill(t.colors.sunken)
        .align(Align::Center)
        .child(ui::tile(art(glyph), ui::CONTROL, 16.0, hue))
        .child(
            col()
                .grow(1.0)
                .w(0.0)
                .child(ui::name(kind.name(), cx).max_lines(1))
                .child(ui::note(about, cx).max_lines(1).tooltip_when_cut()),
        )
        .child(control)
}

/// `PV · 85 kWp`, `Battery · 20 kW · 40 kWh`.
fn sizes(a: &Asset, kind: &Kind) -> String {
    let size =
        |value: Option<f64>, unit: &str| value.map(|v| format!("{} {unit}", plain_number(v)));
    let all =
        [size(a.capacity_kw, kind.power.1), size(a.storage_kwh.filter(|_| kind.storage), "kWh")];
    all.into_iter().flatten().collect::<Vec<_>>().join(" · ")
}

fn asset(e: &Editor, building: i64, a: &Asset, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let (id, kind) = (a.id, kind_of(a));
    let open = e.panel.opened.contains(&id);
    let (glyph, hue) = tint_of(&a.asset_type, t);
    let remove = format!("remove-asset-{id}");
    let bin = ui::tool(remove.clone(), &format!("Remove {}", a.name), Builtin::Trash, cx, |b| {
        b.on_press(move |s: &mut App, _| s.edit(|e| e.panel.removing = Some(id)))
    });
    let line = opener(format!("open-asset-{id}"), &a.name, open, cx)
        .grow(1.0)
        .w(0.0)
        .child(ui::tile(art(glyph), ui::CONTROL, 16.0, hue))
        .child(
            col()
                .grow(1.0)
                .w(0.0)
                .child(ui::name(a.name.clone(), cx).max_lines(1).tooltip_when_cut())
                .child(ui::note(sizes(a, kind), cx).max_lines(1)),
        )
        .child(ui::arrow(open, cx))
        .on_press(move |s: &mut App| {
            s.keep_draft();
            s.edit(|e| {
                if !e.panel.opened.remove(&id) {
                    e.panel.opened.insert(id);
                }
            });
        });
    let asked = (e.panel.removing == Some(id)).then(|| {
        let keep = Button::new("remove-asset:cancel", "Cancel")
            .on_press(|s: &mut App, _| s.edit(|e| e.panel.removing = None));
        let go = Button::new("remove-asset:confirm", "Remove").danger(true).on_press(
            move |s: &mut App, _| {
                s.edit(|e| {
                    e.panel.removing = None;
                    e.remove_asset(id);
                });
            },
        );
        let buttons = row()
            .w_full()
            .justify(Justify::End)
            .gap(NEAR)
            .child(ui::second_button(keep, cx))
            .child(ui::button(go, cx));
        Popover::new("remove-asset", remove, format!("Remove {}?", a.name))
            .placement(Side::Bottom, Cross::End)
            .width(232.0)
            .initial_focus("remove-asset:cancel")
            .child(buttons)
            .on_dismiss(|s: &mut App, _| s.edit(|e| e.panel.removing = None))
            .build(cx)
    });
    let fields = open.then(|| {
        let field = |f, words: (&'static str, &'static str), starts| {
            in_line(words.0, number_field(e, building, f, words, starts, cx), cx)
        };
        let storage = kind.storage.then(|| field(Field::Storage(id), ("Capacity", "kWh"), 0.0));
        let share = kind.efficiency.as_ref();
        col()
            .w_full()
            .pad_edges(weft::Edges { left: PART, right: PART, top: 0.0, bottom: PART })
            .gap(NEAR)
            .child(field(Field::Power(id), kind.power, 1.0))
            .children(storage)
            .children(share.map(|f| field(Field::Efficiency(id), (f.label, f.unit), 1.0)))
    });
    col()
        .key(format!("asset-{id}"))
        .w_full()
        .radius(CARD)
        .fill(t.colors.sunken)
        .child(row().w_full().pad(PART).gap(NEAR).align(Align::Center).child(line).child(bin))
        .child(ui::fold(format!("asset-{id}-fields"), fields))
        .children(asked)
}
