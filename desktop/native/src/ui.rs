//! The look of the web app: its tokens (`frontend/app/globals.css`) and the parts its screens are
//! made of (`docs/DESIGN-RULES.md`). weft's own controls are drawn with them too.

use std::rc::Rc;

use weft::motion::Motion;
use weft::prelude::*;
use weft::{Cursor, Icon, Placement, Shadow, Size, Transition};
use weft_kit::{
    Background, Button, ButtonSize, ButtonVariant, DotsLayer, IconButton, InputSize, Segment,
    SegmentTrack, Select, TextInput, Tone,
};

use crate::app::App;
use crate::icons::art;

/// Between the edge of a surface and what floats on it, and between floating things.
pub const GAP: f32 = 10.0;
/// Between the cards of a page and the parts of a panel.
pub const PART: f32 = 12.0;
/// From a field or a button to the next one.
pub const NEAR: f32 = 8.0;
/// A control: a button, a field.
pub const CONTROL: f32 = 28.0;
/// The corner of a control, and of a card.
const ROUND: f32 = 8.0;
pub const CARD: f32 = 12.0;

fn pick(t: &Theme, light: u32, dark: u32) -> Color {
    Color::hex(if t.scheme.is_dark() { dark } else { light })
}

/// The colours, corners and type of the web app.
pub fn theme(scheme: Scheme) -> Theme {
    let dark = scheme.is_dark();
    let mut t = if dark { Theme::dark() } else { Theme::light() };
    t = t.with_accent(Color::hex(if dark { 0x118348 } else { 0x0d7a42 }));
    let pick = |light, night| Color::hex(if dark { night } else { light });
    let veil = |light, white: f32| {
        if dark { Color::WHITE.with_alpha(white) } else { Color::hex(light) }
    };
    let c = &mut t.colors;
    c.page = pick(0xf2f2f4, 0x0c0c0c);
    c.raised = pick(0xffffff, 0x171717);
    c.sunken = pick(0xf3f3f5, 0x242424);
    c.overlay = pick(0xffffff, 0x1c1c1c);
    c.text_strong = pick(0x141416, 0xf5f5f7);
    c.text_body = pick(0x55555d, 0xaeaeb2);
    c.text_muted = pick(0x67676e, 0x8e8e93);
    c.text_faint = pick(0x8e8e96, 0x6e6e73);
    c.line = veil(0xe6e6ea, 0.095);
    c.line_strong = veil(0xd1d1d8, 0.18);
    c.accent_hover = pick(0x0a6536, 0x0e703d);
    c.danger = pick(0xdc2626, 0xf87171);
    c.warning = pick(0xd97706, 0xf59e0b);
    c.success = pick(0x16a34a, 0x22c55e);
    // One name: weft does not split a list. What the font lacks the system's font draws.
    t.text.family_text = "Be Vietnam Pro";
    for (size, px, line) in [
        (&mut t.text.xs, 11.0, 15.0),
        (&mut t.text.sm, 13.0, 19.0),
        (&mut t.text.md, 13.0, 19.0),
        (&mut t.text.lg, 16.0, 22.0),
        (&mut t.text.xl, 20.0, 26.0),
    ] {
        (size.size, size.line) = (px, line);
    }
    (t.text.menu, t.text.select, t.text.tooltip) = (11.0, 11.0, 11.0);
    (t.radii.small, t.radii.medium, t.radii.large) = (6.0, CARD, 16.0);
    let none = Shadow::new(0.0, 0.0, 0.0, 0.0, Color::TRANSPARENT);
    // weft makes the veil behind a dialog out of the highest shadow.
    (t.shadows.low, t.shadows.mid, t.shadows.high) = (none, none, none);
    t
}

/// The surface that cards and the diagram lie on.
pub fn canvas(t: &Theme) -> Color {
    pick(t, 0xf7f7f8, 0x111111)
}

/// A line inside a card: fainter than the one round it.
pub fn hairline(t: &Theme) -> Color {
    if t.scheme.is_dark() { Color::WHITE.with_alpha(0.06) } else { Color::hex(0xefeff2) }
}

