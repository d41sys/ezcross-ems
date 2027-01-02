//! The experiments of an open environment: the list of them, what came of one, and the form for a
//! new one.

use std::rc::Rc;

use weft::motion::Motion;
use weft::prelude::*;
use weft::{Date, Size};
use weft_kit::{
    Banner, Button, ButtonSize, Checkbox, CheckboxSize, DataTheme, DateFormat, EmptyState,
    InputSize, LineChart, LineReference, LineSeries, NumberInput, NumberModel, Segmented, Select,
    Spinner, TextInput, TimeAxis, Tone, ValueFormat,
};

use crate::api::{Experiment, Results, Status};
use crate::app::{App, Editor, Loaded};
use crate::compare::{self, CONSUMPTION, MEASURES, Measure, SUFFICIENCY};
use crate::details::number_of;
use crate::experiments::{DAY, Experiments, Form, Look, Span, Subject, WEEK, period};
use crate::export;
use crate::icons::art;
use crate::screens::{MONTHS, day};
use crate::ui::{self, Figure, GAP, Mark, NEAR, PART, Tint};

/// The simulation begins on a Monday, the first of January, of no year in particular: this is
/// one, 2018, in seconds since 1970.
pub const BEGINS: i64 = 1_514_764_800;
/// `--series-load`, `-pv`, `-grid`, `-battery` and `-soc` of the web app, in light and dark.
const DEMAND: [u32; 2] = [0xe15759, 0xff9d9a];
const SOLAR: [u32; 2] = [0xe0a912, 0xf1ce63];
const FROM_GRID: [u32; 2] = [0x4e79a7, 0xa0cbe8];
const TO_GRID: [u32; 2] = [0x59a14f, 0x8cd17d];
const CHARGE: [u32; 2] = [0xb07aa1, 0xd4a6c8];
/// What a chart has above and under its plot, with the room round it.
const ROUND_PLOT: f32 = 158.0;
const LEAST_PLOT: f32 = 86.0;
/// With less room than this the figures are in two rows.
const ONE_ROW: f32 = 860.0;
/// What the second row of figures takes.
const TWO_ROWS: f32 = 36.0;
/// With less room than this the days to look at are under the name.
const LOOKS_BESIDE: f32 = 1240.0;
/// What they take there.
const LOOKS: f32 = 40.0;
/// Less than this, in kWh, is what rounding leaves.
pub const NOTHING: f64 = 0.5;
pub const MONTH_DAYS: [usize; 12] = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

/// How many times what is there.
pub fn times(f: Option<f64>, cx: &Cx) -> String {
    format!("× {}", cx.number(f.unwrap_or(1.0), 2))
}

pub fn energy(kwh: f64, cx: &Cx) -> String {
    if kwh.abs() < 10_000.0 {
        format!("{} kWh", cx.number(kwh, 0))
    } else {
        format!("{} MWh", cx.number(kwh / 1000.0, 1))
    }
}

fn badge(status: Status, cx: &Cx) -> El<App> {
    let (words, tint) = match status {
        Status::Pending => ("Waiting", Tint::Warning),
        Status::Running => ("Running", Tint::Info),
        Status::Completed => ("Completed", Tint::Success),
        Status::Failed => ("Failed", Tint::Danger),
    };
    ui::badge(words, tint, Mark::Dot, cx)
}

/// The name of what it is of.
pub fn subject_of(one: &Experiment) -> &str {
    let name = one.building_name.as_ref().or(one.lec_name.as_ref());
    name.map_or("Community", String::as_str)
}

/// The experiments over a canvas of this size, the first `left` px of which are taken.
pub fn page(e: &Editor, canvas: Size, left: f32, cx: &Cx) -> El<App> {
    // What the line round the canvas leaves.
    let room = Size::new(canvas.w - left - 2.0, canvas.h - 2.0);
    let (key, cards) = match e.experiments.chosen() {
        Some(one) => (format!("experiment-page-{}", one.id), chosen(e, one, room, cx)),
        None if e.experiments.comparing && e.experiments.compared().len() > 1 => {
            ("compared-experiments".into(), compare::cards(e, room, cx))
        }
        None => ("experiments".into(), list(e, room, cx)),
    };
    let lost = e.experiments.lost.as_ref().map(|why| {
        let words = format!("{why} What is shown may be out of date.");
        notice("experiments-lost", &words, cx)
    });
    let page = ui::page(&key, room, lost.into_iter().chain(cards));
    ui::frame(canvas, cx).child(page.absolute().left(left).top(0.0))
}

