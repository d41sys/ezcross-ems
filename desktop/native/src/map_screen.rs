//! The map of an open environment, with what lies over it.

use weft::prelude::*;
use weft::{Cursor, DragEvent, DragPhase, Family, ImageFit, KeyEvent, Size, WheelEvent, video};
use weft_kit::{
    Banner, Button, ButtonSize, ButtonVariant, EmptyState, InputSize, Link, LinkUnderline,
    LinkVariant, PopupItem, PopupList, Spinner, TextInput, Tone, TypeSize,
};

use crate::app::{App, Editor, MapSlot};
use crate::map::{CREDITS, SiteMap, unplaced};
use crate::ui::{self, CONTROL, GAP};

/// Round the buttons on a plate, its line included.
const ROUND: f32 = 2.0;
/// From the side of a plate to its words.
const WORDS: f32 = 8.0;
const FIND_WIDTH: f32 = 300.0;
/// The least room in which the credits are in one line with the buttons at its start.
const CREDITS_BESIDE: f32 = 460.0;
/// Where they are over those buttons, from the bottom of the canvas.
const UPPER_CREDITS: f32 = GAP + CONTROL + 4.0 + GAP;
const NAME_HEIGHT: f32 = 22.0;
/// With more buildings than this, only the chosen one is named.
const NAME_ALL_UP_TO: usize = 10;
const UNPLACED_SHOWN: usize = 3;
/// How far a press may move and still be a click.
const CLICK: f32 = 3.0;

/// What a building has that is worth a dot after its name: the asset, and the dot in light and
/// dark. As `ASSET_DOTS` of the web's map.
const DOTS: [(&str, &str, [u32; 2]); 3] = [
    ("SOLAR_PV", "solar", [0xf2c94c, 0xf2c94c]),
    ("BATTERY", "battery", [0x2563eb, 0x3b82f6]),
    ("HEAT_PUMP", "heat pump", [0xdc2626, 0xf87171]),
];

/// A plate over the map with a line of words, as high as what is beside it.
fn plate(cx: &Cx) -> El<App> {
    let t = cx.theme();
    row()
        .align(Align::Center)
        .h(CONTROL)
        .pad_xy(WORDS, 0.0)
        .gap(8.0)
        .fill(t.colors.raised)
        .border(1.0, t.colors.line)
        .radius(8.0)
        .shrink(0.0)
}

fn words(said: impl Into<String>, cx: &Cx) -> El<App> {
    text(said.into()).font_size(cx.theme().text.xs.size)
}

fn on_drag(s: &mut App, a: &mut Act, e: DragEvent) {
    let moved = e.dx.hypot(e.dy) >= CLICK;
    match e.phase {
        DragPhase::Start => {
            let turn = a.mods().alt || a.mods().shift;
            s.on_map(a, |m| m.grab(e.at, turn));
        }
        DragPhase::Move => s.on_map(a, |m| m.drag(e.at)),
        DragPhase::End => {
            s.on_map(a, SiteMap::let_go);
            if !moved {
                s.press_map(a, e.at);
            }
        }
    }
}

fn on_key(s: &mut App, a: &mut Act, e: &KeyEvent) -> bool {
    if e.mods.cmd || e.mods.ctrl || e.mods.alt {
        return false;
    }
    let arrow = match e.key.as_str() {
        "ArrowLeft" => (-1.0, 0.0),
        "ArrowRight" => (1.0, 0.0),
        "ArrowUp" => (0.0, -1.0),
        "ArrowDown" => (0.0, 1.0),
        "+" | "=" => {
            s.on_map(a, |m| m.zoom(2.0, None, true));
            return true;
        }
        "-" => {
            s.on_map(a, |m| m.zoom(0.5, None, true));
            return true;
        }
        "0" => {
            s.on_map(a, |m| m.fit(true));
            return true;
        }
        "Escape" => {
            // First out of placing a building, then away from the building.
            let placing = s.editor.as_ref().and_then(|e| e.placing);
            s.choose(placing);
            return true;
        }
        _ => return false,
    };
    let (x, y): (f32, f32) = arrow;
    if e.mods.shift {
        s.on_map(a, |m| m.turn(f64::from(x) * 15.0, f64::from(-y) * 10.0));
    } else {
        s.on_map(a, |m| m.pan(x * 100.0, y * 100.0));
    }
    true
}

