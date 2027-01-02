//! Experiments side by side: their figures, what each differs from a baseline, and their energy in
//! one chart.

use weft::Size;
use weft::prelude::*;
use weft_kit::{Button, EmptyState, LineChart, LineSeries, Spinner, TimeAxis, ValueFormat};

use crate::api::{Experiment, Results, Series};
use crate::app::{App, Editor, Loaded};
use crate::experiments::{Experiments, Look, YEAR, period};
use crate::experiments_screen::{self as screen, BEGINS, MONTH_DAYS, NOTHING};
use crate::export;
use crate::screens::MONTHS;
use crate::ui::{self, Mark, NEAR, PART, Tint};

/// The colour of each, in the order of choosing.
const TINTS: [Tint; 3] = [Tint::Info, Tint::Success, Tint::Warning];
const PLOT: f32 = 180.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unit {
    Percent,
    Energy,
    Power,
    Euro,
}

impl Unit {
    pub fn write(self, v: f64, cx: &Cx) -> String {
        match self {
            Unit::Percent => format!("{}%", cx.number(v, 1)),
            Unit::Energy => screen::energy(v, cx),
            Unit::Power => format!("{} kW", cx.number(v, 1)),
            Unit::Euro => format!("€{}", cx.number(v, 0)),
        }
    }
}

/// A total of an experiment.
pub struct Measure {
    pub name: &'static str,
    pub unit: Unit,
    /// Its name among the totals, and that in the oldest experiments, which have shares of one.
    key: &'static str,
    old: &'static str,
    /// Whether more of it is better. `None` when it is neither.
    more: Option<bool>,
}

pub const SUFFICIENCY: Measure = Measure {
    name: "Self-sufficiency",
    unit: Unit::Percent,
    key: "self_sufficiency_pct",
    old: "SS",
    more: Some(true),
};
pub const CONSUMPTION: Measure = Measure {
    name: "Self-consumption",
    unit: Unit::Percent,
    key: "self_consumption_pct",
    old: "SC",
    more: Some(true),
};
pub const MEASURES: [Measure; 6] = [
    SUFFICIENCY,
    CONSUMPTION,
    Measure {
        name: "From the grid",
        unit: Unit::Energy,
        key: "grid_import_kwh",
        old: "",
        more: Some(false),
    },
    Measure {
        name: "To the grid",
        unit: Unit::Energy,
        key: "grid_export_kwh",
        old: "",
        more: None,
    },
    Measure {
        name: "Highest import",
        unit: Unit::Power,
        key: "peak_import_kw",
        old: "",
        more: Some(false),
    },
    Measure {
        name: "Energy cost",
        unit: Unit::Euro,
        key: "total_cost_eur",
        old: "Cost",
        more: Some(false),
    },
];

impl Measure {
    pub fn of(&self, one: &Experiment) -> Option<f64> {
        let totals = one.kpis.as_ref()?;
        let times = if self.unit == Unit::Percent { 100.0 } else { 1.0 };
        totals[self.key].as_f64().or_else(|| totals[self.old].as_f64().map(|v| v * times))
    }

    /// The best of `values`, when they differ.
    fn best(&self, values: &[Option<f64>]) -> Option<f64> {
        let more = self.more?;
        let known = || values.iter().copied().flatten();
        let (least, most) = (known().reduce(f64::min)?, known().reduce(f64::max)?);
        (least < most).then_some(if more { most } else { least })
    }
}

/// What `v` has more or less than `base`.
fn difference(v: f64, base: f64, unit: Unit, cx: &Cx) -> String {
    let by = v - base;
    let size = match unit {
        Unit::Percent => format!("{} points", cx.number(by.abs(), 1)),
        _ => unit.write(by.abs(), cx),
    };
    if unit.write(by.abs(), cx) == unit.write(0.0, cx) {
        return "The same".into();
    }
    let sign = if by > 0.0 { "+" } else { "−" };
    if unit == Unit::Percent || base == 0.0 {
        return format!("{sign}{size}");
    }
    format!("{sign}{size} ({sign}{}%)", cx.number((by / base * 100.0).abs(), 1))
}

/// What the days of a year add up to in each month.
fn months(days: &[f64]) -> Vec<f64> {
    let mut left = days;
    MONTH_DAYS
        .iter()
        .map(|n| {
            let (month, rest) = left.split_at((*n).min(left.len()));
            left = rest;
            month.iter().sum()
        })
        .collect()
}

