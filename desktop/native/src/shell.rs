//! What is round every screen: the bar at the top of the window with its tabs, and the rail of an
//! environment.

use std::sync::LazyLock;

use weft::motion::Motion;
use weft::prelude::*;
use weft::{Cross, Icon, Side, Size};
use weft_kit::{Button, Dropdown};

use crate::app::{App, Editor, Leave, Screen, Tab};
use crate::icons::art;
use crate::ui::{self, CARD, CONTROL, GAP};

/// The bar at the top of the window.
const BAR: f32 = 40.0;
pub const RAIL: f32 = 52.0;

static MARK: LazyLock<Icon> = LazyLock::new(|| {
    Icon::from_svg("digires", include_str!("../../../frontend/public/brand/digires.svg"))
        .expect("the brand is SVG")
});

/// The name of DigiRES beside its mark. Its dark letters are light on a dark page, as in
/// `digires-logo-art.tsx`.
static LOCKUP: LazyLock<[Icon; 2]> = LazyLock::new(|| {
    let art = include_str!("../../../frontend/public/brand/digires-full.svg");
    ["#141416", "#f5f5f7"].map(|ink| {
        Icon::from_svg("digires-full", &art.replace("#474748", ink)).expect("the brand is SVG")
    })
});

/// The name of DigiRES, 32 px high.
pub fn lockup(cx: &Cx) -> El<App> {
    let (w, h) = (130.0, 32.0);
    let art = LOCKUP[usize::from(cx.is_dark())].clone();
    // An icon is a square with the drawing in its middle.
    let art = icon(art).size(w).original_colors().label("DigiRES").el();
    el().size(w, h).shrink(0.0).child(art.absolute().left(0.0).top((h - w) / 2.0))
}

/// The room a screen has under the bar.
pub fn room(cx: &Cx) -> Size {
    let (w, h) = cx.size();
    Size::new(w - 2.0 * GAP, h - BAR - GAP)
}

/// The window: its bar over `screen`, which is as large as [`room`].
pub fn window(s: &App, screen: El<App>, cx: &Cx) -> El<App> {
    col().w_full().h_full().child(bar(s, cx)).child(row().w_full().pad_xy(GAP, 0.0).child(screen))
}

/// The part of the window its bar leaves empty, which still moves it.
pub fn bare_bar() -> El<App> {
    row().w_full().h(BAR).shrink(0.0).titlebar()
}

fn bar(s: &App, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let open = s.editor.as_ref();
    let place = |key: &str, words: &str, glyph: Icon, (at, to): (Screen, Leave)| {
        let on = s.screen == at;
        let picture = icon(glyph).size(14.0);
        let place = tab(on, cx)
            .key(key.to_string())
            .pad_xy(10.0, 0.0)
            .child(picture.color(if on { ui::chosen(t).ink } else { t.colors.text_body }).el())
            .child(tab_words(words, on, cx));
        ui::pressable(place, words, cx).selected(on).pressed_scale(0.97).on_press_with(
            move |s: &mut App, a| {
                if s.screen != at {
                    s.leave_when_saved(a, to);
                }
            },
        )
    };
    let home = (Screen::Environments, Leave::Environments);
    let home = place("home", "Home", Builtin::Home.into(), home);
    let log = (Screen::Activity, Leave::Activity);
    let log = place("activity", "Activity", art("history"), log);
    let files = (Screen::Datasets, Leave::Datasets);
    let files = place("datasets", "Datasets", art("database"), files);
    let plans = (Screen::Schedules, Leave::Schedules);
    let plans = place("schedules", "Schedules", art("calendar"), plans);
    let opened = open.map(|e| {
        let close = ui::tool("close", "Close", Builtin::Close, cx, |b| {
            b.on_press(|s: &mut App, a| s.leave_when_saved(a, Leave::Environments))
        });
        tab(true, cx)
            .key(format!("tab-{}", e.id))
            // As far from the end as from the top and the bottom, the line included.
            .pad_edges(weft::Edges { left: 10.0, right: 3.0, top: 0.0, bottom: 0.0 })
            .max_w(240.0)
            .child(tab_words(&e.name, true, cx).min_w(0.0).shrink(1.0).tooltip_when_cut())
            .child(close.size(20.0, 20.0).radius(4.0))
    });
    row()
        .w_full()
        .h(BAR)
        .shrink(0.0)
        .titlebar()
        .align(Align::Center)
        .gap(NEAR_TAB)
        .pad_start(GAP.max(cx.titlebar_inset().leading))
        .pad_end(GAP)
        .child(icon(MARK.clone()).size(18.0).original_colors().el())
        .child(el().size(1.0, 14.0).shrink(0.0).fill(t.colors.line_strong))
        .child(home)
        .child(log)
        .child(files)
        .child(plans)
        .children(opened)
        .child(el().grow(1.0))
        .child(account(s, cx))
}