/// The name of a building over its roof, which chooses it.
fn name_tag(e: &Editor, id: i64, name: &str, at: Point, chosen: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let size = t.text.xs.size;
    let weight = t.text.weight.medium;
    let has =
        |kind: &str| e.assets.iter().any(|x| x.building_id == Some(id) && x.asset_type == kind);
    let dots: Vec<_> = DOTS.iter().filter(|(kind, ..)| has(kind)).collect();
    let (pad, gap, dot) = (10.0, 6.0, 7.0);
    let said = cx.measure_text(name, size, weight, Family::Text, None).width.ceil();
    let width = said + pad * 2.0 + dots.len() as f32 * (gap + dot);
    let label = if dots.is_empty() {
        name.to_string()
    } else {
        let kinds: Vec<&str> = dots.iter().map(|d| d.1).collect();
        format!("{name}: {}", kinds.join(", "))
    };
    let (fill, line, ink) =
        if chosen { (c.accent, c.accent, c.on_accent) } else { (c.raised, c.line, c.text_strong) };
    let tag = row()
        .key(format!("name-{id}"))
        .role(Role::Button)
        .label(label)
        .absolute()
        .left((at.x - width / 2.0).round())
        .top((at.y - NAME_HEIGHT).round())
        .size(width, NAME_HEIGHT)
        .align(Align::Center)
        .justify(Justify::Center)
        .gap(gap)
        .radius(NAME_HEIGHT / 2.0)
        .fill(fill)
        .border(1.0, line)
        .cursor(Cursor::Pointer)
        .focusable()
        .focus_ring(c.focus_ring)
        .pressed_scale(0.97)
        .on_press_with(move |s: &mut App, _| s.choose(Some(id)))
        .child(text(name.to_string()).max_lines(1).font_size(size).weight(weight).color(ink))
        .children(dots.iter().map(|(_, _, colours)| {
            let colour = colours[usize::from(t.scheme.is_dark())];
            el().size(dot, dot).shrink(0.0).radius(2.0).fill(Color::hex(colour))
        }));
    if chosen { tag.z_index(1) } else { tag.hover_fill(c.raised.mix(c.text_strong, 0.08)) }
}

/// Who made the map, in one line, or in two where there is no room for it.
fn credits(one_line: bool, cx: &Cx) -> El<App> {
    let mut links = CREDITS.iter().map(|(who, url)| {
        Link::new(format!("credit-{who}"), *who)
            .variant(LinkVariant::Muted)
            .underline(LinkUnderline::None)
            .size(TypeSize::Xs)
            .on_press(|_: &mut App, a| a.open_url(*url))
            .build(cx)
    });
    let plate = plate(cx);
    if one_line {
        return plate.children(links);
    }
    let upper: Vec<_> = links.by_ref().take(CREDITS.len() / 2).collect();
    let line = || row().gap(8.0);
    plate
        .h(CONTROL + 18.0)
        .child(col().gap(4.0).child(line().children(upper)).child(line().children(links)))
}

/// The field that looks for a place, and what it found.
fn find(e: &Editor, width: f32, cx: &Cx) -> El<App> {
    let mut field = TextInput::new("find", "Find a building or an address", &e.find.words)
        .placeholder("Find a building or an address")
        .size(InputSize::Small)
        .leading_icon(Builtin::Search)
        .on_change(|s: &mut App, _, words| {
            if let Some(e) = &mut s.editor {
                e.find.words = words;
                e.find.found = None;
            }
        })
        .on_submit(App::search);
    field = if e.find.asking {
        field.trailing(Spinner::new("finding", "Searching").size(14.0).build(cx))
    } else {
        field.clearable(true)
    };
    // It floats, so it has the fill and the line of what does.
    let c = &cx.theme().colors;
    let field = ui::search("find", cx, |cx| field.build(cx).pad_end(1.0))
        .fill(c.raised)
        .border(1.0, c.line)
        .hover_border(c.line);
    let list = e.find.found.as_ref().map(|found| {
        let items = found.places.iter().enumerate().map(|(i, p)| {
            let glyph = if p.building.is_some() { Builtin::Building } else { Builtin::MapPin };
            PopupItem::new(i.to_string(), &p.name).description(&p.about).icon(glyph)
        });
        let nothing = if found.failed {
            "The place search can't be reached. Try again in a moment.".to_string()
        } else {
            format!("Nothing found for “{}”. Try street, number and city.", found.words)
        };
        PopupList::new("found", "find", "Places", items.collect())
            .empty_text(nothing)
            .on_choose(|s: &mut App, a, at| s.visit(a, at.parse().expect("the ids are numbers")))
            .on_dismiss(|s: &mut App| {
                if let Some(e) = &mut s.editor {
                    e.find.found = None;
                }
            })
            .build(cx)
            .w(width)
    });
    el().w(width).shrink(0.0).child(field).children(list)
}