/// `A`, `A and B`, `A, B and C`.
pub fn listed(names: &[&str]) -> String {
    match names {
        [] => String::new(),
        [one] => (*one).into(),
        [first @ .., last] => format!("{} and {last}", first.join(", ")),
    }
}

/// Why the figures of these can not be held against one another, if they can not.
fn unlike(all: &[&Experiment]) -> Option<&'static str> {
    // One of a whole network names neither a building nor a community.
    let of = |x: &Experiment| x.building_id.or(x.lec_id).map(|_| (x.building_id, x.lec_id));
    let place = of(all[0]).is_some() && all.iter().all(|x| of(x) == of(all[0]));
    let hours = all.iter().all(|x| x.horizon_hours == all[0].horizon_hours);
    match (place, hours) {
        (true, true) => None,
        (true, false) => Some("These are of different periods: a longer one uses and costs more."),
        (false, true) => Some(
            "These are not of the same building or community: a larger one uses and costs more.",
        ),
        (false, false) => Some(
            "These are not of the same building or community, nor of the same period, which \
                 changes every figure.",
        ),
    }
}

/// Why none of these can be called the best, as far as what came of them is `read`.
fn warnings(all: &[&Experiment], read: Option<&[&Results]>) -> Vec<String> {
    let mut warnings: Vec<String> = unlike(all).into_iter().map(String::from).collect();
    let named = |which: fn(&Results) -> bool| {
        let all = all.iter().zip(read.unwrap_or_default());
        let names: Vec<&str> =
            all.filter(|(_, r)| which(r)).map(|(x, _)| x.name.as_str()).collect();
        (!names.is_empty()).then(|| listed(&names))
    };
    if let Some(held) = named(|r| r.unmet > NOTHING || r.cut > NOTHING) {
        warnings.push(format!(
            "The grid limit held energy back in {held}. What isn't supplied or used is not in the \
             figures, so they look better than they are."
        ));
    }
    if let Some(unknown) = named(|r| !r.has_hours()) {
        warnings.push(format!(
            "The hours of {unknown} were not kept, so it isn't known whether the grid limit held \
             energy back."
        ));
    }
    warnings
}

/// The cards of the page, `room` wide.
pub fn cards(e: &Editor, room: Size, cx: &Cx) -> Vec<El<App>> {
    let x = &e.experiments;
    let all = x.compared();
    let base = x.base().min(all.len() - 1);
    let results: Vec<Option<&Loaded<Results>>> =
        all.iter().map(|one| x.results.get(&one.id)).collect();
    let read: Option<Vec<&Results>> = results
        .iter()
        .map(|r| match r {
            Some(Loaded::Ready(r)) => Some(r),
            _ => None,
        })
        .collect();

    let back = ui::tool("all-experiments", "All experiments", Builtin::ArrowLeft, cx, |b| {
        b.on_press(|s: &mut App, _| {
            s.experiments(|x| x.comparing = false);
        })
    })
    .border(1.0, cx.theme().colors.line);
    let about = format!("Each figure is held against that of {}.", all[base].name);
    let head = ui::card(cx).w_full().shrink(0.0).pad_xy(16.0, 14.0).child(
        row()
            .w_full()
            .align(Align::Center)
            .gap(PART)
            .child(back)
            .child(
                col()
                    .grow(1.0)
                    .w(0.0)
                    .gap(3.0)
                    .child(ui::title("Compare experiments", cx))
                    .child(ui::prose(about, cx).max_lines(1).tooltip_when_cut()),
            )
            .children(export::button(x, cx)),
    );

    let warnings = warnings(&all, read.as_deref());
    let fair = warnings.is_empty() && read.is_some();

    let mut cards = vec![head];
    let notices = warnings.iter().enumerate();
    cards.extend(notices.map(|(i, words)| screen::notice(&format!("unlike-{i}"), words, cx)));
    cards.push(table(&all, base, fair, room.w, cx));
    match read {
        Some(read) if read.iter().any(|r| r.has_hours()) => {
            cards.extend(charts(x, &all, &read, cx));
        }
        Some(_) => {
            let body = screen::no_hours("The hours of these experiments were not kept.", cx);
            cards.push(ui::card(cx).w_full().shrink(0.0).child(body));
        }
        None => {
            let why = results.iter().find_map(|r| match r {
                Some(Loaded::Failed(why)) => Some(why),
                _ => None,
            });
            let body = match why {
                Some(why) => EmptyState::new("results-failed", "The results couldn't be loaded")
                    .icon(Builtin::CircleAlert)
                    .message(why)
                    .action("Try again", |s: &mut App, _| s.read_results_again())
                    .build(cx),
                None => Spinner::new("reading", "Reading the results").build(cx),
            };
            cards.push(ui::card(cx).w_full().shrink(0.0).child(screen::instead(body)));
        }
    }
    cards
}

