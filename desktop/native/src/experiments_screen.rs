//! The experiments of an open environment: what came of one, and beside it the list of them or
//! the form for a new one.

use std::rc::Rc;

use weft::prelude::*;
use weft::{Date, Edges, Nav, Size};
use weft_kit::{
    Banner, Button, ButtonSize, ButtonVariant, DataTheme, DateFormat, EmptyState, Field,
    IconButton, LineChart, LineReference, LineSeries, NumberInput, NumberModel, OptionRow,
    Segmented, Select, Spinner, TextInput, TimeAxis, Tone, ValueFormat,
};

use crate::api::{Experiment, Results, Status};
use crate::app::{App, Editor, Loaded};
use crate::experiments::{DAY, Form, Look, Span, WEEK, YEAR};
use crate::panel::{GAP, PART, WIDTH, beside, heading, note};
use crate::screens::{MONTHS, day, middle};

/// The simulation begins on a Monday, the first of January, of no year in particular: this is
/// one, 2018, in seconds since 1970.
const BEGINS: i64 = 1_514_764_800;
/// `--series-load`, `-pv`, `-grid`, `-battery` and `-soc` of the web app, in light and dark.
const DEMAND: [u32; 2] = [0xe15759, 0xff9d9a];
const SOLAR: [u32; 2] = [0xe0a912, 0xf1ce63];
const FROM_GRID: [u32; 2] = [0x4e79a7, 0xa0cbe8];
const TO_GRID: [u32; 2] = [0x59a14f, 0x8cd17d];
const CHARGE: [u32; 2] = [0xb07aa1, 0xd4a6c8];
/// What a chart has above and under its plot, with the room round it.
const ROUND_PLOT: f32 = 152.0;
const LEAST_PLOT: f32 = 110.0;
/// With less room than this the figures are in two rows.
const ONE_ROW: f32 = 700.0;
/// Less than this, in kWh, is what rounding leaves.
const NOTHING: f64 = 0.5;

/// `1 year`, `7 days`, `30 h`.
fn period(hours: usize) -> String {
    match hours {
        YEAR => "1 year".into(),
        DAY => "1 day".into(),
        h if h > 0 && h % DAY == 0 => format!("{} days", h / DAY),
        h => format!("{h} h"),
    }
}

fn energy(kwh: f64, cx: &Cx) -> String {
    if kwh.abs() < 10_000.0 {
        format!("{} kWh", cx.number(kwh, 0))
    } else {
        format!("{} MWh", cx.number(kwh / 1000.0, 1))
    }
}

/// What came of the chosen experiment, in the place of the canvas.
pub fn result(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let x = &e.experiments;
    let what = match (&x.list, x.chosen()) {
        (Loaded::Loading, _) => middle(Spinner::new("experiments", "Loading").build(cx)),
        (Loaded::Failed(why), _) => middle(
            EmptyState::new("experiments-failed", "Experiments couldn't be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| {
                    s.experiments(|x| x.list = Loaded::Loading);
                    s.load_experiments();
                })
                .build(cx),
        ),
        (Loaded::Ready(_), Some(one)) => chosen(e, one, canvas, cx),
        (Loaded::Ready(_), None) => middle(
            EmptyState::new("no-experiments", "No experiments yet")
                .icon(Builtin::FlaskConical)
                .message("Run one to see what a building would do with its energy.")
                .build(cx),
        ),
    };
    el().size(canvas.w, canvas.h).child(what)
}

fn chosen(e: &Editor, one: &Experiment, canvas: Size, cx: &Cx) -> El<App> {
    let waiting = |words: &str| {
        middle(
            col()
                .align(Align::Center)
                .gap(PART)
                .child(Spinner::new("under-way", words).build(cx))
                .child(note(words, cx)),
        )
    };
    match one.status {
        Status::Pending => waiting("Waiting for its turn"),
        Status::Running => waiting("Running"),
        Status::Failed => middle(
            EmptyState::new("experiment-failed", format!("{} failed", one.name))
                .icon(Builtin::CircleAlert)
                .message(one.error_message.as_deref().unwrap_or("The server doesn't say why."))
                .build(cx),
        ),
        Status::Completed => match e.experiments.results.get(&one.id) {
            None | Some(Loaded::Loading) => waiting("Reading the results"),
            Some(Loaded::Failed(why)) => middle(
                EmptyState::new("results-failed", "The results couldn't be loaded")
                    .icon(Builtin::CircleAlert)
                    .message(why)
                    .action("Try again", |s: &mut App, _| s.read_results_again())
                    .build(cx),
            ),
            Some(Loaded::Ready(results)) => {
                completed(e, one, results, canvas, cx).key(format!("result-{}", one.id))
            }
        },
    }
}