/// What lies over a row under the pointer.
pub fn wash(t: &Theme) -> Color {
    if t.scheme.is_dark() { Color::WHITE.with_alpha(0.055) } else { Color::BLACK.with_alpha(0.04) }
}

/// The fill, the line and the ink of what is chosen. The accent itself is a fill, too dark to
/// read on a dark page.
pub fn chosen(t: &Theme) -> Hue {
    if t.scheme.is_dark() {
        Hue {
            fill: Color::hex(0x118348).with_alpha(0.18),
            line: Color::hex(0x30bf74).with_alpha(0.30),
            ink: Color::hex(0x30bf74),
        }
    } else {
        Hue {
            fill: Color::hex(0xeaf6ee),
            line: Color::hex(0x0d7a42).with_alpha(0.24),
            ink: Color::hex(0x0b6b3a),
        }
    }
}

/// The colours of a thing that is of one kind or in one state.
#[derive(Clone, Copy)]
pub struct Hue {
    pub fill: Color,
    pub line: Color,
    pub ink: Color,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tint {
    Plain,
    Success,
    Warning,
    Danger,
    Info,
    Violet,
}

impl Tint {
    pub fn hue(self, t: &Theme) -> Hue {
        let dark = t.scheme.is_dark();
        let (base, ink) = match self {
            Tint::Plain => {
                let c = &t.colors;
                return Hue { fill: c.raised, line: c.line, ink: c.text_body };
            }
            Tint::Success => ([0x16a34a, 0x4ade80], [0x0e7a3b, 0x4ade80]),
            Tint::Warning => ([0xf59e0b, 0xfbbf24], [0xb45309, 0xfcd34d]),
            Tint::Danger => ([0xe11d48, 0xf87171], [0xb91c1c, 0xfca5a5]),
            Tint::Info => ([0x2563eb, 0x60a5fa], [0x2563eb, 0x93c5fd]),
            Tint::Violet => ([0x7c3aed, 0xa78bfa], [0x7c3aed, 0xc4b5fd]),
        };
        let (base, ink) = (Color::hex(base[usize::from(dark)]), Color::hex(ink[usize::from(dark)]));
        Hue {
            fill: t.colors.raised.lerp(base, if dark { 0.15 } else { 0.12 }),
            line: base.with_alpha(0.26),
            ink,
        }
    }
}

// ---- Words ----

fn said(words: impl Into<String>, of: weft::TextSize, weight: u16, ink: Color) -> El<App> {
    text(words.into()).font_size(of.size).weight(weight).color(ink)
}

/// The name of a page.
pub fn title(words: impl Into<String>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    said(words, t.text.lg, t.text.weight.semibold, t.colors.text_strong).role(Role::Heading)
}

/// The name of a card or of a thing in it.
pub fn name(words: impl Into<String>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    said(words, t.text.sm, t.text.weight.semibold, t.colors.text_strong)
}

pub fn prose(words: impl Into<String>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    said(words, t.text.sm, t.text.weight.regular, t.colors.text_body)
}

/// The name of a field or of a figure.
pub fn label(words: impl Into<String>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    said(words, t.text.xs, t.text.weight.medium, t.colors.text_body)
}

pub fn note(words: impl Into<String>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    said(words, t.text.xs, t.text.weight.regular, t.colors.text_muted)
}

// ---- Controls ----

/// A part of the view that is drawn with a theme of its own.
fn tuned(cx: &Cx, change: impl FnOnce(&mut Theme), build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    let mut t = cx.theme().clone();
    change(&mut t);
    cx.themed(&Rc::new(t), build)
}

/// One of weft's charts. It fades the lines of the theme, which are clear already in the dark, by
/// an opacity of its own, so it gets them as they look on a card.
pub fn chart(cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    let solid = |t: &mut Theme| {
        let c = &mut t.colors;
        for line in [&mut c.line, &mut c.line_strong] {
            *line = c.raised.lerp(Color { a: 1.0, ..*line }, line.a);
        }
    };
    tuned(cx, solid, build)
}

/// weft's buttons at the size of the web's.
pub fn small(cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    tuned(
        cx,
        |t| {
            t.text.sm = t.text.xs;
            t.radii.small = ROUND;
            t.spacing.s2 = 10.0;
        },
        build,
    )
}

/// weft's row of choices at the size of the web's.
pub fn choices(cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    tuned(cx, |t| t.text.sm = t.text.xs, build)
}

pub fn button(b: Button<App>, cx: &Cx) -> El<App> {
    small(cx, |cx| b.size(ButtonSize::Compact).build(cx))
}

/// A button for the other things: white with a line round it, where a [`button`] is green. `build`
/// makes one of weft's that is [`ButtonVariant::Secondary`].
pub fn second(cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    let c = &cx.theme().colors;
    let (line, over) = (c.line, c.line_strong);
    small(cx, |cx| tuned(cx, |t| t.colors.sunken = t.colors.raised, build))
        .border(1.0, line)
        .hover_border(over)
}

/// The face of a [`second`] that opens a menu, for weft's [`Dropdown::custom`].
///
/// [`Dropdown::custom`]: weft_kit::Dropdown::custom
pub fn second_face(words: &str, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let down = icon(Builtin::ChevronDown).size(14.0).color(c.text_body).el();
    row()
        .h(CONTROL)
        .pad_xy(PART - 2.0, 0.0)
        .gap(6.0)
        .align(Align::Center)
        .radius(ROUND)
        .fill(c.raised)
        .border(1.0, c.line)
        .hover_fill(c.raised.mix(c.text_strong, 0.04))
        .hover_border(c.line_strong)
        .child(label(words, cx).color(c.text_strong))
        .child(down)
}

/// The face of a [`second`] that is only a picture, for the same.
pub fn second_picture(glyph: &str, cx: &Cx) -> El<App> {
    let c = &cx.theme().colors;
    row()
        .size(CONTROL, CONTROL)
        .center()
        .radius(ROUND)
        .fill(c.raised)
        .border(1.0, c.line)
        .hover_fill(c.raised.mix(c.text_strong, 0.04))
        .hover_border(c.line_strong)
        .child(icon(art(glyph)).size(14.0).color(c.text_body).el())
}

pub fn second_button(b: Button<App>, cx: &Cx) -> El<App> {
    second(cx, |cx| b.variant(ButtonVariant::Secondary).size(ButtonSize::Compact).build(cx))
}

/// A button that is only a picture, and says what it does when the pointer rests on it.
pub fn tool(
    key: impl Into<String>,
    does: &str,
    glyph: impl Into<Icon>,
    cx: &Cx,
    finish: impl FnOnce(IconButton<App>) -> IconButton<App>,
) -> El<App> {
    let b = IconButton::new(key.into(), does, glyph).size(ButtonSize::Compact).tone(Tone::Neutral);
    small(cx, |cx| finish(b).build(cx)).tooltip(does)
}

/// A field of weft's with the web's look: filled and without a line, until the person is in it.
/// `key` is the field's, and `words` the size of what is typed.
pub fn field(key: &str, words: f32, cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    area(key, words, cx, build).h(CONTROL)
}

/// A [`field`] as high as what is typed in it.
pub fn area(key: &str, words: f32, cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    let within = cx.focus_within(key);
    tuned(
        cx,
        |t| {
            let c = &mut t.colors;
            if !within {
                c.raised = c.sunken;
            }
            c.accent = chosen_line(t.scheme);
            (c.line_strong, c.text_faint) = (Color::TRANSPARENT, Color::TRANSPARENT);
            // weft types a pixel smaller than this.
            t.text.sm.size = words + 1.0;
            t.radii.small = ROUND - 4.0;
        },
        build,
    )
}

/// weft's list of choices with the look of a [`field`]. Its list keeps the colours of the page.
pub fn select(words: f32, open: bool, cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    let t = cx.theme();
    let line = if open { chosen_line(t.scheme) } else { Color::TRANSPARENT };
    tuned(
        cx,
        |t| {
            t.text.sm.size = words + 1.0;
            t.radii.small = ROUND - 4.0;
        },
        build,
    )
    .h(CONTROL)
    .fill(t.colors.sunken)
    .border(1.0, line)
    .hover_border(line)
    // What is chosen begins where what is typed in a field does.
    .pad_start(8.0)
}

/// A field that looks for something: no line comes round it while the person types.
pub fn search(key: &str, cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    let quiet = cx.theme().colors.sunken;
    field(key, 11.0, cx, |cx| {
        let none = Color::TRANSPARENT;
        build(cx).fill(quiet).border(1.0, none).hover_border(none)
    })
}

/// A small [`search`] field over a list.
pub fn find(
    key: &'static str,
    name: &str,
    words: &str,
    cx: &Cx,
    change: impl Fn(&mut App, &mut Act, String) + 'static,
) -> El<App> {
    let field = search(key, cx, |cx| {
        TextInput::new(key, name, words)
            .placeholder("Search")
            .size(InputSize::Small)
            .leading_icon(Builtin::Search)
            .clearable(true)
            .on_change(change)
            .build(cx)
            .pad_end(1.0)
    });
    field.w(200.0).shrink(1.0)
}

/// A small list of names that what is under it is chosen with.
pub struct Picker<'a> {
    pub key: &'static str,
    pub name: &'static str,
    pub names: Vec<&'a str>,
    /// The place of the one that is chosen.
    pub at: usize,
    pub open: bool,
}