fn table(all: &[&Experiment], base: usize, fair: bool, room: f32, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let mut tracks = vec![Track::Px(if room < 740.0 { 112.0 } else { 168.0 })];
    tracks.resize(all.len() + 1, Track::Fr(1.0));
    let line = || el().w_full().grid(tracks.clone()).gap(PART).pad_xy(PART + 4.0, 0.0);
    let cell = |high: f32, what: El<App>| {
        col().min_w(0.0).h(high).gap(2.0).justify(Justify::Center).child(what)
    };

    let names = all.iter().enumerate().map(|(i, one)| {
        let id = one.id;
        let dot = el().size(8.0, 8.0).shrink(0.0).radius(4.0).fill(TINTS[i].hue(t).ink);
        let named = row().w_full().gap(NEAR).align(Align::Center).child(dot).child(
            ui::name(one.name.clone(), cx).min_w(0.0).shrink(1.0).max_lines(1).tooltip_when_cut(),
        );
        let about = format!("{} · {}", screen::subject_of(one), period(one.horizon_hours));
        let part = if i == base {
            ui::badge("Baseline", Tint::Plain, Mark::Nothing, cx)
        } else {
            let button = Button::new(format!("base-{id}"), "Set as baseline");
            ui::second_button(
                button.on_press(move |s: &mut App, _| {
                    s.experiments(|x| x.base = Some(id));
                }),
                cx,
            )
        };
        cell(96.0, named).child(ui::note(about, cx).max_lines(1).tooltip_when_cut()).child(
            row().h(30.0).align(Align::End).child(row().h(28.0).align(Align::Center).child(part)),
        )
    });
    let names = line()
        .fill(t.colors.sunken)
        .radius_corners([11.0, 11.0, 0.0, 0.0])
        .child(el())
        .children(names);

    type Setting = (&'static str, fn(&Experiment, &Cx) -> String);
    let settings: [Setting; 3] = [
        ("Solar", |one, cx| screen::times(one.pv_factor, cx)),
        ("Battery", |one, cx| screen::times(one.bess_factor, cx)),
        ("Grid limit", |one, cx| {
            one.power_contract_kw.map_or("–".into(), |kw| format!("{} kW", cx.number(kw, 0)))
        }),
    ];
    let settings = settings.iter().map(|(name, of)| {
        line()
            .child(cell(36.0, ui::label(*name, cx)))
            .children(all.iter().map(|one| cell(36.0, ui::prose(of(one, cx), cx).max_lines(1))))
    });

    let measures = MEASURES.iter().filter_map(|m| {
        let values: Vec<Option<f64>> = all.iter().map(|one| m.of(one)).collect();
        if values.iter().all(Option::is_none) {
            return None;
        }
        let write = |v: f64| m.unit.write(v, cx);
        // Figures that read the same are as good.
        let best = m.best(&values).filter(|_| fair).map(write);
        let best = best.filter(|best| values.iter().flatten().any(|v| write(*v) != *best));
        let cells = values.iter().enumerate().map(|(i, v)| {
            let Some(v) = *v else { return cell(52.0, ui::prose("–", cx)) };
            let words = write(v);
            let figure = if best.as_ref() == Some(&words) {
                ui::name(words, cx).color(Tint::Success.hue(t).ink)
            } else {
                ui::name(words, cx).weight(t.text.weight.medium)
            };
            let by = values[base]
                .filter(|_| i != base)
                .map(|base| ui::note(difference(v, base, m.unit, cx), cx).max_lines(1));
            cell(52.0, figure.max_lines(1)).children(by)
        });
        Some(line().child(cell(52.0, ui::label(m.name, cx))).children(cells))
    });
    let lines = settings.chain(measures).flat_map(|line| [ui::across(cx), line]);
    ui::card(cx).w_full().shrink(0.0).child(names).children(lines)
}

/// The energy of those whose hours are known: month by month when each is a year, and else day by
/// day, or hour by hour when all are short.
fn charts(x: &Experiments, all: &[&Experiment], read: &[&Results], cx: &Cx) -> [El<App>; 3] {
    let t = cx.theme();
    let lengths = || read.iter().map(|r| r.hours.demand.len()).filter(|n| *n > 0);
    let years = lengths().all(|n| n == YEAR);
    let by_day = Look::default().by_day(lengths().max().unwrap_or(0));
    let (about, unit, step, decimals) = match (years, by_day) {
        (true, _) => ("Month by month", "kWh", 0, 0),
        (_, true) => ("Day by day", "kWh", 86_400, 0),
        _ => ("Hour by hour", "kW", 3600, 1),
    };
    let chart = |key: &str, title: &str, of: fn(&Series) -> &Vec<f64>| {
        let known = all.iter().zip(read).enumerate().filter(|(_, (_, r))| r.has_hours());
        let series = known.map(|(i, (one, r))| {
            let values = match (years, by_day) {
                (true, _) => months(of(&r.days)),
                (_, true) => of(&r.days).clone(),
                _ => of(&r.hours).clone(),
            };
            LineSeries::new(one.name.clone(), values)
                .color(TINTS[i].hue(t).ink)
                .unit(unit)
                .format(ValueFormat::Number(decimals))
        });
        let chart = LineChart::new(format!("compare-{key}"), title, series.collect::<Vec<_>>())
            .title(title)
            .description(about)
            .framed(false)
            .data_theme(screen::dates())
            .value_format(ValueFormat::Number(0))
            .height(PLOT)
            .active(x.hover)
            .on_hover(|s: &mut App, _, i| {
                s.experiments(|x| x.hover = i);
            });
        let chart = if years {
            chart.x_labels(MONTHS)
        } else {
            chart.time_axis(TimeAxis::new(BEGINS, step))
        };
        ui::card(cx).w_full().shrink(0.0).pad(PART + 2.0).child(ui::chart(cx, |cx| chart.build(cx)))
    };
    [
        chart("grid", "From the grid", |s| &s.from_grid),
        chart("solar", "Solar", |s| &s.solar),
        chart("demand", "Demand", |s| &s.demand),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_year_of_days_is_twelve_months() {
        let all = months(&[1.0; 365]);
        assert_eq!((all.len(), all[1], all.iter().sum::<f64>()), (12, 28.0, 365.0));
    }

    #[test]
    fn the_best_is_the_most_or_the_least() {
        let values = [Some(40.0), None, Some(60.0)];
        assert_eq!(SUFFICIENCY.best(&values), Some(60.0));
        assert_eq!(MEASURES[2].best(&values), Some(40.0));
        assert_eq!(MEASURES[3].best(&values), None, "it is neither");
        assert_eq!(SUFFICIENCY.best(&[Some(40.0), Some(40.0)]), None, "they are the same");
    }

    /// One that is done, of a building or of a community, for some hours.
    fn done(name: &str, building: Option<i64>, community: Option<i64>, hours: usize) -> Experiment {
        serde_json::from_value(serde_json::json!({ "id": 1, "name": name,
            "building_id": building, "lec_id": community, "status": "COMPLETED",
            "horizon_hours": hours, "created_at": "2026-12-05T10:00:00" }))
        .unwrap()
    }

    #[test]
    fn only_runs_of_one_place_and_period_are_alike() {
        let house = done("House", Some(1), None, 24);
        assert_eq!(unlike(&[&house, &house]), None);
        assert!(unlike(&[&house, &done("Other", Some(2), None, 24)]).is_some());
        assert!(unlike(&[&house, &done("Longer", Some(1), None, 48)]).is_some());
        let street = done("Street", None, Some(1), 24);
        assert_eq!(unlike(&[&street, &street]), None);
        assert!(unlike(&[&street, &done("Park", None, Some(2), 24)]).is_some());
        let network = done("Network", None, None, 24);
        assert!(unlike(&[&network, &network]).is_some(), "what they are of is not known");
    }

    #[test]
    fn a_run_without_its_hours_is_not_held_for_one_that_held_nothing_back() {
        let (a, b) = (done("A", Some(1), None, 1), done("B", Some(1), None, 1));
        let hour = Series { demand: vec![1.0], ..Series::default() };
        let known = Results { hours: hour, ..Results::default() };
        let without = Results::default();
        assert!(warnings(&[&a, &b], Some(&[&known, &known])).is_empty());
        let said = warnings(&[&a, &b], Some(&[&known, &without]));
        assert!(said.len() == 1 && said[0].starts_with("The hours of B were not kept"), "{said:?}");
    }

    #[test]
    fn names_are_listed_as_people_do() {
        assert_eq!(listed(&["A", "B", "C"]), "A, B and C");
        assert_eq!(listed(&["A"]), "A");
    }
}
