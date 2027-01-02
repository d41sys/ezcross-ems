//! The schedules: the list of them, and one with its latest runs.

use weft::Size;
use weft::motion::Motion;
use weft::prelude::*;
use weft_kit::{Button, EmptyState, Spinner};

use crate::activity::{self, now, on_clock, zone};
use crate::activity_screen::{day_name, state};
use crate::api::{Run, Schedule};
use crate::app::{App, Loaded};
use crate::experiments_screen::instead;
use crate::icons::art;
use crate::schedules::{Chooser, ORDERS, STATES, Schedules, Unit, about, figures};
use crate::screens::plain;
use crate::shell;
use crate::ui::{self, Figure, Mark, NEAR, Tint};

pub fn schedules(s: &App, cx: &Cx) -> El<App> {
    let x = &s.schedules;
    let room = shell::room(cx);
    let inside = Size::new(room.w - 2.0, room.h - 2.0);
    let page = match (x.chosen, &x.all) {
        (Some(id), Loaded::Ready(_)) => {
            ui::page(&format!("runs-of-{id}"), inside, chosen(x, room.w, cx))
        }
        _ => ui::page("all-of-schedules", inside, list(x, cx)),
    };
    ui::frame(room, cx).child(page)
}

fn again(x: &Schedules, cx: &Cx) -> El<App> {
    let again = Button::new("read-again", "Refresh")
        .icon(Builtin::Refresh)
        .loading(x.reading && !x.following)
        .on_press(|s: &mut App, _| s.read_schedules());
    ui::second_button(again, cx)
}