impl Picker<'_> {
    pub fn build(
        self,
        cx: &Cx,
        on_open: impl Fn(&mut App, bool) + 'static,
        choose: impl Fn(&mut App, usize) + 'static,
    ) -> El<App> {
        let list = select(cx.theme().text.xs.size, self.open, cx, |cx| {
            let select = Select::new(self.key, self.name)
                .selected(Some(self.at))
                .open(self.open)
                .on_open(on_open)
                .on_choose(choose);
            self.names.into_iter().fold(select, |select, name| select.option(name)).build(cx)
        });
        list.w(128.0).shrink(1.0)
    }
}

/// weft's board with the dots of a [`frame`].
pub fn on_canvas(cx: &Cx, build: impl FnOnce(&Cx) -> El<App>) -> El<App> {
    tuned(
        cx,
        |t| {
            let dots = pick(t, 0xcccccd, 0x333333);
            t.colors.sunken = canvas(t);
            t.colors.text_faint = dots;
        },
        build,
    )
}

/// One of a [`switch`]: what it is called, and its picture.
pub type Way = (&'static str, &'static str);

/// Pictures of which one is chosen. It is as wide as a [`strip`].
pub fn switch(
    key: &str,
    words: &str,
    ways: &[Way],
    now: usize,
    upright: bool,
    cx: &Cx,
    go: fn(&mut App, &mut Act, usize),
) -> El<App> {
    let t = cx.theme();
    let mut track = SegmentTrack::new(key.to_string(), words)
        .role(Role::RadioGroup)
        .size(ButtonSize::Compact)
        .vertical(upright)
        .selected(Some(now));
    for (i, (_, glyph)) in ways.iter().enumerate() {
        let ink = if i == now { chosen(t).ink } else { t.colors.text_body };
        track = track.segment(Segment::new("").lead(icon(art(glyph)).size(14.0).color(ink).el()));
    }
    let floating = {
        let mut t = t.clone();
        let c = &mut t.colors;
        std::mem::swap(&mut c.raised, &mut c.sunken);
        c.overlay = c.raised;
        Rc::new(t)
    };
    let build = |cx: &Cx| {
        track.build_with(cx, |i, cell| {
            cell.key(format!("{key}:{i}"))
                .role(Role::Radio)
                .label(ways[i].0)
                .tooltip(ways[i].0)
                .checked(i == now)
                .a11y_position(i, ways.len())
                .size(24.0, 24.0)
                .justify(Justify::Center)
                .focusable()
                .on_press_with(move |s: &mut App, a| go(s, a, i))
        })
    };
    cx.themed(&floating, build).shrink(0.0)
}

