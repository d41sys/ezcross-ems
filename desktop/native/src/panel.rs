//! The panel beside the canvas: the buildings of the site, or what the chosen one is and has.

use weft::prelude::*;
use weft::{Cross, KeyEvent, Nav, Side, Size};
use weft_kit::foundations::popover_enter;
use weft_kit::{
    Button, ButtonSize, ButtonVariant, Dropdown, Field as Labelled, IconButton, InputSize,
    MenuOption, NumberInput, OptionRow, Popconfirm, Select, Spinner, TextInput, Tone,
};

use crate::api::{Asset, Building};
use crate::app::{App, Editor};
use crate::details::{Address, Field, KINDS, Limits, Panel, TYPES, kind_of, plain_number};

/// What the fields of the panel span.
pub const WIDTH: f32 = 300.0;
/// The room round them for the ring of the one that has the focus.
const RING: f32 = 4.0;
/// Between the parts of the panel.
pub const PART: f32 = 12.0;
/// Between fields in a row.
pub const GAP: f32 = 8.0;

/// The width of the panel, the room between it and the canvas included. It reaches the edge of
/// the window `gutter` px past its fields, where its scroll bar is.
pub fn width(gutter: f32) -> f32 {
    gutter + WIDTH + gutter
}

/// The word of the API for a type of building, as people write it.
fn type_name(word: &str) -> String {
    TYPES.iter().find(|(t, _)| *t == word).map_or_else(|| word.to_string(), |t| t.1.to_string())
}

pub fn heading(words: &str, cx: &Cx) -> El<App> {
    let t = cx.theme();
    text(words)
        .role(Role::Heading)
        .font_size(t.text.md.size)
        .weight(t.text.weight.semibold)
        .color(t.colors.text_strong)
}

pub fn note(words: &str, cx: &Cx) -> El<App> {
    let t = cx.theme();
    text(words).font_size(t.text.sm.size).color(t.colors.text_muted)
}

/// The panel beside a canvas of this size.
pub fn panel(e: &Editor, canvas: Size, gutter: f32, cx: &Cx) -> El<App> {
    let chosen = e.chosen_building().and_then(|id| e.building(id));
    let content = match chosen {
        Some(b) => details(e, b, cx).key(format!("details-{}", b.id)),
        None => buildings(e, canvas, cx).key("buildings"),
    };
    beside("Buildings", content, canvas, gutter, cx)
}

/// A panel called `name` beside a canvas of this size.
pub fn beside(name: &str, content: El<App>, canvas: Size, gutter: f32, cx: &Cx) -> El<App> {
    col()
        .key("panel")
        .role(Role::Group)
        .label(name)
        .size(width(gutter), canvas.h)
        .shrink(0.0)
        .scroll_y()
        .child(
            content
                .w(WIDTH + RING * 2.0)
                .shrink(0.0)
                .margin_start(gutter - RING)
                .pad(RING)
                .enter(popover_enter(cx.theme())),
        )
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
            .description(about)
            .focusable(true)
            .on_press(move |s: &mut App, a| s.go_to(a, id, canvas))
            .build(cx)
    });
    let body = if all.is_empty() {
        note("None yet. Add one on the map.", cx)
    } else {
        col().gap(2.0).hover_group().arrow_nav(Nav::Vertical).children(list)
    };
    // The heading is where "All buildings" is above one of them.
    let head = row().h(ButtonSize::Compact.height()).align(Align::Center);
    col().gap(PART).child(head.child(heading("Buildings", cx))).child(body)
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
    let input = TextInput::new(key, label, panel.draft(building, field).unwrap_or(value))
        .placeholder(if field == Field::Address { "Street and number, city" } else { "" })
        .on_change(move |s: &mut App, _, v| s.typed(building, field, v))
        .on_submit(|s: &mut App, _| s.keep_draft())
        .build(cx)
        .on_focus_change(|s: &mut App, within| {
            if !within {
                s.keep_draft();
            }
        });
    Labelled::new(format!("{key}-field"), label, taken_back(input)).build(cx)
}

/// A field for a number, as one of `parts` in a row. `starts` is where the arrow keys begin in
/// an empty one.
fn number_field(
    e: &Editor,
    building: i64,
    field: Field,
    (label, unit): (&str, &str),
    starts: f64,
    parts: f32,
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
    let input = NumberInput::new(key.clone(), label)
        .range(least, most)
        .step(if most <= 10.0 { 0.1 } else { 1.0 })
        .decimals(decimals)
        .value(value.unwrap_or(starts))
        .draft(Some(e.panel.draft(building, field).unwrap_or(&kept)))
        .unit(unit)
        .value_text(format!("{kept} {unit}").trim().to_string())
        .on_event(move |s: &mut App, _, event| s.number_event(building, field, event))
        .build(cx);
    Labelled::new(format!("{key}-field"), label, taken_back(input))
        .build(cx)
        .w((WIDTH - GAP * (parts - 1.0)) / parts)
}