/// What the person has to know of the figures under it.
pub fn notice(key: &str, words: &str, cx: &Cx) -> El<App> {
    el().w_full()
        .shrink(0.0)
        .radius(cx.theme().radii.medium)
        .fill(cx.theme().colors.raised)
        .child(Banner::new(key.to_string(), Tone::Warning, words).build(cx).w_full())
}

/// Something in the place of what is not there.
pub fn instead(what: El<App>) -> El<App> {
    el().w_full().h(260.0).shrink(0.0).child(ui::middle(what))
}

/// Says that only the totals are known.
pub fn no_hours(why: &str, cx: &Cx) -> El<App> {
    instead(
        EmptyState::new("no-hours", "No hourly results")
            .icon(Builtin::FlaskConical)
            .message(why)
            .build(cx),
    )
}

fn new_button(key: &str, cx: &Cx) -> El<App> {
    let new = Button::new(key.to_string(), "New experiment")
        .icon(Builtin::Plus)
        .on_press(|s: &mut App, _| s.new_experiment());
    ui::button(new, cx)
}

fn list(e: &Editor, room: Size, cx: &Cx) -> Vec<El<App>> {
    let x = &e.experiments;
    let known = matches!(x.list, Loaded::Ready(_));
    let count = |of: fn(Status) -> bool| {
        if !known {
            return "–".into();
        }
        x.all().iter().filter(|one| of(one.status)).count().to_string()
    };
    let figure = |name, value, about, glyph, tint| Figure {
        name,
        value,
        about: Some(about),
        mark: Some((glyph, tint)),
    };
    let figures = vec![
        figure("Total runs", count(|_| true), "In this environment", "runs", Tint::Info),
        figure(
            "Completed",
            count(|s| s == Status::Completed),
            "Ready to read",
            "circle-check",
            Tint::Success,
        ),
        figure(
            "In progress",
            count(Status::under_way),
            "Waiting or running",
            "play",
            Tint::Warning,
        ),
        figure("Failed", count(|s| s == Status::Failed), "Did not finish", "warning", Tint::Danger),
    ];
    let head = ui::head(
        ui::title("Experiments", cx),
        ui::prose(
            "See what a building or a community would do with its energy, with other panels or batteries.",
            cx,
        ),
        Some(new_button("add-experiment", cx)),
        Some(ui::figures(figures, if room.w < 640.0 { 2 } else { 4 }, cx)),
        cx,
    );
    let table = ui::card(cx).w_full().shrink(0.0);
    let body = match &x.list {
        Loaded::Loading => instead(Spinner::new("experiments", "Loading").build(cx)),
        Loaded::Failed(why) => instead(
            EmptyState::new("experiments-failed", "Experiments couldn't be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| {
                    s.experiments(|x| x.list = Loaded::Loading);
                    s.load_experiments();
                })
                .build(cx),
        ),
        Loaded::Ready(all) if all.is_empty() => instead(
            EmptyState::new("no-experiments", "No experiments yet")
                .icon(Builtin::FlaskConical)
                .message("Run one to see what a building or a community would do.")
                .build(cx),
        ),
        Loaded::Ready(all) => {
            return vec![head, table.children(rows(x, all, room, cx))];
        }
    };
    vec![head, table.child(body)]
}