fn chosen_line(scheme: Scheme) -> Color {
    Color::hex(if scheme.is_dark() { 0x1aa35b } else { 0x129450 })
}

/// What something is about, in a field of its own in a dialog.
pub fn told(label: &str, words: &str, cx: &Cx) -> El<App> {
    col()
        .w_full()
        .pad_xy(PART, NEAR)
        .radius(8.0)
        .fill(cx.theme().colors.sunken)
        .child(note(label, cx))
        .child(name(words, cx).max_lines(6).tooltip_when_cut())
}

/// A field under its name.
pub fn labelled(words: &str, control: El<App>, cx: &Cx) -> El<App> {
    col().gap(6.0).child(label(words, cx)).child(control)
}

// ---- Surfaces ----

/// A thing of its own on the canvas, with one line round it.
pub fn card(cx: &Cx) -> El<App> {
    let t = cx.theme();
    col().radius(CARD).fill(t.colors.raised).border(1.0, t.colors.line)
}

/// A few buttons that belong together, floating.
pub fn strip(upright: bool, buttons: impl IntoIterator<Item = El<App>>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    // 2 px from the edge, the line of 1 px included.
    let corner = ROUND - 2.0;
    (if upright { col() } else { row() })
        .shrink(0.0)
        .pad(1.0)
        .gap(2.0)
        .radius(ROUND)
        .fill(t.colors.raised)
        .border(1.0, t.colors.line)
        .children(buttons.into_iter().map(|b| b.radius(corner)))
}