fn list(x: &Schedules, cx: &Cx) -> Vec<El<App>> {
    let about = "Runs that are made again and again. Make new schedules in the web app.";
    let named = ui::title("Schedules", cx);
    let head = ui::head(named, ui::prose(about, cx), Some(again(x, cx)), None, cx);
    let found = x.found();
    let body = match &x.all {
        Loaded::Loading => instead(Spinner::new("reading-schedules", "Loading").build(cx)),
        Loaded::Failed(why) => instead(
            EmptyState::new("schedules-failed", "Schedules could not be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| s.read_schedules())
                .build(cx),
        ),
        Loaded::Ready(all) if all.is_empty() => instead(
            EmptyState::new("no-schedules", "No schedules yet")
                .icon(Builtin::Calendar)
                .message("Schedules that you make in the web app are listed here.")
                .build(cx),
        ),
        Loaded::Ready(_) if found.is_empty() => instead(
            EmptyState::new("no-schedule-found", "No matching schedules")
                .icon(Builtin::Search)
                .message("Look for something else, or show all schedules.")
                .action("Show all", |s: &mut App, _| {
                    (s.schedules.words, s.schedules.state) = (String::new(), 0);
                })
                .build(cx),
        ),
        Loaded::Ready(_) => lines(&found, cx),
    };
    let card = ui::card(cx).w_full().shrink(0.0);
    vec![head, card.child(choosers(x, found.len(), cx)).child(ui::across(cx)).child(body)]
}

fn choosers(x: &Schedules, found: usize, cx: &Cx) -> El<App> {
    let open = |which| move |s: &mut App, open: bool| s.schedules.open = open.then_some(which);
    let states = ui::Picker {
        key: "schedule-state",
        name: "State",
        names: STATES.into(),
        at: x.state,
        open: x.open == Some(Chooser::State),
    };
    let orders = ui::Picker {
        key: "schedule-order",
        name: "Order",
        names: ORDERS.into(),
        at: x.order,
        open: x.open == Some(Chooser::Order),
    };
    let chosen_with = [
        states.build(cx, open(Chooser::State), |s, at| s.schedules.state = at),
        orders.build(cx, open(Chooser::Order), |s, at| s.schedules.order = at),
        ui::find("find-schedule", "Search schedules", &x.words, cx, |s, _, words| {
            s.schedules.words = words;
        }),
    ];
    let n = matches!(x.all, Loaded::Ready(_)).then_some(found);
    ui::list_head("All schedules", n, chosen_with, cx)
}

fn active(d: &Schedule, cx: &Cx) -> El<App> {
    let (words, tint) = if d.enabled { ("Active", Tint::Success) } else { ("Paused", Tint::Plain) };
    ui::badge(words, tint, Mark::Dot, cx)
}

fn went(run: &Run, cx: &Cx) -> El<App> {
    ui::badge(plain(&run.status), state(&run.status), Mark::Dot, cx)
}

/// `Tomorrow 06:00` or `5 Jan 06:00` on this computer's clock. A day that is half a year away has
/// its year, and no time.
fn when(at: i64) -> String {
    let (day, clock) = on_clock(at, zone(at));
    said(day, &clock, activity::today())
}

fn said(day: i64, clock: &str, today: i64) -> String {
    let name = day_name(day, today);
    match (day - today).abs() {
        0..=1 => format!("{name} {clock}"),
        2..=180 => {
            let date = name.rsplit_once(' ').map_or(name.as_str(), |(date, _year)| date);
            format!("{date} {clock}")
        }
        _ => name,
    }
}

fn next(d: &Schedule) -> String {
    match d.next_run_at {
        _ if !d.enabled => "–".into(),
        None => "Not planned".into(),
        Some(at) if at <= now() => "Due now".into(),
        Some(at) => when(at),
    }
}

fn lines(found: &[&Schedule], cx: &Cx) -> El<App> {
    let t = cx.theme();
    let wide = |px: f32| Track::Px(px);
    let columns = ui::Columns {
        tracks: vec![Track::Fr(1.0), wide(80.0), wide(100.0), wide(108.0), wide(14.0)],
        ends: 3,
    };
    let lines = found.iter().flat_map(|d| {
        let id = d.id;
        let last = d.runs.first().map_or_else(|| ui::note("None yet", cx), |run| went(run, cx));
        let line = columns.line([
            ui::named(&d.name, Some(about(d)), cx),
            active(d, cx),
            last,
            ui::prose(next(d), cx).max_lines(1),
            icon(Builtin::ChevronRight).size(14.0).color(t.colors.text_muted).el(),
        ]);
        let line = line.key(format!("schedule-{id}"));
        let line = line.hover_fill(ui::wash(t)).animate(Motion::ease(0.12));
        let line = ui::pressable(line, &d.name, cx)
            .on_press(move |s: &mut App| s.schedules.chosen = Some(id));
        [ui::across(cx), line]
    });
    // The line above the names is the one below the choosers.
    let names = columns.names(&["Name", "State", "Last run", "Next run"], cx);
    col().w_full().hover_group().child(names).children(lines)
}

fn chosen(x: &Schedules, room: f32, cx: &Cx) -> Vec<El<App>> {
    let back = ui::tool("all-schedules", "All schedules", Builtin::ArrowLeft, cx, |b| {
        b.on_press(|s: &mut App, _| s.schedules.chosen = None)
    });
    let Some(d) = x.chosen() else {
        let gone = EmptyState::new("schedule-gone", "This schedule is not there any more")
            .icon(Builtin::Calendar)
            .message("It was deleted, or you can't see it.")
            .action("All schedules", |s: &mut App, _| s.schedules.chosen = None);
        return vec![ui::card(cx).w_full().shrink(0.0).child(instead(gone.build(cx)))];
    };
    let named = row()
        .w_full()
        .gap(NEAR)
        .align(Align::Center)
        .child(ui::title(d.name.clone(), cx).min_w(0.0).shrink(1.0).max_lines(1).tooltip_when_cut())
        .child(active(d, cx));
    let (words, glyph) = if d.enabled { ("Pause", "pause") } else { ("Resume", "play") };
    let pause = Button::new("pause-schedule", words)
        .icon(art(glyph))
        .loading(x.changing == Some(d.id))
        .on_press(|s: &mut App, _| s.pause_or_resume());
    let delete = Button::new("delete-schedule", "Delete")
        .icon(art("trash"))
        .on_press(|s: &mut App, _| s.ask_to_delete_schedule());
    let under_way = x.starting == Some(d.id) || d.runs.iter().any(Run::under_way);
    let run = Button::new("run-schedule", "Run now")
        .icon(art("zap"))
        .loading(under_way)
        .on_press(|s: &mut App, _| s.run_schedule_now());
    let does = [
        again(x, cx),
        ui::second_button(run, cx),
        ui::second_button(pause, cx),
        ui::second_button(delete, cx),
    ];

    let figure = |name, value| Figure { name, value, about: None, mark: None };
    let last = d.runs.first().and_then(|run| run.created_at);
    let of = |status: &str| d.runs.iter().filter(|run| run.status == status).count().to_string();
    let values = vec![
        figure("Next run", next(d)),
        figure("Last run", last.map_or_else(|| "–".into(), when)),
        figure("Recently completed", of("completed")),
        figure("Recently failed", of("failed")),
    ];
    let values = ui::figures(values, if room < 640.0 { 2 } else { 4 }, cx);
    let head = ui::head_of_one(back, named, about(d), does, values, cx);

    let body = if d.runs.is_empty() {
        let none = EmptyState::new("no-runs", "No runs yet")
            .icon(Builtin::Clock)
            .message("What it runs is listed here, with its figures.");
        instead(none.build(cx))
    } else {
        runs(&d.runs, cx)
    };
    let name = ui::list_head("Latest runs", Some(d.runs.len()), [], cx);
    vec![head, ui::card(cx).w_full().shrink(0.0).child(name).child(ui::across(cx)).child(body)]
}

/// Why a run failed, or its figures.
fn came_of(run: &Run, cx: &Cx) -> Option<String> {
    if let Some(why) = run.error_message.as_deref().filter(|why| !why.trim().is_empty()) {
        return Some(why.into());
    }
    let write = |(name, value, unit): (&str, f64, Unit)| match unit {
        Unit::Euro if value < 0.0 => format!("{name} −€{}", cx.number(-value, 2)),
        Unit::Euro => format!("{name} €{}", cx.number(value, 2)),
        Unit::Percent => format!("{name} {}%", cx.number(value, 1)),
        Unit::Plain => format!("{name} {}", cx.number(value, 3)),
    };
    let all: Vec<String> = figures(run).into_iter().map(write).collect();
    (!all.is_empty()).then(|| all.join(" · "))
}

/// `1 h 5 min`, `2 min 3 s`, `12 s`.
fn took(seconds: f64) -> String {
    let all = seconds.round().max(0.0) as u64;
    match (all / 3600, all % 3600 / 60, all % 60) {
        (0, 0, 0) => "< 1 s".into(),
        (0, 0, s) => format!("{s} s"),
        (0, m, 0) => format!("{m} min"),
        (0, m, s) => format!("{m} min {s} s"),
        (h, 0, _) => format!("{h} h"),
        (h, m, _) => format!("{h} h {m} min"),
    }
}

fn runs(all: &[Run], cx: &Cx) -> El<App> {
    let wide = |px: f32| Track::Px(px);
    let columns =
        ui::Columns { tracks: vec![Track::Fr(1.0), wide(100.0), wide(84.0), wide(108.0)], ends: 2 };
    let lines = all.iter().flat_map(|run| {
        let time = run.duration_sec.map_or_else(|| "–".into(), took);
        let line = columns.line([
            ui::named(&format!("EXP-{}", run.id), came_of(run, cx), cx),
            went(run, cx),
            ui::prose(time, cx).max_lines(1),
            ui::note(run.created_at.map_or_else(|| "–".into(), when), cx).max_lines(1),
        ]);
        [ui::across(cx), line.key(format!("run-{}", run.id))]
    });
    let names = columns.names(&["Run", "State", "Took", "Started"], cx);
    col().w_full().child(names).children(lines)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_time_is_written_by_how_far_away_it_is() {
        // The 2nd of January 2027.
        let today = 20_820;
        let days = [1, 0, -1, 2, -2, -180, -181, 181];
        let words = days.map(|ahead| said(today + ahead, "06:00", today));
        let wanted = [
            "Tomorrow 06:00",
            "Today 06:00",
            "Yesterday 06:00",
            "4 Jan 06:00",
            "31 Dec 06:00",
            "6 Jul 06:00",
            "5 Jul 2026",
            "2 Jul 2027",
        ];
        assert_eq!(words, wanted);
    }

    #[test]
    fn the_time_a_run_took_is_written_in_its_two_largest_units() {
        let times = [0.2, 12.4, 60.0, 123.0, 3600.0, 3900.0].map(took);
        assert_eq!(times, ["< 1 s", "12 s", "1 min", "2 min 3 s", "1 h", "1 h 5 min"]);
    }
}