/// A part of the page that is a thing of its own.
fn tile(cx: &Cx) -> El<App> {
    let t = cx.theme();
    col().pad(PART).radius(t.radii.medium).fill(t.colors.sunken)
}

fn completed(e: &Editor, one: &Experiment, r: &Results, canvas: Size, cx: &Cx) -> El<App> {
    let times = |f: Option<f64>| cx.number(f.unwrap_or(1.0), 2);
    let mut about = vec![
        one.building_name.clone().unwrap_or_else(|| "Community".into()),
        period(one.horizon_hours),
        format!("solar × {}", times(one.pv_factor)),
        format!("battery × {}", times(one.bess_factor)),
    ];
    about.extend(one.power_contract_kw.map(|kw| format!("up to {} kW", cx.number(kw, 0))));
    let wide = canvas.w >= ONE_ROW;
    let all = r.hours.demand.len();
    let line = || row().w_full().align(Align::Center).gap(GAP);
    let name = heading(&one.name, cx).max_lines(1);
    let about = note(&about.join(" · "), cx).max_lines(1);
    let looks = (all > DAY).then(|| looks(e.experiments.look, all, cx));
    // As high as the head of the panel beside it, and in line with it.
    let high = ButtonSize::Compact.height();
    let head = if wide {
        line().h(high).child(name.shrink(0.0)).child(about.grow(1.0)).children(looks)
    } else {
        col()
            .w_full()
            .gap(GAP)
            .child(col().w_full().child(line().h(high).child(name)).child(about))
            .children(looks)
    };
    let figures = figures(one, wide, cx);
    let unmet = (r.unmet > NOTHING).then(|| {
        let words = format!(
            "{} of demand was above the grid limit and isn't supplied. \
             Self-sufficiency counts it as met without the grid.",
            energy(r.unmet, cx)
        );
        Banner::new("unmet", Tone::Warning, &words).build(cx).w_full()
    });
    // What is above the charts: the head, the figures, the banner, and the room between them.
    let above = 4.0
        + high
        + PART
        + if figures.is_some() { 65.0 + PART } else { 0.0 }
        + if unmet.is_some() { 44.0 + PART } else { 0.0 };
    let plot = ((canvas.h - above - PART) / 2.0 - ROUND_PLOT).max(LEAST_PLOT);
    let page = col()
        .w_full()
        .pad_edges(Edges { top: 4.0, ..Edges::all(0.0) })
        .gap(PART)
        .child(head)
        .children(figures)
        .children(unmet);
    let page = if all == 0 {
        page.child(
            tile(cx).align(Align::Center).child(
                EmptyState::new("no-hours", "No hourly results")
                    .message("The hours of this experiment were not kept.")
                    .build(cx),
            ),
        )
    } else {
        page.children(charts(e, one, r, plot, cx))
    };
    col().size(canvas.w, canvas.h).scroll_y().child(page.shrink(0.0))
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
        IconButton::new(key.to_string(), label, glyph)
            .size(ButtonSize::Compact)
            .disabled(to.is_none())
            .on_press(move |s: &mut App, _| {
                s.experiments(|x| to.map(|to| x.show(to)));
            })
            .build(cx)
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
        .gap(GAP)
        .child(
            Segmented::new("span", "Time shown", words)
                .size(ButtonSize::Compact)
                .selected(spans.iter().position(|s| *s == now.span))
                .on_select(move |s: &mut App, _, i| {
                    s.experiments(|x| x.show(x.look.of(spans[i], all)));
                })
                .build(cx),
        )
        .child(steps)
}