/// A picture on a small tile.
pub fn tile(glyph: impl Into<Icon>, side: f32, picture: f32, hue: Hue) -> El<App> {
    row()
        .size(side, side)
        .shrink(0.0)
        .center()
        .radius(if side < CONTROL { 6.0 } else { ROUND })
        .fill(hue.fill)
        .child(icon(glyph).size(picture).color(hue.ink).el())
}

/// The fill and the line of what a file is held `over`, or is not.
fn held(over: bool, t: &Theme) -> (Color, Color) {
    if over {
        (chosen(t).fill, chosen_line(t.scheme))
    } else {
        (t.colors.sunken, Color::TRANSPARENT)
    }
}

/// Where a file can be dropped, or chosen with a press. A file is held `over` it.
pub fn drop_place(key: &str, words: &str, takes: &str, over: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let (fill, line) = held(over, t);
    let picture = Hue { fill: t.colors.raised, ink: chosen(t).ink, ..quiet(t) };
    let place = col()
        .key(key.to_string())
        .w_full()
        .pad_xy(PART, 24.0)
        .gap(PART)
        .align(Align::Center)
        .radius(CARD)
        .fill(fill)
        .border(1.0, line)
        .pressed_scale(0.99)
        .animate(Motion::ease(0.12))
        .child(tile(art("cloud-upload"), CONTROL, 16.0, picture))
        .child(col().gap(3.0).align(Align::Center).child(name(words, cx)).child(note(takes, cx)));
    let place = if over { place } else { place.hover_border(t.colors.line_strong) };
    pressable(place, words, cx)
}

/// A file that was chosen, with its size and the button that takes it away.
pub fn file(words: &str, size: String, over: bool, away: El<App>, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let (fill, line) = held(over, t);
    let picture = Hue { fill: t.colors.raised, ..quiet(t) };
    // The line of 1 px is a part of the inset.
    row()
        .w_full()
        .pad(3.0)
        .gap(NEAR)
        .align(Align::Center)
        .radius(CARD)
        .fill(fill)
        .border(1.0, line)
        .animate(Motion::ease(0.12))
        .child(tile(art("file-text"), CONTROL, 16.0, picture))
        .child(name(words, cx).grow(1.0).w(0.0).max_lines(1).tooltip_when_cut())
        .child(note(size, cx).max_lines(1))
        .child(away)
}

/// The quiet colours of a [`tile`].
pub fn quiet(t: &Theme) -> Hue {
    Hue { fill: t.colors.sunken, line: t.colors.line, ink: t.colors.text_body }
}