/// The columns there is room for, each with its width and what it says.
type Column = (&'static str, Track, fn(&Experiment, &Cx) -> El<App>);

fn columns(room: f32) -> Vec<Column> {
    fn quiet(words: impl Into<String>, cx: &Cx) -> El<App> {
        ui::prose(words, cx).max_lines(1)
    }
    fn total(m: &Measure, one: &Experiment, cx: &Cx) -> El<App> {
        quiet(m.of(one).map_or("–".into(), |v| m.unit.write(v, cx)), cx)
    }
    let named: fn(&Experiment, &Cx) -> El<App> = |one, cx| {
        let t = cx.theme();
        col()
            .min_w(0.0)
            .shrink(1.0)
            .gap(2.0)
            .child(
                ui::name(one.name.clone(), cx)
                    .weight(t.text.weight.medium)
                    .max_lines(1)
                    .tooltip_when_cut(),
            )
            .child(ui::note(subject_of(one), cx).max_lines(1))
    };
    let mut all: Vec<(f32, Column)> = vec![
        (0.0, ("Experiment", Track::Fr(1.0), named)),
        (0.0, ("Status", Track::Px(112.0), |one, cx| row().child(badge(one.status, cx)))),
        (900.0, ("Solar", Track::Px(72.0), |one, cx| quiet(times(one.pv_factor, cx), cx))),
        (900.0, ("Battery", Track::Px(72.0), |one, cx| quiet(times(one.bess_factor, cx), cx))),
        (600.0, ("Period", Track::Px(72.0), |one, cx| quiet(period(one.horizon_hours), cx))),
        (740.0, ("Self-cons.", Track::Px(80.0), |one, cx| total(&CONSUMPTION, one, cx))),
        (740.0, ("Self-suff.", Track::Px(80.0), |one, cx| total(&SUFFICIENCY, one, cx))),
        (0.0, ("Created", Track::Px(96.0), |one, cx| quiet(day(&one.created_at), cx))),
    ];
    all.retain(|(least, _)| room >= *least);
    all.into_iter().map(|(_, column)| column).collect()
}

fn rows(x: &Experiments, all: &[Experiment], room: Size, cx: &Cx) -> Vec<El<App>> {
    let t = cx.theme();
    let query = x.query.trim();
    let picked = x.picked.len();
    let uncompared = x.uncompared();
    let compare = Button::new("compare", "Compare")
        .icon(art("layers"))
        .disabled(uncompared.is_some())
        .on_press(|s: &mut App, _| s.compare());
    let delete = Button::new("delete-picked", "Delete…")
        .icon(art("trash"))
        .disabled(picked == 0)
        .on_press(|s: &mut App, _| s.ask_to_delete_experiments());
    let hint = (room.w >= 740.0).then(|| {
        let words = uncompared.map_or_else(|| format!("{picked} chosen"), Into::into);
        ui::note(words, cx).max_lines(1)
    });
    let search = ui::search("find-experiment", cx, |cx| {
        TextInput::new("find-experiment", "Search experiments", query)
            .placeholder("Search")
            .size(InputSize::Small)
            .leading_icon(Builtin::Search)
            .clearable(true)
            .on_change(|s: &mut App, _, v| {
                s.experiments(|x| x.query = v);
            })
            .build(cx)
            .pad_end(1.0)
    });
    let head = row()
        .w_full()
        .pad(PART)
        .pad_start(PART + 4.0)
        .gap(GAP)
        .align(Align::Center)
        .child(ui::name("Runs", cx))
        .child(ui::count(all.len(), cx))
        .child(el().grow(1.0))
        .children(hint)
        .child(ui::second_button(compare, cx).shrink(0.0))
        .child(ui::second_button(delete, cx).shrink(0.0))
        .child(search.w(224.0).shrink(1.0));
    let columns = columns(room.w);
    let mut tracks = vec![Track::Px(16.0)];
    tracks.extend(columns.iter().map(|(_, track, _)| *track));
    // The arrow at the end of a line.
    tracks.push(Track::Px(14.0));
    let line = || el().w_full().grid(tracks.clone()).gap(PART).pad_xy(PART + 4.0, 0.0);
    let names = line().h(36.0).fill(t.colors.sunken).child(el()).children(
        columns
            .iter()
            .map(|(name, ..)| row().h(36.0).align(Align::Center).child(ui::label(*name, cx))),
    );
    let query = query.to_lowercase();
    let has = |one: &&Experiment| {
        [&one.name, subject_of(one)].iter().any(|words| words.to_lowercase().contains(&query))
    };
    let found: Vec<El<App>> = all
        .iter()
        .filter(has)
        .map(|one| {
            let (id, high) = (one.id, 56.0);
            let cell = |what: El<App>| row().min_w(0.0).h(high).align(Align::Center).child(what);
            let cells = columns.iter().map(|(_, _, what)| cell(what(one, cx)));
            let arrow = icon(Builtin::ChevronRight).size(14.0).color(t.colors.text_muted).el();
            let line = line()
                .key(format!("experiment-{id}"))
                .h(high)
                .hover_fill(ui::wash(t))
                .animate(Motion::ease(0.12))
                .child(picks(x, one, high, cx))
                .children(cells)
                .child(cell(arrow));
            ui::pressable(line, &one.name, cx).on_press(move |s: &mut App| s.choose_experiment(id))
        })
        .collect();
    let body = if found.is_empty() {
        instead(
            EmptyState::new("none-found", "No experiment matches")
                .icon(Builtin::Search)
                .message("Look for another name, building or community.")
                .build(cx),
        )
    } else {
        let lines = found.into_iter().enumerate().flat_map(|(i, line)| {
            let above = (i > 0).then(|| ui::across(cx));
            above.into_iter().chain([line])
        });
        // The last line keeps the corners of the card.
        col().w_full().clip().radius_corners([0.0, 0.0, 11.0, 11.0]).hover_group().children(lines)
    };
    vec![head, ui::across(cx), names, ui::across(cx), body]
}

/// The box that chooses an experiment, in a line `high` px high.
fn picks(x: &Experiments, one: &Experiment, high: f32, cx: &Cx) -> El<App> {
    let (id, on) = (one.id, x.picked.contains(&one.id));
    // A press beside the box is not one on the line.
    let beside = el().absolute().left(-PART - 4.0).top(0.0).w(40.0).h(high);
    let beside = beside.on_press(move |s: &mut App| {
        s.experiments(|x| x.pick(id, !on));
    });
    let pick = Checkbox::new(format!("pick-{id}"), format!("Choose {}", one.name))
        .size(CheckboxSize::Small)
        .hide_label()
        .state(on)
        .on_change(move |s: &mut App, _, to| {
            s.experiments(|x| x.pick(id, to.is_on()));
        })
        .build(cx);
    row().h(high).align(Align::Center).child(beside).child(pick)
}

/// What can be done with the one that is looked at.
fn actions(x: &Experiments, one: &Experiment, cx: &Cx) -> Vec<El<App>> {
    let compare = x.before(one).map(|before| {
        let words = format!("Compare with the one before, “{}”", before.name);
        let compare = Button::new("compare-before", "Compare").icon(art("layers"));
        let compare = compare.on_press(|s: &mut App, _| s.compare_with_before());
        ui::second_button(compare, cx).tooltip(words)
    });
    let again = (!one.status.under_way()).then(|| {
        let again = Button::new("run-again", "Run again…").icon(art("play"));
        ui::second_button(again.on_press(|s: &mut App, _| s.run_again()), cx)
    });
    let delete = Button::new("delete-experiment", "Delete…")
        .icon(art("trash"))
        .on_press(|s: &mut App, _| s.ask_to_delete_experiments());
    let delete = ui::second_button(delete, cx);
    let all = [compare, again, export::button(x, cx), Some(delete)];
    all.into_iter().flatten().map(|button| button.shrink(0.0)).collect()
}

/// What came of one.
fn chosen(e: &Editor, one: &Experiment, room: Size, cx: &Cx) -> Vec<El<App>> {
    let results = match e.experiments.results.get(&one.id) {
        Some(Loaded::Ready(results)) if one.status == Status::Completed => Some(results),
        _ => None,
    };
    let all = results.map_or(0, |r| r.hours.demand.len());
    let wide = room.w >= ONE_ROW;
    let looks = (all > DAY).then(|| looks(e.experiments.look, all, cx));
    let mut about = vec![
        subject_of(one).to_string(),
        period(one.horizon_hours),
        format!("solar {}", times(one.pv_factor, cx)),
        format!("battery {}", times(one.bess_factor, cx)),
    ];
    about.extend(one.power_contract_kw.map(|kw| format!("up to {} kW", cx.number(kw, 0))));
    let back = ui::tool("all-experiments", "All experiments", Builtin::ArrowLeft, cx, |b| {
        b.on_press(|s: &mut App, _| {
            s.experiments(|x| x.chosen = None);
        })
    })
    .border(1.0, cx.theme().colors.line);
    let named = row()
        .w_full()
        .gap(NEAR)
        .align(Align::Center)
        .child(
            ui::title(one.name.clone(), cx).min_w(0.0).shrink(1.0).max_lines(1).tooltip_when_cut(),
        )
        .child(badge(one.status, cx));
    let words = col()
        .grow(1.0)
        .w(0.0)
        .gap(3.0)
        .child(named)
        .child(ui::prose(about.join(" · "), cx).max_lines(1).tooltip_when_cut());
    let actions = actions(&e.experiments, one, cx);
    let (beside, under) = if room.w >= LOOKS_BESIDE { (looks, None) } else { (None, looks) };
    let figures = figures(one, wide, cx);
    let tall = match figures.is_some() {
        true if wide => 84.0,
        true => 84.0 + TWO_ROWS,
        false => 0.0,
    };
    let tall = tall + if under.is_some() { LOOKS } else { 0.0 };
    let head = ui::card(cx)
        .w_full()
        .shrink(0.0)
        .pad_xy(16.0, 14.0)
        .gap(PART)
        .child(
            row()
                .w_full()
                .align(Align::Center)
                .gap(PART)
                .child(back)
                .child(words)
                .children(beside)
                .children(actions),
        )
        .children(under)
        .children(figures);

    let waiting = |words: &str| {
        instead(
            col()
                .align(Align::Center)
                .gap(PART)
                .child(Spinner::new("under-way", words).build(cx))
                .child(ui::prose(words, cx)),
        )
    };
    let body = match (one.status, e.experiments.results.get(&one.id)) {
        (Status::Pending, _) => waiting("Waiting for its turn"),
        (Status::Running, _) => waiting("Running"),
        (Status::Failed, _) => instead(
            EmptyState::new("experiment-failed", "It did not finish")
                .icon(Builtin::CircleAlert)
                .message(one.error_message.as_deref().unwrap_or("The server doesn't say why."))
                .build(cx),
        ),
        (Status::Completed, None | Some(Loaded::Loading)) => waiting("Reading the results"),
        (Status::Completed, Some(Loaded::Failed(why))) => instead(
            EmptyState::new("results-failed", "The results couldn't be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| s.read_results_again())
                .build(cx),
        ),
        (Status::Completed, Some(Loaded::Ready(_))) if all == 0 => {
            no_hours("The hours of this experiment were not kept.", cx)
        }
        (Status::Completed, Some(Loaded::Ready(r))) => {
            let unmet = (r.unmet > NOTHING).then(|| {
                format!(
                    "{} of demand was above the grid limit and isn't supplied. \
                     Self-sufficiency counts it as met without the grid.",
                    energy(r.unmet, cx)
                )
            });
            let cut = (r.cut > NOTHING).then(|| {
                format!(
                    "{} of solar was above the grid limit and isn't used. \
                     Self-consumption counts it as used.",
                    energy(r.cut, cx)
                )
            });
            let held: Vec<String> = unmet.into_iter().chain(cut).collect();
            // What is above the charts: the head, the banners, and the room between them.
            let above = 2.0 * (GAP - 1.0) + 70.0 + tall + held.len() as f32 * (44.0 + PART);
            let plot = ((room.h - above - 2.0 * PART) / 2.0 - ROUND_PLOT).max(LEAST_PLOT);
            let mut parts = vec![head];
            let notices = held.iter().enumerate();
            parts.extend(notices.map(|(i, words)| notice(&format!("held-{i}"), words, cx)));
            parts.extend(charts(e, one, r, plot, cx));
            return parts;
        }
    };
    vec![head, ui::card(cx).w_full().shrink(0.0).child(body)]
}

/// What chooses how much of the experiment is shown, and which part.
fn looks(now: Look, all: usize, cx: &Cx) -> El<App> {
    let mut spans = vec![(Span::Day, "Day")];
    if all > WEEK {
        spans.push((Span::Week, "Week"));
    }
    spans.push((Span::All, "All"));
    let (spans, words): (Vec<Span>, Vec<&str>) = spans.into_iter().unzip();
    let step = |key: &str, label: &str, glyph, to: Option<Look>| {
        ui::tool(key, label, glyph, cx, |b| {
            b.disabled(to.is_none()).on_press(move |s: &mut App, _| {
                s.experiments(|x| to.map(|to| x.show(to)));
            })
        })
    };
    let (back, on) = match now.span {
        Span::Week => ("The week before", "The week after"),
        _ => ("The day before", "The day after"),
    };
    let steps = row()
        .child(step("look-back", back, Builtin::ChevronLeft, now.back(all)))
        .child(step("look-on", on, Builtin::ChevronRight, now.on(all)));
    row()
        .shrink(0.0)
        .align(Align::Center)
        .gap(NEAR)
        .child(ui::choices(cx, |cx| {
            Segmented::new("span", "Time shown", words)
                .size(ButtonSize::Compact)
                .selected(spans.iter().position(|s| *s == now.span))
                .on_select(move |s: &mut App, _, i| {
                    s.experiments(|x| x.show(x.look.of(spans[i], all)));
                })
                .build(cx)
        }))
        .child(steps)
}

fn figures(one: &Experiment, wide: bool, cx: &Cx) -> Option<El<App>> {
    let figure = |m: &Measure| {
        let value = m.unit.write(m.of(one)?, cx);
        Some(Figure { name: m.name, value, about: None, mark: None })
    };
    let all: Vec<Figure> = MEASURES.iter().filter_map(figure).collect();
    let columns = all.len().min(if wide { 6 } else { 3 });
    (!all.is_empty()).then(|| ui::figures(all, columns, cx))
}

/// The month and the day of the month, from 1, of the day at this place in the year.
pub fn month_and_day(day: usize) -> (usize, usize) {
    let (mut month, mut left) = (0, day % 365);
    while left >= MONTH_DAYS[month] {
        left -= MONTH_DAYS[month];
        month += 1;
    }
    (month + 1, left + 1)
}

/// `1 Jul` of the day at this place in the year.
pub fn date(day: usize) -> String {
    let (month, day) = month_and_day(day);
    format!("{day} {}", MONTHS[month - 1])
}

/// Writes a date as `1 Jul`: the year of an experiment is none in particular.
pub fn dates() -> DataTheme {
    DataTheme::current().date_format(DateFormat::Custom(Rc::new(|d: Date| {
        format!("{} {}", d.day, MONTHS[usize::from(d.month) - 1])
    })))
}

fn charts(e: &Editor, one: &Experiment, r: &Results, plot: f32, cx: &Cx) -> [El<App>; 2] {
    let x = &e.experiments;
    let dark = usize::from(cx.theme().scheme.is_dark());
    let all = r.hours.demand.len();
    let (by_day, shown) = (x.look.by_day(all), x.look.shown(all));
    let from = if by_day { &r.days } else { &r.hours };
    let (unit, step, decimals) = if by_day { ("kWh", 86_400, 0) } else { ("kW", 3600, 1) };
    let begins = BEGINS + shown.start as i64 * step;
    let line = |name: &'static str, values: &[f64], color: [u32; 2]| {
        let values = values.get(shown.clone()).unwrap_or_default();
        LineSeries::new(name, values.iter().copied())
            .color(Color::hex(color[dark]))
            .unit(unit)
            .format(ValueFormat::Number(decimals))
    };
    let theme = dates();
    let chart = |key: &str, title: &str, about: &str, names: Vec<&'static str>, series| {
        let series: Vec<LineSeries> = series;
        let hidden = names.iter().enumerate().filter(|(_, n)| x.hidden.contains(*n));
        let mut chart = LineChart::new(key.to_string(), title, series)
            .title(title)
            .description(about)
            .framed(false)
            .data_theme(theme.clone())
            .value_format(ValueFormat::Number(0))
            .time_axis(TimeAxis::new(begins, step))
            .height(plot)
            .hidden(hidden.map(|(i, _)| i).collect::<Vec<_>>())
            .active(x.hover)
            .on_hover(|s: &mut App, _, i| {
                s.experiments(|x| x.hover = i);
            })
            .on_toggle(move |s: &mut App, _, i| {
                s.experiments(|x| {
                    if !x.hidden.remove(names[i]) {
                        x.hidden.insert(names[i]);
                    }
                });
            });
        if by_day {
            chart = chart.on_select(|s: &mut App, _, day| {
                s.experiments(|x| x.show(Look::day(day)));
            });
        }
        chart
    };

    let about = if by_day {
        "Day by day. Choose one to see its hours.".into()
    } else {
        let (first, last) = (date(shown.start / DAY), date((shown.end - 1) / DAY));
        let days = if first == last { first } else { format!("{first} to {last}") };
        format!("{days}, hour by hour")
    };
    let building = chart(
        "building",
        "Demand and solar",
        &about,
        vec!["Demand", "Solar"],
        vec![
            line("Demand", &from.demand, DEMAND).area(true),
            line("Solar", &from.solar, SOLAR).area(true),
        ],
    );
    let mut names = vec!["From the grid", "To the grid"];
    let mut series = vec![
        line(names[0], &from.from_grid, FROM_GRID).bars(true),
        line(names[1], &from.to_grid, TO_GRID).bars(true).negative_color(Color::hex(TO_GRID[dark])),
    ];
    if !by_day {
        names.push("In the battery");
        series.push(line(names[2], &from.charge, CHARGE).unit("kWh").end_axis(true));
    }
    let title = if by_day { "Grid" } else { "Grid and battery" };
    let about = "Above zero is taken from the grid, below zero is given to it.";
    let mut grid = chart("grid", title, about, names, series);
    // A limit far above everything would press the bars flat.
    let most = from.from_grid.iter().fold(0.0_f64, |m, v| m.max(*v));
    if let Some(kw) = one.power_contract_kw.filter(|kw| !by_day && *kw <= most * 1.2) {
        grid = grid.reference(LineReference::new(kw, "Grid limit"));
    }
    [building, grid].map(|chart| {
        ui::card(cx).w_full().shrink(0.0).pad(PART + 2.0).child(ui::chart(cx, |cx| chart.build(cx)))
    })
}

