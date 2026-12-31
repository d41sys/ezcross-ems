//! The map of an open environment, with what lies over it.

use weft::prelude::*;
use weft::{Cursor, DragEvent, DragPhase, Family, ImageFit, KeyEvent, Size, WheelEvent, video};
use weft_kit::{
    Banner, ButtonSize, EmptyState, IconButton, Link, LinkUnderline, LinkVariant, Tone, TypeSize,
};

use crate::app::{App, Editor, MapSlot};
use crate::map::{CREDITS, SiteMap, unplaced};

/// Between the edge of the map and what lies over it, and between those.
const INSET: f32 = 10.0;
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

/// A plate over the map with a line of words.
fn plate(cx: &Cx) -> El<App> {
    let t = cx.theme();
    row()
        .align(Align::Center)
        .h(24.0)
        .pad_xy(8.0, 0.0)
        .gap(8.0)
        .fill(t.colors.raised)
        .border(1.0, t.colors.line)
        .radius(t.radii.small)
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
                let hit = s.map().and_then(|m| m.borrow_mut().building_at(e.at));
                s.choose(hit);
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
            s.choose(None);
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

fn credits(cx: &Cx) -> El<App> {
    plate(cx).children(CREDITS.iter().map(|(who, url)| {
        Link::new(format!("credit-{who}"), *who)
            .variant(LinkVariant::Muted)
            .underline(LinkUnderline::None)
            .size(TypeSize::Xs)
            .on_press(|_: &mut App, a| a.open_url(*url))
            .build(cx)
    }))
}

/// Which buildings have no place on the map, or what to do when none has.
fn missing(map: &SiteMap, cx: &Cx) -> Option<El<App>> {
    let names: Vec<&str> = unplaced(map.site()).map(|b| b.name.as_str()).collect();
    if names.is_empty() {
        return None;
    }
    let mut said =
        format!("Not on the map: {}", names[..names.len().min(UNPLACED_SHOWN)].join(", "));
    if names.len() > UNPLACED_SHOWN {
        said += &format!(" and {} more", names.len() - UNPLACED_SHOWN);
    }
    said += if names.len() == 1 { ". Place it" } else { ". Place them" };
    said += " in the web app.";
    Some(plate(cx).key("map-missing").shrink(1.0).child(words(said, cx).max_lines(1)))
}

fn zoom_buttons(cx: &Cx) -> El<App> {
    let button = |key: &str, label: &str, glyph, factor: f64| {
        IconButton::new(key.to_string(), label, glyph)
            .size(ButtonSize::XSmall)
            .on_press(move |s: &mut App, a| s.on_map(a, |m| m.zoom(factor, None, true)))
            .build(cx)
    };
    let gap = 3.0;
    let t = cx.theme();
    col()
        .key("zoom")
        .role(Role::Group)
        .label("Zoom")
        .shrink(0.0)
        .pad(gap)
        .gap(gap)
        .fill(t.colors.raised)
        .border(1.0, t.colors.line)
        .radius(t.radii.small + gap)
        .child(button("zoom-in", "Zoom in", Builtin::Plus, 2.0))
        .child(button("zoom-out", "Zoom out", Builtin::Minus, 0.5))
}

pub fn map(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let frame = el()
        .size(canvas.w, canvas.h)
        .radius(t.radii.medium)
        .fill(t.colors.sunken)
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
    map.borrow_mut().show((canvas.w, canvas.h), cx.scale(), t.scheme.is_dark(), chosen);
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
        .fill(t.colors.sunken) // until its first frame
        .cursor(Cursor::Grab)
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
    let head = col()
        .absolute()
        .left(INSET)
        .top(INSET)
        .max_w(canvas.w - INSET * 2.0)
        .align(Align::Start)
        .gap(INSET / 2.0)
        .children(note)
        .children(missing(&m, cx));
    let foot = row()
        .absolute()
        .right(INSET)
        .bottom(INSET)
        .align(Align::End)
        .gap(INSET)
        .child(credits(cx).key("map-credits"))
        .child(zoom_buttons(cx));
    let trouble = m.trouble().map(|why| {
        let width = (canvas.w - 24.0).min(420.0);
        el().absolute()
            .top(INSET * 2.0 + 24.0 * 2.0 + INSET / 2.0) // under both lines of `head`
            .left((canvas.w - width) / 2.0)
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