/// What a [`badge`] has before its words.
pub enum Mark {
    Nothing,
    Dot,
    Picture(&'static str),
}

pub fn badge(words: impl Into<String>, tint: Tint, mark: Mark, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let hue = tint.hue(t);
    let mark = match mark {
        Mark::Nothing => None,
        Mark::Dot => Some(dot(hue.ink)),
        Mark::Picture(glyph) => Some(icon(art(glyph)).size(10.0).color(hue.ink).el()),
    };
    row()
        .h(18.0)
        .shrink(0.0)
        .pad_xy(7.0, 0.0)
        .gap(5.0)
        .align(Align::Center)
        .radius(9.0)
        .fill(hue.fill)
        .border(1.0, hue.line)
        .children(mark)
        .child(label(words, cx).color(hue.ink).max_lines(1))
}

fn dot(ink: Color) -> El<App> {
    el().size(6.0, 6.0).shrink(0.0).radius(3.0).fill(ink)
}

/// How many there are of a thing, after its name.
pub fn count(n: usize, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let words = label(n.to_string(), cx).color(t.colors.text_muted);
    row().h(18.0).pad_xy(6.0, 0.0).center().radius(5.0).fill(t.colors.sunken).child(words)
}

/// The name of a part of a panel, and a line to its end.
pub fn rule(words: &str, cx: &Cx) -> El<App> {
    let t = cx.theme();
    row()
        .w_full()
        .align(Align::Center)
        .gap(PART)
        .child(label(words, cx).role(Role::Heading).color(t.colors.text_muted))
        .child(el().h(1.0).grow(1.0).fill(hairline(t)))
}

/// A line across a card.
pub fn across(cx: &Cx) -> El<App> {
    el().w_full().h(1.0).shrink(0.0).fill(hairline(cx.theme()))
}

/// A figure: what it is, and what it says.
pub struct Figure {
    pub name: &'static str,
    pub value: String,
    pub about: Option<&'static str>,
    pub mark: Option<(&'static str, Tint)>,
}

/// Figures in one frame, `columns` in a row, with a line between them.
pub fn figures(all: Vec<Figure>, columns: usize, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let line = t.colors.line;
    let cells = all.into_iter().enumerate().map(|(i, f)| {
        let head = row()
            .w_full()
            .align(Align::Center)
            .gap(6.0)
            .children(f.mark.map(|(_, tint)| dot(tint.hue(t).ink)))
            .child(label(f.name, cx).grow(1.0).max_lines(1))
            .children(f.mark.map(|(glyph, _)| tile(art(glyph), 24.0, 14.0, quiet(t))));
        let edge = || el().absolute().left(0.0).top(0.0).fill(line);
        col()
            .min_w(0.0)
            .pad_xy(16.0, 14.0)
            .gap(4.0)
            .child(head)
            .child(title(f.value, cx).role(Role::Text).max_lines(1))
            .children(f.about.map(|words| note(words, cx).max_lines(1)))
            .children((i % columns > 0).then(|| edge().bottom(0.0).w(1.0)))
            .children((i >= columns).then(|| edge().right(0.0).h(1.0)))
    });
    el().w_full()
        .shrink(0.0)
        .clip()
        .grid(vec![Track::Fr(1.0); columns])
        .radius(CARD)
        .border(1.0, line)
        .children(cells)
}

/// The first card of a page: its name, what it is for, what can be done, and its figures.
pub fn head(
    named: El<App>,
    about: El<App>,
    does: Option<El<App>>,
    figures: Option<El<App>>,
    cx: &Cx,
) -> El<App> {
    let words = col().grow(1.0).w(0.0).gap(3.0).child(named).child(about);
    card(cx)
        .w_full()
        .shrink(0.0)
        .pad_xy(16.0, 14.0)
        .gap(PART)
        .child(row().w_full().gap(PART).child(words).children(does))
        .children(figures)
}

/// The first card of a page about one thing: the way `back`, its name, and what can be done.
pub fn head_of_one(
    back: El<App>,
    named: El<App>,
    about: String,
    does: impl IntoIterator<Item = El<App>>,
    figures: El<App>,
    cx: &Cx,
) -> El<App> {
    let about = prose(about, cx).w_full().max_lines(1).tooltip_when_cut();
    let words = col().grow(1.0).w(0.0).gap(3.0).child(named).child(about);
    let line = row()
        .w_full()
        .align(Align::Center)
        .gap(PART)
        .child(back.border(1.0, cx.theme().colors.line))
        .child(words)
        .child(row().shrink(0.0).gap(NEAR).children(does));
    card(cx).w_full().shrink(0.0).pad_xy(16.0, 14.0).gap(PART).child(line).child(figures)
}

/// The top of a card with a list: what is in it, how many, and what they are chosen with.
pub fn list_head(
    name_of: &str,
    n: Option<usize>,
    chosen_with: impl IntoIterator<Item = El<App>>,
    cx: &Cx,
) -> El<App> {
    row()
        .w_full()
        .pad(PART)
        .pad_start(PART + 4.0)
        .gap(GAP)
        .align(Align::Center)
        .child(name(name_of, cx))
        .children(n.map(|n| count(n, cx)))
        .child(el().grow(1.0))
        .children(chosen_with)
}

/// The columns of a list. Those from `ends` on end under one another.
pub struct Columns {
    pub tracks: Vec<Track>,
    pub ends: usize,
}

impl Columns {
    fn cells(&self, high: f32, what: impl IntoIterator<Item = El<App>>) -> El<App> {
        let cells = what.into_iter().enumerate().map(|(i, what)| {
            let cell = row().min_w(0.0).h(high).align(Align::Center).child(what);
            if i < self.ends { cell } else { cell.justify(Justify::End) }
        });
        el().w_full().grid(self.tracks.clone()).gap(PART).pad_xy(PART + 4.0, 0.0).children(cells)
    }