const NEAR_TAB: f32 = 6.0;

fn tab(on: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let tab = row().h(CONTROL).align(Align::Center).gap(6.0).radius(8.0);
    if on {
        tab.fill(t.colors.raised).border(1.0, t.colors.line)
    } else {
        tab.border(1.0, Color::TRANSPARENT).hover_fill(ui::wash(t)).animate(Motion::ease(0.1))
    }
}

fn tab_words(words: &str, on: bool, cx: &Cx) -> El<App> {
    let words = ui::label(words, cx).max_lines(1);
    if on { words.color(cx.theme().colors.text_strong) } else { words }
}

/// `DE` of `demo@digires.eu`, `AB` of `ada.byron@tue.nl`.
fn initials(email: &str) -> String {
    let name = email.split('@').next().unwrap_or_default();
    let parts: Vec<&str> = name.split(['.', '-', '_']).filter(|p| !p.is_empty()).collect();
    let letters: String = match parts.as_slice() {
        [first, .., last] => first.chars().take(1).chain(last.chars().take(1)).collect(),
        _ => name.chars().take(2).collect(),
    };
    letters.to_uppercase()
}

fn account(s: &App, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let face = row()
        .size(CONTROL, CONTROL)
        .center()
        .radius(CONTROL / 2.0)
        .fill(t.colors.sunken)
        .border(1.0, t.colors.line)
        .hover_border(t.colors.line_strong)
        .child(ui::label(initials(&s.email), cx));
    let leave =
        Button::new("sign-out", "Sign out").icon(Builtin::LogOut).on_press(|s: &mut App, a| {
            s.account = false;
            s.leave_when_saved(a, Leave::SignIn);
        });
    let inside = col()
        .gap(ui::PART)
        .child(ui::label(s.email.clone(), cx))
        .child(ui::second_button(leave, cx).w_full());
    Dropdown::custom("account", "Account", face)
        .panel(inside)
        .open(s.account)
        .on_open(|s: &mut App, open| s.account = open)
        .placement(Side::Bottom, Cross::End)
        .build(cx)
}

/// The places of an environment, down its left side.
pub fn rail(e: &Editor, high: f32, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let runs = e.tab == Tab::Experiments;
    let place = |key: &str, words: &str, glyph: &str, on: bool| {
        let hue = ui::chosen(t);
        let place =
            row().key(key.to_string()).w_full().h(36.0).shrink(0.0).center().radius(8.0).child(
                icon(art(glyph)).size(16.0).color(if on { hue.ink } else { c.text_body }).el(),
            );
        let place = ui::pressable(place, words, cx).selected(on).tooltip(words);
        if on {
            place.fill(hue.fill).border(1.0, hue.line)
        } else {
            place.border(1.0, Color::TRANSPARENT).hover_fill(ui::wash(t))
        }
    };
    let mark = ui::Hue { fill: c.accent, line: c.accent, ink: c.on_accent };
    col()
        .key("rail")
        .role(Role::Group)
        .label("Environment")
        .absolute()
        .left(GAP)
        .top(GAP)
        .size(RAIL, high - 2.0 * GAP)
        // 8 px from the edge, the line included.
        .pad(7.0)
        .gap(2.0)
        .align(Align::Center)
        .radius(CARD)
        .fill(c.raised)
        .border(1.0, c.line)
        .child(ui::tile(Builtin::Cube, CONTROL, 14.0, mark).tooltip(e.name.clone()))
        .child(ui::across(cx).margin_xy(0.0, 6.0))
        .child(
            col()
                .w_full()
                .gap(2.0)
                .hover_group()
                .child(place("to-system", "Energy system", "building", !runs).on_press_with(
                    |s: &mut App, a| {
                        let map = s.editor.as_ref().is_some_and(|e| e.on_the_map);
                        if map { s.show_map(a) } else { s.show_diagram() }
                    },
                ))
                .child(
                    place("to-experiments", "Experiments", "runs", runs)
                        .on_press(App::show_experiments),
                ),
        )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_person_is_two_letters() {
        assert_eq!(
            ["demo@digires.eu", "ada.byron@tue.nl", "x@y.z", ""].map(initials),
            ["DE", "AB", "X", ""]
        );
    }
}