fn figures(one: &Experiment, wide: bool, cx: &Cx) -> Option<El<App>> {
    let t = cx.theme();
    let k = one.kpis.as_ref()?;
    let of = |key: &str| k[key].as_f64();
    // The oldest ones have these names, and shares of one.
    let share = |key: &str, old: &str| {
        let percent = of(key).or_else(|| of(old).map(|v| v * 100.0))?;
        Some(format!("{}%", cx.number(percent, 1)))
    };
    let all = [
        ("Self-sufficiency", share("self_sufficiency_pct", "SS")),
        ("Self-consumption", share("self_consumption_pct", "SC")),
        ("From the grid", of("grid_import_kwh").map(|v| energy(v, cx))),
        ("To the grid", of("grid_export_kwh").map(|v| energy(v, cx))),
        ("Highest import", of("peak_import_kw").map(|v| format!("{} kW", cx.number(v, 1)))),
        (
            "Energy cost",
            of("total_cost_eur").or(of("Cost")).map(|v| format!("€{}", cx.number(v, 0))),
        ),
    ];
    let tiles: Vec<_> = all
        .into_iter()
        .filter_map(|(name, value)| Some((name, value?)))
        .map(|(name, value)| {
            tile(cx)
                .gap(4.0)
                .child(text(name).font_size(t.text.xs.size).color(t.colors.text_muted).max_lines(1))
                .child(
                    text(value)
                        .font_size(t.text.lg.size)
                        .weight(t.text.weight.semibold)
                        .color(t.colors.text_strong)
                        .max_lines(1),
                )
        })
        .collect();
    let columns = if wide { 6 } else { 3 };
    (!tiles.is_empty()).then(|| {
        el().w_full()
            .shrink(0.0)
            .grid(vec![Track::Fr(1.0); columns.min(tiles.len())])
            .gap(GAP)
            .children(tiles)
    })
}

/// `1 Jul` of the day at this place in the year.
fn date(day: usize) -> String {
    const DAYS: [usize; 12] = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    let mut left = day;
    for (month, days) in MONTHS.iter().zip(DAYS) {
        if left < days {
            return format!("{} {month}", left + 1);
        }
        left -= days;
    }
    format!("day {}", day + 1)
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
    let theme = DataTheme::current().date_format(DateFormat::Custom(Rc::new(|d: Date| {
        format!("{} {}", d.day, MONTHS[usize::from(d.month) - 1])
    })));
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
    [building, grid].map(|chart| tile(cx).w_full().child(chart.build(cx)))
}

/// The panel beside the result.
pub fn panel(e: &Editor, canvas: Size, gutter: f32, cx: &Cx) -> El<App> {
    let x = &e.experiments;
    let content = match &x.form {
        Some(form) => new(e, form, cx).key("new-experiment-form"),
        None => list(e, cx).key("experiment-list"),
    };
    beside("Experiments", content, canvas, gutter, cx)
}

fn list(e: &Editor, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let x = &e.experiments;
    let rows = x.all().iter().map(|one| {
        let id = one.id;
        let state = match one.status {
            Status::Pending => "waiting".into(),
            Status::Running => "running".into(),
            Status::Failed => "failed".into(),
            Status::Completed => day(&one.created_at),
        };
        let building = one.building_name.as_deref().unwrap_or("Community");
        OptionRow::new(format!("experiment-{id}"), one.name.clone())
            .role(Role::Button)
            .description(format!("{building} · {} · {state}", period(one.horizon_hours)))
            .chosen(x.chosen == Some(id))
            .focusable(true)
            .on_press(move |s: &mut App, _| s.choose_experiment(id))
            .build(cx)
    });
    let head = row()
        .w_full()
        .h(ButtonSize::Compact.height())
        .align(Align::Center)
        .child(heading("Experiments", cx))
        .child(el().grow(1.0))
        .child(
            Button::new("new-experiment", "New")
                .variant(ButtonVariant::Ghost)
                .size(ButtonSize::Compact)
                .icon(Builtin::Plus)
                .disabled(!matches!(x.list, Loaded::Ready(_)))
                .on_press(|s: &mut App, _| s.new_experiment())
                .build(cx),
        );
    col()
        .gap(PART)
        .child(head)
        .child(col().gap(t.spacing.s1 * 0.5).hover_group().arrow_nav(Nav::Vertical).children(rows))
}

