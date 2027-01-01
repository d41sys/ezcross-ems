//! What each part of the network looks like on the canvas.

use weft::prelude::*;
use weft::{Path, Rect, TextAlign, path};

use crate::app::App;
use crate::diagram::{Part, Symbol};
use crate::ui::{Hue, Tint, chosen};

/// The two rings of a transformer, or the square of the grid with its hatching.
fn drawing(symbol: Symbol, ink: Color, quiet: Color, page: Color, width: f32) -> El<App> {
    let (w, h, outline, hatch) = match symbol {
        Symbol::Grid => {
            let side = 63.0;
            let mut hatch = Path::new();
            for i in 1..24 {
                let d = i as f32 * 5.25;
                hatch
                    .move_to(Point::new((d - side).max(0.0), d.min(side)))
                    .line_to(Point::new(d.min(side), (d - side).max(0.0)));
            }
            let edge = Path::rect(Rect::new(1.0, 1.0, side - 2.0, side - 2.0));
            (side, side, vec![edge], Some(hatch))
        }
        _ => {
            let ring = |y| Path::circle(Point::new(24.0, y), 23.0);
            (48.0, 89.0, vec![ring(24.0), ring(65.0)], None)
        }
    };
    let layer = |p: Path| {
        path(p).view_box(Rect::new(0.0, 0.0, w, h)).absolute().left(0.0).top(0.0).size(w, h)
    };
    let filled = hatch.is_none();
    el().size(w, h).children(hatch.map(|p| layer(p).path_stroke(quiet, 1.0))).children(
        outline.into_iter().map(|p| {
            let ring = layer(p).path_stroke(ink, width);
            if filled { ring.path_fill(page) } else { ring }
        }),
    )
}

/// The picture of a kind of asset, and its colours: `CHIP_COLORS` of the web's `building-node.tsx`.
pub fn tint_of(asset_type: &str, t: &Theme) -> (&'static str, Hue) {
    let (glyph, [light, dark], tint) = match asset_type {
        "SOLAR_PV" | "SOLAR_THERMAL" | "PV" => ("sun", [0xf2a60d, 0xf2c94c], Tint::Warning),
        "BATTERY" | "BESS" => ("battery", [0x2563eb, 0x3b82f6], Tint::Info),
        "HEAT_PUMP" | "HP" => ("thermometer", [0xdc2626, 0xf87171], Tint::Danger),
        "BOILER" | "CHP" | "Boiler" => ("flame", [0xea580c, 0xfb923c], Tint::Danger),
        "EV_CHARGER" | "EV" => ("car", [0x7c3aed, 0xa78bfa], Tint::Violet),
        _ => ("zap", [0x8e8e96, 0x8e8e93], Tint::Plain),
    };
    let base = Color::hex(if t.scheme.is_dark() { dark } else { light });
    let fill = t.colors.raised.lerp(base, 0.18);
    (glyph, Hue { fill, ..tint.hue(t) })
}

fn building(part: &Part, on: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    // The badges sit as far from the tile's edge below as at its sides, and their corners are
    // concentric with it, its line of 1 px included.
    let inset = t.radii.small;
    let green = chosen(t);
    let badge = |name: &&'static str| {
        let (_, hue) = tint_of(name, t);
        row()
            .w_full()
            .h(24.0)
            .shrink(0.0)
            .align(Align::Center)
            .justify(Justify::Center)
            .radius(inset)
            .fill(hue.fill)
            .child(text(*name).font_size(13.0).weight(t.text.weight.medium).color(hue.ink))
    };
    let tile = col()
        .w_full()
        .shrink(0.0)
        .align(Align::Center)
        .gap(4.0)
        .pad(inset)
        .radius(inset * 2.0 + 1.0)
        // Not the clear green of a list: lines pass under it.
        .fill(if on { c.raised.lerp(Color { a: 1.0, ..green.ink }, 0.09) } else { c.raised })
        .border(1.0, if on { green.line } else { c.line })
        .child(
            icon(Builtin::Building)
                .size(28.0)
                .color(if on { green.ink } else { c.text_strong })
                .el(),
        )
        .children(part.badges.iter().map(badge));
    col().align(Align::Center).gap(inset).child(tile).child(
        text(part.label.clone())
            .max_lines(2)
            .text_align(TextAlign::Center)
            .font_size(t.text.xs.size)
            .weight(t.text.weight.medium)
            .color(if on { green.ink } else { c.text_body }),
    )
}

pub fn symbol(part: &Part, on: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let ink = if on { chosen(t).ink } else { c.text_muted };
    match part.symbol {
        Symbol::Bus => el().radius(1.0).fill(ink),
        Symbol::Tap => el().radius(8.0).fill(c.raised).border(3.0, ink),
        Symbol::Building => building(part, on, cx),
        s => drawing(s, ink, c.line_strong, c.raised, if on { 2.5 } else { 2.0 }),
    }
}