/// What can be done now about where the buildings are.
fn action(e: &Editor, m: &SiteMap, cx: &Cx) -> Option<El<App>> {
    let t = cx.theme();
    let button = |key: String, label: &str| {
        Button::new(key, label).variant(ButtonVariant::Ghost).size(ButtonSize::XSmall)
    };
    let built = |b: Button<App>| ui::small(cx, |cx| b.build(cx).radius(6.0));
    let place = |key: String, label: &str, id: i64| {
        built(button(key, label).on_press(move |s: &mut App, a| s.start_placing(a, id)))
    };
    let said = |said: String| words(said, cx).max_lines(1).shrink(1.0);
    // Words at the end of the plate have as much room there as at its start.
    let last = |words: String| said(words).margin_end(WORDS - ROUND);
    let of = |id| m.site().buildings.iter().find(move |b| b.id == id);
    let on_map = |id| m.spots().iter().any(|s| s.building == id);
    let chosen = e.chosen_building().and_then(of);

    let parts = if e.writing {
        vec![last("Saving the place…".into())]
    } else if let Some(b) = e.placing.and_then(of) {
        let ask = if m.detailed() {
            format!("Click the building that is {}.", b.name)
        } else {
            format!("Click where {} is.", b.name)
        };
        let id = b.id;
        let cancel = button("place-cancel".into(), "Cancel")
            .on_press(move |s: &mut App, _| s.choose(Some(id)));
        vec![said(ask), built(cancel)]
    } else if m.picked().is_some() {
        let add = button("add".into(), "Add to the site").icon(Builtin::Plus);
        vec![said("Not one of your buildings.".into()), built(add.on_press(App::add_picked))]
    } else if let Some(b) = chosen.filter(|b| !on_map(b.id)) {
        let ask = said(format!("{} is not on the map yet.", b.name));
        vec![ask, place("place".into(), "Place it", b.id)]
    } else if let Some(b) = chosen {
        vec![said(b.name.clone()), place("place".into(), "Move", b.id)]
    } else {
        let missing: Vec<_> = unplaced(m.site()).collect();
        if missing.is_empty() {
            return None;
        }
        let mut parts = vec![said("Not on the map:".into()).shrink(0.0)];
        parts.extend(
            missing
                .iter()
                .take(UNPLACED_SHOWN)
                .map(|b| place(format!("place-{}", b.id), &b.name, b.id)),
        );
        if missing.len() > UNPLACED_SHOWN {
            parts.push(last(format!("and {} more", missing.len() - UNPLACED_SHOWN)));
        }
        parts
    };
    Some(
        row()
            .key("map-action")
            .role(Role::Status)
            .align(Align::Center)
            .shrink(1.0)
            .h(CONTROL)
            .gap(ROUND)
            .pad(ROUND - 1.0)
            .pad_start(WORDS)
            .fill(t.colors.raised)
            .border(1.0, t.colors.line)
            .radius(8.0)
            .children(parts),
    )
}

/// How far from the bottom of the canvas the credits end.
pub fn foot(free: Rect) -> f32 {
    if free.w >= CREDITS_BESIDE { GAP + CONTROL } else { UPPER_CREDITS + CONTROL + 18.0 }
}