fn details(e: &Editor, b: &Building, cx: &Cx) -> El<App> {
    let id = b.id;
    let type_at = TYPES.iter().position(|(t, _)| *t == b.building_type);
    let mut types = Select::new("building-type", type_name(&b.building_type))
        .selected(type_at)
        .open(e.panel.choosing_type)
        .on_open(|s: &mut App, open| s.edit(|e| e.panel.choosing_type = open))
        .on_choose(move |s: &mut App, at| s.edit(|e| e.set_type(id, at)));
    for (_, name) in TYPES {
        types = types.option(name);
    }
    let size = row()
        .gap(GAP)
        .child(number_field(e, id, Field::Area, ("Floor area", "m²"), 100.0, 3.0, cx))
        .child(number_field(e, id, Field::Floors, ("Floors", ""), 1.0, 3.0, cx))
        .child(number_field(e, id, Field::Built, ("Year built", ""), 2000.0, 3.0, cx));
    col()
        .gap(PART)
        .child(
            row().child(
                Button::new("all-buildings", "All buildings")
                    .variant(ButtonVariant::Ghost)
                    .size(ButtonSize::Compact)
                    .icon(Builtin::ArrowLeft)
                    .on_press(|s: &mut App, _| s.choose(None))
                    .build(cx),
            ),
        )
        .child(words_field(&e.panel, id, Field::Name, &b.name, cx))
        .child(Labelled::new("building-type-field", "Type", types.build(cx)).build(cx))
        .child(size)
        .child(address(e, id, cx))
        .child(assets(e, id, cx))
}

fn address(e: &Editor, building: i64, cx: &Cx) -> El<App> {
    let waiting = || row().h(InputSize::Medium.height()).align(Align::Center).gap(GAP);
    let under_label = |what| Labelled::new("building-address-field", "Address", what).build(cx);
    match e.panel.addresses.get(&building) {
        Some(Address::Known(address)) => {
            words_field(&e.panel, building, Field::Address, address, cx)
        }
        Some(Address::Failed) => under_label(
            waiting().child(note("It couldn't be read.", cx)).child(
                Button::new("address-again", "Try again")
                    .variant(ButtonVariant::Ghost)
                    .size(ButtonSize::Compact)
                    .on_press(move |s: &mut App, _| s.ask_address(building))
                    .build(cx),
            ),
        ),
        Some(Address::Asking) => {
            under_label(waiting().child(Spinner::new("address", "Reading").size(14.0).build(cx)))
        }
        // It is asked for when it is first looked at.
        None => {
            under_label(waiting().on_interval(0.001, move |s: &mut App| s.ask_address(building)))
        }
    }
}

fn assets(e: &Editor, building: i64, cx: &Cx) -> El<App> {
    let own: Vec<&Asset> = e.assets.iter().filter(|a| a.building_id == Some(building)).collect();
    let more: Vec<_> = KINDS
        .iter()
        .filter(|k| own.iter().all(|a| a.asset_type != k.asset_type))
        .map(|k| {
            MenuOption::new(k.name)
                .on_press(move |s: &mut App, _| s.edit(|e| e.add_asset(building, k)))
        })
        .collect();
    let add = Dropdown::new("add-asset", "Add")
        .variant(ButtonVariant::Ghost)
        .size(ButtonSize::Compact)
        .placement(Side::Bottom, Cross::End)
        .disabled(more.is_empty() || e.adds())
        .items(more)
        .open(e.panel.adding)
        .on_open(|s: &mut App, open| s.edit(|e| e.panel.adding = open));
    let head = row()
        .w_full()
        .align(Align::Center)
        .child(heading("Energy assets", cx))
        .child(el().grow(1.0))
        .child(add.build(cx));
    col()
        .gap(PART)
        .child(head)
        .children(own.is_empty().then(|| note("None yet.", cx)))
        .children(own.iter().map(|a| asset(e, building, a, cx)))
}

fn asset(e: &Editor, building: i64, a: &Asset, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let (id, kind) = (a.id, kind_of(a));
    let parts =
        1.0 + f32::from(u8::from(kind.storage)) + f32::from(u8::from(kind.efficiency.is_some()));
    let field = |f, words, starts| number_field(e, building, f, words, starts, parts, cx);
    let remove = format!("remove-asset-{id}");
    let head = row()
        .w_full()
        .align(Align::Center)
        .child(
            text(a.name.clone())
                .grow(1.0)
                .max_lines(1)
                .font_size(t.text.sm.size)
                .weight(t.text.weight.semibold)
                .color(t.colors.text_strong),
        )
        .child(
            IconButton::new(remove.clone(), format!("Remove {}", a.name), Builtin::Trash)
                .size(ButtonSize::XSmall)
                .tone(Tone::Neutral)
                .on_press(move |s: &mut App, _| s.edit(|e| e.panel.removing = Some(id)))
                .build(cx),
        );
    let asked = (e.panel.removing == Some(id)).then(|| {
        Popconfirm::new("remove-asset", remove, format!("Remove {}?", a.name))
            .confirm_label("Remove")
            .on_confirm(move |s: &mut App, _| {
                s.edit(|e| {
                    e.panel.removing = None;
                    e.remove_asset(id);
                });
            })
            .on_cancel(|s: &mut App, _| s.edit(|e| e.panel.removing = None))
            .build(cx)
    });
    let fields = row()
        .gap(GAP)
        .child(field(Field::Power(id), kind.power, 1.0))
        .children(kind.storage.then(|| field(Field::Storage(id), ("Capacity", "kWh"), 0.0)))
        .children(
            kind.efficiency.as_ref().map(|f| field(Field::Efficiency(id), (f.label, f.unit), 1.0)),
        );
    col().key(format!("asset-{id}")).gap(4.0).child(head).child(fields).children(asked)
}