    pub fn line(&self, what: impl IntoIterator<Item = El<App>>) -> El<App> {
        self.cells(56.0, what)
    }

    /// The line with the names of the columns.
    pub fn names(&self, names: &[&str], cx: &Cx) -> El<App> {
        let names = names.iter().map(|name| label(*name, cx).max_lines(1));
        self.cells(36.0, names).fill(cx.theme().colors.sunken)
    }
}

/// The name of a thing in a list, over what is said of it.
pub fn named(words: &str, about: Option<String>, cx: &Cx) -> El<App> {
    let weight = cx.theme().text.weight.medium;
    let name = name(words, cx).weight(weight).w_full().max_lines(1).tooltip_when_cut();
    let about = about.map(|about| note(about, cx).w_full().max_lines(1).tooltip_when_cut());
    col().w_full().min_w(0.0).gap(3.0).child(name).children(about)
}

/// The surface that fills the window under its bar. What is on it is cut to its corners.
pub fn frame(size: Size, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let ink = if t.scheme.is_dark() {
        Color::WHITE.with_alpha(0.065)
    } else {
        Color::hex(0x141416).with_alpha(0.085)
    };
    let dots = DotsLayer { spacing: 20.0, radius: 0.8, color: Some(ink), opacity: 1.0 };
    let dots = Background::new("dots").size(size.w - 2.0, size.h - 2.0).dots(dots).build(cx);
    el().size(size.w, size.h)
        .shrink(0.0)
        .clip()
        .radius(CARD)
        .fill(canvas(t))
        .border(1.0, t.colors.line)
        .child(dots.absolute().left(0.0).top(0.0).ignore_pointer())
}

/// Cards under one another on a [`frame`], which scroll when there are more than fit.
pub fn page(key: &str, room: Size, cards: impl IntoIterator<Item = El<App>>) -> El<App> {
    col()
        .key(key.to_string())
        .size(room.w, room.h)
        .shrink(0.0)
        .scroll_y()
        // The line of the frame is the first pixel of the gap round them.
        .child(col().w_full().shrink(0.0).pad(GAP - 1.0).gap(PART).children(cards))
}

/// What opens and closes under a thing, `inner` while it is open.
pub fn fold(key: String, inner: Option<El<App>>) -> El<App> {
    let spring = Motion::spring_bouncy(0.24, 0.0);
    let come = Transition::fade(spring).offset(0.0, -4.0);
    let wrap = col().key(key).w_full().shrink(0.0).clip().ease_height(spring);
    wrap.children(inner.map(|inner| inner.enter(come).exit(Transition::fade(Motion::ease(0.1)))))
}

/// The arrow at the end of what opens and closes.
pub fn arrow(open: bool, cx: &Cx) -> El<App> {
    icon(Builtin::ChevronDown)
        .size(14.0)
        .color(cx.theme().colors.text_body)
        .el()
        .rotate(if open { 180.0 } else { 0.0 })
        .animate(Motion::spring_bouncy(0.24, 0.0))
}

/// A thing the pointer can press and the keyboard can reach.
pub fn pressable(what: El<App>, words: &str, cx: &Cx) -> El<App> {
    what.role(Role::Button)
        .label(words)
        .focusable()
        .focus_ring(cx.theme().colors.focus_ring)
        .cursor(Cursor::Pointer)
}

/// A dialog in the middle of the window: its head, what is asked, and its buttons.
pub struct Dialog<'a> {
    pub key: &'a str,
    pub name: &'a str,
    pub about: &'a str,
    pub glyph: &'static str,
    /// It asks about something that can not be undone.
    pub danger: bool,
    /// What has the focus when it opens.
    pub first: &'a str,
}

impl Dialog<'_> {
    pub fn build(
        self,
        body: El<App>,
        buttons: impl IntoIterator<Item = El<App>>,
        cx: &Cx,
        close: fn(&mut App),
    ) -> [El<App>; 2] {
        let t = cx.theme();
        let (w, h) = cx.size();
        let ease = Motion::ease(t.motion.normal);
        let veil = overlay()
            .key(format!("{}:veil", self.key))
            .passive()
            .placement(Placement::default().margin(0.0))
            .size(w, h)
            .fill(Color::BLACK.with_alpha(0.6))
            .enter(Transition::fade(ease))
            .exit(Transition::fade(Motion::ease(t.motion.fast)));
        let ink = if self.danger { t.colors.danger } else { chosen(t).ink };
        let hue = Hue { ink, ..quiet(t) };
        let head = row()
            .w_full()
            .shrink(0.0)
            .pad(20.0)
            .gap(PART)
            .child(tile(art(self.glyph), CONTROL, 16.0, hue))
            .child(
                col()
                    .grow(1.0)
                    .w(0.0)
                    .gap(3.0)
                    .child(name(self.name, cx).role(Role::Heading))
                    .child(note(self.about, cx).color(t.colors.text_body)),
            )
            .child(tool(format!("{}:close", self.key), "Close", Builtin::Close, cx, |b| {
                b.on_press(move |s: &mut App, _| close(s))
            }));
        let foot = row()
            .w_full()
            .shrink(0.0)
            .pad_xy(20.0, PART)
            .gap(NEAR)
            .justify(Justify::End)
            .radius_corners([0.0, 0.0, 15.0, 15.0])
            .fill(canvas(t))
            .children(buttons);
        let panel = overlay()
            .key(self.key.to_string())
            .role(Role::Dialog)
            .label(self.name)
            .modal()
            .initial_focus(self.first.to_string())
            .w(512.0)
            .max_w(w - 2.0 * PART)
            .radius(16.0)
            .fill(t.colors.raised)
            .border(1.0, t.colors.line)
            .enter(Transition::fade(ease).scale(0.97).offset(0.0, 6.0))
            .exit(Transition::fade(Motion::ease(t.motion.fast)).scale(0.97))
            .on_dismiss(close)
            .child(
                col()
                    .w_full()
                    .max_h(h - 2.0 * PART)
                    .child(head)
                    .child(across(cx))
                    .child(body.w_full().shrink(1.0).pad(20.0).scroll_y())
                    .child(across(cx))
                    .child(foot),
            );
        [veil, panel]
    }
}

/// Words in the middle of a card that has nothing else to show.
pub fn middle(what: El<App>) -> El<App> {
    col().w_full().h_full().align(Align::Center).justify(Justify::Center).child(what)
}
