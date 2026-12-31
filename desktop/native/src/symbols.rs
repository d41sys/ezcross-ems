//! What each part of the network looks like on the canvas.

use weft::prelude::*;
use weft::{Path, Rect, TextAlign, path};

use crate::app::App;
use crate::diagram::{Part, Symbol};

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

/// The green of what is chosen: `--accent-text` of the web. The accent itself is a fill, too dark
/// to read on a dark page.
fn chosen_ink(t: &Theme) -> Color {
    if t.scheme.is_dark() { Color::hex(0x30bf74) } else { t.colors.accent }
}

fn building(part: &Part, chosen: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    // The badges sit as far from the tile's edge below as at its sides, and their corners are
    // concentric with it, its line of 1 px included.
    let inset = t.radii.small;
    let green = chosen_ink(t);
    let badge = |name: &&'static str| {
        let tint = match *name {
            "PV" => c.warning,
            "BESS" => c.accent,
            "HP" | "Boiler" => c.danger,
            _ => c.text_faint,
        };
        row()
            .w_full()
            .h(24.0)
            .shrink(0.0)
            .align(Align::Center)
            .justify(Justify::Center)
            .radius(inset)
            .fill(c.raised.lerp(tint, 0.2))
            .child(text(*name).font_size(13.0).weight(t.text.weight.medium).color(c.text_strong))
    };
    let tile = col()
        .w_full()
        .shrink(0.0)
        .align(Align::Center)
        .gap(4.0)
        .pad(inset)
        .radius(inset * 2.0 + 1.0)
        .fill(if chosen { c.raised.lerp(green, 0.14) } else { c.raised })
        .border(1.0, if chosen { green } else { c.line })
        .child(
            icon(Builtin::Building).size(28.0).color(if chosen { green } else { c.text_body }).el(),
        )
        .children(part.badges.iter().map(badge));
    col().align(Align::Center).gap(inset).child(tile).child(
        text(part.label.clone())
            .max_lines(2)
            .text_align(TextAlign::Center)
            .font_size(t.text.sm.size)
            .weight(t.text.weight.medium)
            .color(c.text_body),
    )
}

pub fn symbol(part: &Part, chosen: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let ink = if chosen { chosen_ink(t) } else { c.text_muted };
    match part.symbol {
        Symbol::Bus => el().radius(1.0).fill(ink),
        Symbol::Tap => el().radius(8.0).fill(c.raised).border(3.0, ink),
        Symbol::Building => building(part, chosen, cx),
        s => drawing(s, ink, c.line_strong, c.raised, if chosen { 2.5 } else { 2.0 }),
    }
}