type Number = fn(&mut App) -> &mut NumberModel;

fn form(s: &mut App) -> &mut Form {
    let x = s.editor.as_mut().map(|e| &mut e.experiments);
    x.and_then(|x| x.form.as_mut()).expect("the field is of a form")
}

/// The form for a new one, while there is one.
pub fn dialog(e: &Editor, cx: &Cx) -> Option<[El<App>; 2]> {
    let f = e.experiments.form.as_ref()?;
    let t = cx.theme();
    let typed = t.text.xs.size;
    let number = |key: &str, label: &str, unit: &str, model, get: Number, range, step| {
        let key = format!("experiment-{key}");
        let input = ui::field(&key, typed, cx, |cx| {
            let input = NumberInput::new(key.clone(), label)
                .size(InputSize::Small)
                .step(step)
                .unit(unit)
                .disabled(f.sending);
            number_of(input, model, range, if step < 1.0 { 2 } else { 0 }, get).build(cx)
        });
        ui::labelled(label, input, cx)
    };
    let all = Subject::all(&e.site);
    let at = all.iter().position(|(of, _)| Some(*of) == f.of);
    let said = at.map_or("None yet", |at| all[at].1);
    let name = ui::field("experiment-name", typed, cx, |cx| {
        TextInput::new("experiment-name", "Name", &f.name)
            .size(InputSize::Small)
            .placeholder(f.called(said))
            .disabled(f.sending)
            .on_change(|s: &mut App, _, v| form(s).name = v)
            .on_submit(App::run_experiment)
            .build(cx)
    });
    let subjects: Vec<Subject> = all.iter().map(|(of, _)| *of).collect();
    let (buildings, communities): (Vec<_>, Vec<_>) =
        all.iter().partition(|(of, _)| matches!(of, Subject::Building(_)));
    let label = if communities.is_empty() { "Building" } else { "Building or community" };
    let of = ui::select(typed, f.choosing, cx, |cx| {
        let mut of = Select::new("experiment-of", said)
            .selected(at)
            .open(f.choosing)
            .on_open(|s: &mut App, open| form(s).choosing = open)
            .on_choose(move |s: &mut App, at| s.experiment_on(subjects[at]));
        for (heading, some) in [("Buildings", buildings), ("Communities", communities)] {
            if !some.is_empty() {
                of = of.group(heading, some.iter().map(|(_, name)| *name));
            }
        }
        of.build(cx)
    });
    let transformer = f.of.and_then(|of| of.transformer(&e.site));
    let most = transformer.unwrap_or(1e6);
    let estimated = "Counted from 1 January. Demand and solar are estimated from each building's \
                     type, floor area and panels; uploaded profiles are not used.";
    let about = match transformer {
        Some(_) => format!(
            "The buildings use each other's solar power and batteries, and share one grid \
             connection: the community's transformer. {estimated}"
        ),
        None => estimated.into(),
    };
    let times = (0.1, 10.0);
    let numbers = el()
        .w_full()
        .grid(vec![Track::Fr(1.0); 2])
        .gap(PART + 4.0)
        .child(number("solar", "Solar", "×", &f.solar, |s| &mut form(s).solar, times, 0.1))
        .child(number("battery", "Battery", "×", &f.battery, |s| &mut form(s).battery, times, 0.1))
        .child(number("days", "Period", "days", &f.days, |s| &mut form(s).days, (1.0, 365.0), 1.0))
        .child(number(
            "limit",
            "Grid limit",
            "kW",
            &f.limit,
            |s| &mut form(s).limit,
            (most.min(1.0), most),
            10.0,
        ));
    let other = f.again.as_ref().map(|one| {
        let gone = at
            .is_none()
            .then(|| format!("{} is not there any more. Choose another.", subject_of(one)));
        let words = gone.unwrap_or_else(|| other_than(one, f, said, cx));
        ui::told(&format!("Beside “{}”", one.name), &words, cx)
    });
    let refused = f
        .error
        .as_ref()
        .map(|why| Banner::new("experiment-refused", Tone::Danger, why).build(cx).w_full());
    let body = col()
        .gap(PART + 4.0)
        // In a low window the end of the form is out of sight.
        .children(refused)
        .child(ui::labelled("Name", name, cx))
        .child(ui::labelled(label, of, cx))
        .child(numbers)
        .children(other)
        .child(ui::note(about, cx));
    let cancel = Button::new("cancel-experiment", "Cancel")
        .disabled(f.sending)
        .on_press(|s: &mut App, _| close(s));
    let run = Button::new("run-experiment", "Run experiment")
        .icon(art("play"))
        .loading(f.sending || !e.edits.is_empty())
        .disabled(at.is_none())
        .on_press(App::run_experiment);
    let (name, about) = match f.again {
        Some(ref one) if planner(one).is_some() || one.sim_year.is_some() => {
            ("Run again", "This app can't run it as it was: see what is different.")
        }
        Some(_) => ("Run again", "With the same settings, until you change them."),
        None => ("New experiment", "See what a building or a community would do with its energy."),
    };
    let dialog = ui::Dialog {
        key: "new-experiment-form",
        name,
        about,
        glyph: "flask-conical",
        danger: false,
        first: "experiment-name:input",
    };
    Some(dialog.build(body, [ui::second_button(cancel, cx), ui::button(run, cx)], cx, close))
}