/// The map over a canvas of this size. In `free` nothing else floats.
pub fn map(e: &Editor, canvas: Size, free: Rect, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let frame = el()
        .size(canvas.w, canvas.h)
        .radius(t.radii.medium)
        .fill(ui::canvas(t))
        .border(1.0, t.colors.line)
        .clip();
    // What the line round it leaves.
    let canvas = Size::new(canvas.w - 2.0, canvas.h - 2.0);
    let map = match &e.map {
        MapSlot::Open(map) => map,
        MapSlot::Closed => return frame,
        MapSlot::Failed(why) => {
            return frame.center().child(
                EmptyState::new("no-map", "The map can't be shown")
                    .icon(Builtin::CircleAlert)
                    .message(why)
                    .action("Try again", |s: &mut App, a| s.show_map(a))
                    .build(cx),
            );
        }
    };
    let chosen = e.chosen_building();
    {
        let mut m = map.borrow_mut();
        m.stand_still(cx.reduced_motion());
        m.leave_free(free);
        m.show((canvas.w, canvas.h), cx.scale(), t.scheme.is_dark(), chosen);
    }
    let m = map.borrow();
    // Read so that this view runs again when the map says something new.
    let _ = cx.video(&m.film);

    let picture = video(&m.film)
        .key("map")
        .role(Role::Group)
        .label(format!("Map of {}", e.name))
        .absolute()
        .left(0.0)
        .top(0.0)
        .size(canvas.w, canvas.h)
        .fit(ImageFit::Fill)
        .fill(ui::canvas(t)) // until its first frame
        .cursor(if e.placing.is_some() { Cursor::Crosshair } else { Cursor::Grab })
        .focusable()
        .on_drag_with(on_drag)
        .on_wheel_with(|s: &mut App, a, e: WheelEvent| {
            s.on_map(a, |m| m.zoom(f64::from(e.zoom_factor()), Some(e.at), false));
        })
        .on_gesture_with(|s: &mut App, a, e| {
            if let Some(factor) = e.pinch() {
                s.on_map(a, |m| m.zoom(f64::from(factor), Some(e.at), false));
            } else if e.rotation != 0.0 {
                s.on_map(a, |m| m.turn(-f64::from(e.rotation), 0.0));
            }
        })
        .on_key_with(on_key);

    let all = m.spots().len() <= NAME_ALL_UP_TO;
    let room = Rect::new(0.0, 0.0, canvas.w, canvas.h);
    let names = m.spots().iter().filter(|s| room.contains(s.at)).filter_map(|spot| {
        let on = chosen == Some(spot.building);
        let b = m.site().buildings.iter().find(|b| b.id == spot.building)?;
        (all || on).then(|| name_tag(e, b.id, &b.name, spot.at, on, cx))
    });

    // It says which buildings are shown: none are without the base map.
    let note = m.note().filter(|_| m.trouble().is_none()).map(|said| {
        let plate = plate(cx).key("map-note").role(Role::Status);
        plate.shrink(1.0).child(words(said, cx).max_lines(1))
    });
    // Beside what chooses between diagram and map, or over it.
    let beside = free.w >= CREDITS_BESIDE;
    let bottom = if beside { GAP } else { UPPER_CREDITS } - 1.0;
    let head = col()
        .absolute()
        .left(free.x - 1.0)
        .top(free.y - 1.0)
        .max_w(free.w)
        .align(Align::Start)
        .gap(6.0)
        .child(find(e, free.w.min(FIND_WIDTH), cx))
        .children(action(e, &m, cx))
        .children(note);
    let foot = credits(beside, cx)
        .key("map-credits")
        .absolute()
        .right(canvas.w + 1.0 - free.right())
        .bottom(bottom);
    let trouble = m.trouble().map(|why| {
        let width = free.w.min(420.0);
        el().absolute()
            // Under the search and the line below it: `note` is not there now.
            .top(free.y + 2.0 * (CONTROL + 6.0))
            .left(free.x + (free.w - width) / 2.0)
            .w(width)
            .radius(t.radii.medium)
            .fill(t.colors.raised)
            .child(
                Banner::new("map-trouble", Tone::Danger, why)
                    .action("Try again", |s: &mut App, a| s.on_map(a, SiteMap::retry))
                    .build(cx),
            )
    });
    frame.child(picture).children(names).child(head).child(foot).children(trouble)
}