type Number = fn(&mut App) -> &mut NumberModel;

fn form(s: &mut App) -> &mut Form {
    let x = s.editor.as_mut().map(|e| &mut e.experiments);
    x.and_then(|x| x.form.as_mut()).expect("the field is of a form")
}

fn new(e: &Editor, f: &Form, cx: &Cx) -> El<App> {
    let number = |key: &str, label: &str, unit: &str, model, get: Number, (least, most), step| {
        let input = NumberInput::new(format!("experiment-{key}"), label)
            .range(least, most)
            .step(step)
            .decimals(if step < 1.0 { 2 } else { 0 })
            .unit(unit)
            .disabled(f.sending)
            .bind(model, get)
            .build(cx);
        Field::new(format!("experiment-{key}-field"), label, input).build(cx).w((WIDTH - GAP) / 2.0)
    };
    let name = TextInput::new("experiment-name", "Name", &f.name)
        .disabled(f.sending)
        .on_change(|s: &mut App, _, v| form(s).name = v)
        .on_submit(App::run_experiment)
        .build(cx);
    let all = &e.site.buildings;
    let at = f.building.and_then(|id| all.iter().position(|b| b.id == id));
    let ids: Vec<i64> = all.iter().map(|b| b.id).collect();
    let said = at.map_or("None yet", |at| all[at].name.as_str());
    let mut buildings = Select::new("experiment-building", said)
        .selected(at)
        .open(f.choosing)
        .on_open(|s: &mut App, open| form(s).choosing = open)
        .on_choose(move |s: &mut App, at| form(s).building = Some(ids[at]));
    for b in all {
        buildings = buildings.option(b.name.clone());
    }
    let sizes = row()
        .gap(GAP)
        .child(number("solar", "Solar", "×", &f.solar, |s| &mut form(s).solar, (0.1, 10.0), 0.1))
        .child(number(
            "battery",
            "Battery",
            "×",
            &f.battery,
            |s| &mut form(s).battery,
            (0.1, 10.0),
            0.1,
        ));
    let bounds = row()
        .gap(GAP)
        .child(number("days", "Period", "days", &f.days, |s| &mut form(s).days, (1.0, 365.0), 1.0))
        .child(number(
            "limit",
            "Grid limit",
            "kW",
            &f.limit,
            |s| &mut form(s).limit,
            (1.0, 1e6),
            10.0,
        ));
    let first = e.experiments.all().is_empty();
    let head = if first {
        row().h(ButtonSize::Compact.height()).align(Align::Center).child(heading("Experiments", cx))
    } else {
        row().child(
            Button::new("all-experiments", "All experiments")
                .variant(ButtonVariant::Ghost)
                .size(ButtonSize::Compact)
                .icon(Builtin::ArrowLeft)
                .disabled(f.sending)
                .on_press(|s: &mut App, _| {
                    s.experiments(|x| x.form = None);
                })
                .build(cx),
        )
    };
    let refused = f
        .error
        .as_ref()
        .map(|why| Banner::new("experiment-refused", Tone::Danger, why).build(cx).w_full());
    col()
        .gap(PART)
        .child(head)
        .child(Field::new("experiment-name-field", "Name", name).build(cx))
        .child(Field::new("experiment-building-field", "Building", buildings.build(cx)).build(cx))
        .child(sizes)
        .child(bounds)
        .child(note(
            "Counted from 1 January. Demand and solar are estimated from the building's type, \
             floor area and panels; uploaded profiles are not used.",
            cx,
        ))
        .children(refused)
        .child(
            Button::new("run-experiment", "Run")
                .loading(f.sending || !e.edits.is_empty())
                .disabled(f.building.is_none() || f.name.trim().is_empty())
                .on_press(App::run_experiment)
                .build(cx)
                .w_full(),
        )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_period_reads_as_people_say_it() {
        assert_eq!([8760, 24, 168, 30].map(period), ["1 year", "1 day", "7 days", "30 h"]);
        assert_eq!(
            [0, 30, 31, 181, 364].map(date),
            ["1 Jan", "31 Jan", "1 Feb", "1 Jul", "31 Dec"]
        );
    }
}