/// What planned it, when that is not the rule that this app runs.
fn planner(one: &Experiment) -> Option<&str> {
    one.algorithm_used.as_deref().filter(|by| !by.eq_ignore_ascii_case("rule_based"))
}

/// What is filled in otherwise than `one` was run with. `of` is what it is of now.
fn other_than(one: &Experiment, f: &Form, of: &str, cx: &Cx) -> String {
    let same = match f.of {
        Some(Subject::Building(id)) => one.building_id == Some(id),
        Some(Subject::Community(id)) => one.lec_id == Some(id),
        None => false,
    };
    let limit = |kw: Option<f64>| {
        kw.map_or("no grid limit".into(), |kw| format!("grid limit {} kW", cx.number(kw, 0)))
    };
    let all = [
        (if same { subject_of(one) } else { of }.to_string(), subject_of(one).to_string()),
        (
            format!("solar {}", times(Some(f.solar.value()), cx)),
            format!("solar {}", times(one.pv_factor, cx)),
        ),
        (
            format!("battery {}", times(Some(f.battery.value()), cx)),
            format!("battery {}", times(one.bess_factor, cx)),
        ),
        (period(f.hours()), period(one.horizon_hours)),
        (limit(Some(f.limit.value())), limit(one.power_contract_kw)),
        (
            "planned by the rule".into(),
            format!("planned by {}", planner(one).unwrap_or("the rule").replace('_', " ")),
        ),
        (
            "no year in particular".into(),
            one.sim_year.map_or("no year in particular".into(), |year| year.to_string()),
        ),
    ];
    let other = all.into_iter().filter(|(now, then)| now != then);
    let other: Vec<String> = other.map(|(now, then)| format!("{now}, was {then}")).collect();
    if other.is_empty() { "Nothing is different yet".into() } else { other.join("\n") }
}

/// One that is being asked for stays until it is answered.
fn close(s: &mut App) {
    s.experiments(|x| {
        if x.form.as_ref().is_some_and(|f| !f.sending) {
            x.form = None;
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_day_of_the_year_has_its_date() {
        assert_eq!(
            [0, 30, 31, 181, 364].map(date),
            ["1 Jan", "31 Jan", "1 Feb", "1 Jul", "31 Dec"]
        );
    }
}
