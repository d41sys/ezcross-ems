//! The activity log: what changed, who did it and where, by day.

use weft::Size;
use weft::motion::Motion;
use weft::prelude::*;
use weft_kit::{Button, EmptyState, InputSize, Select, Spinner, TextInput};

use crate::activity::{self, Activity, Chooser, Day, KINDS, Log, PAGE};
use crate::api::Change;
use crate::app::{App, Listing, Loaded};
use crate::experiments_screen::instead;
use crate::icons::art;
use crate::screens::{MONTHS, plain};
use crate::shell;
use crate::ui::{self, GAP, Mark, NEAR, PART, Tint};

pub fn activity(s: &App, cx: &Cx) -> El<App> {
    let x = &s.activity;
    let again = Button::new("read-again", "Refresh")
        .icon(Builtin::Refresh)
        .loading(x.reading)
        .on_press(|s: &mut App, _| s.refresh_activity());
    let about = "Every change to your environments, runs, schedules and datasets, newest first.";
    let head = ui::head(
        ui::title("Activity", cx),
        ui::prose(about, cx),
        Some(ui::second_button(again, cx)),
        None,
        cx,
    );
    let (body, below) = match &x.log {
        Loaded::Loading => (instead(Spinner::new("log", "Loading").build(cx)), None),
        Loaded::Failed(why) => {
            let failed = EmptyState::new("log-failed", "Activity could not be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| s.refresh_activity());
            (instead(failed.build(cx)), None)
        }
        Loaded::Ready(log) if log.days.is_empty() => (instead(nothing(x, cx)), None),
        Loaded::Ready(log) => (lines(s, log, cx), Some(pages(x, log, cx))),
    };
    let list = ui::card(cx)
        .w_full()
        .shrink(0.0)
        .child(choosers(s, cx))
        .child(ui::across(cx))
        .child(body)
        .children(below.into_iter().flat_map(|below| [ui::across(cx), below]));
    let room = shell::room(cx);
    // Another page begins at its top.
    let inside = Size::new(room.w - 2.0, room.h - 2.0);
    ui::frame(room, cx).child(ui::page(&format!("activity-{}", x.page), inside, [head, list]))
}

fn nothing(x: &Activity, cx: &Cx) -> El<App> {
    if x.narrowed() {
        return EmptyState::new("log-none-found", "No matching activity")
            .icon(Builtin::Search)
            .message("Look for something else, or show all changes.")
            .action("Show all", |s: &mut App, _| {
                s.narrow(|x| (x.words, x.kind, x.environment) = (String::new(), None, None));
            })
            .build(cx);
    }
    EmptyState::new("log-empty", "No activity yet")
        .icon(Builtin::Clock)
        .message("What you make, change and run is listed here.")
        .build(cx)
}

/// A list of `names` that changes are chosen with. The first of them is all changes.
fn chooser<'a>(
    which: Chooser,
    x: &Activity,
    names: impl Iterator<Item = &'a str>,
    at: usize,
    cx: &Cx,
    choose: impl Fn(&mut Activity, usize) + 'static,
) -> El<App> {
    let open = x.open == Some(which);
    let (key, said) = match which {
        Chooser::Kind => ("change-kind", "Type"),
        Chooser::Environment => ("change-environment", "Environment"),
    };
    ui::select(cx.theme().text.xs.size, open, cx, |cx| {
        let mut select = Select::new(key, said)
            .selected(Some(at))
            .open(open)
            .on_open(move |s: &mut App, open| s.activity.open = open.then_some(which))
            .on_choose(move |s: &mut App, at| s.narrow(|x| choose(x, at)));
        for name in names {
            select = select.option(name);
        }
        select.build(cx)
    })
    .w(152.0)
    .shrink(1.0)
}

fn choosers(s: &App, cx: &Cx) -> El<App> {
    let x = &s.activity;
    let environments: Vec<(i64, &str)> = match &s.list {
        Listing::Ready(all) => all.iter().map(|e| (e.id, e.name.as_str())).collect(),
        _ => Vec::new(),
    };
    let at = environments.iter().position(|(id, _)| Some(*id) == x.environment);
    let ids: Vec<i64> = environments.iter().map(|(id, _)| *id).collect();
    let names = environments.iter().map(|(_, name)| *name);
    let places = chooser(
        Chooser::Environment,
        x,
        ["All environments"].into_iter().chain(names),
        at.map_or(0, |at| at + 1),
        cx,
        move |x, at| x.environment = at.checked_sub(1).map(|at| ids[at]),
    );
    let kinds = chooser(
        Chooser::Kind,
        x,
        ["All types"].into_iter().chain(KINDS.iter().map(|(_, name, _)| *name)),
        x.kind.map_or(0, |at| at + 1),
        cx,
        |x, at| x.kind = at.checked_sub(1),
    );
    let search = ui::search("find-change", cx, |cx| {
        TextInput::new("find-change", "Search activity", x.words.as_str())
            .placeholder("Search")
            .size(InputSize::Small)
            .leading_icon(Builtin::Search)
            .clearable(true)
            .on_change(|s: &mut App, a, words| s.look_for(a, words))
            .build(cx)
            .pad_end(1.0)
    });
    let count = match &x.log {
        Loaded::Ready(log) => Some(ui::count(log.total, cx)),
        _ => None,
    };
    row()
        .w_full()
        .pad(PART)
        .pad_start(PART + 4.0)
        .gap(GAP)
        .align(Align::Center)
        .child(ui::name("Changes", cx))
        .children(count)
        .child(el().grow(1.0))
        .child(kinds)
        .child(places)
        .child(search.w(200.0).shrink(1.0))
}

fn day_name(day: i64, today: i64) -> String {
    match today - day {
        0 => "Today".into(),
        1 => "Yesterday".into(),
        _ => {
            let date = activity::date(day);
            format!("{} {} {}", date.day, MONTHS[usize::from(date.month) - 1], date.year)
        }
    }
}

fn lines(s: &App, log: &Log, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let today = activity::today();
    let day = |(i, day): (usize, &Day)| {
        let name = row()
            .w_full()
            .h(36.0)
            .pad_xy(PART + 4.0, 0.0)
            .gap(NEAR)
            .align(Align::Center)
            .fill(t.colors.sunken)
            .child(ui::label(day_name(day.date, today), cx).role(Role::Heading));
        let above = (i > 0).then(|| ui::across(cx));
        let lines =
            day.changes.iter().flat_map(|(clock, one)| [ui::across(cx), line(s, clock, one, cx)]);
        above.into_iter().chain([name]).chain(lines).collect::<Vec<_>>()
    };
    col().w_full().hover_group().children(log.days.iter().enumerate().flat_map(day))
}

/// `EXP-54`, as the web app writes it.
fn number(change: &Change) -> String {
    let letters = match change.object_type.as_str() {
        "environment" => "ENV",
        "environment_run" | "simulation" => "SIM",
        "experiment" => "EXP",
        "forecast_task" => "FC",
        "schedule" => "SCH",
        _ => "DS",
    };
    format!("{letters}-{}", change.object_id)
}

fn did(change: &Change) -> &'static str {
    match (change.action.as_str(), change.object_type.as_str()) {
        ("ran", _) if change.category == "forecast" => "ran forecast",
        ("ran", "experiment") => "ran optimisation",
        ("ran", _) => "ran experiment",
        ("uploaded", _) => "uploaded dataset",
        ("created", "environment") => "created environment",
        (_, "schedule") => "scheduled",
        ("created", _) => "created forecast",
        (_, "environment") => "updated environment",
        _ => "updated forecast",
    }
}

fn state(status: &str) -> Tint {
    match status {
        "completed" | "published" | "enabled" => Tint::Success,
        "failed" => Tint::Danger,
        "running" => Tint::Info,
        "queued" | "pending" => Tint::Warning,
        _ => Tint::Plain,
    }
}

fn line(s: &App, clock: &str, change: &Change, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let glyph = KINDS.iter().find(|(kind, ..)| *kind == change.category).map_or("runs", |k| k.2);
    let status = change.status.as_deref();
    let badge = status.map(|word| ui::badge(plain(word), state(word), Mark::Dot, cx));
    let who = change.actor_name.as_deref().unwrap_or("Someone");
    let mut about = format!("{} · {who} {}", number(change), did(change));
    // An environment is its own place.
    let place = change.environment_name.as_deref().filter(|_| change.object_type != "environment");
    let detail = change.detail.as_deref().map(|word| match change.object_type.as_str() {
        "environment" => plain(&word.to_uppercase()),
        _ => word.replace('_', " "),
    });
    let schedule = (change.object_type == "experiment" && change.schedule_id.is_some())
        .then_some("via schedule");
    for more in [place, detail.as_deref(), schedule].into_iter().flatten() {
        about += " · ";
        about += more;
    }
    let name = ui::name(change.object_name.clone(), cx)
        .weight(t.text.weight.medium)
        .max_lines(1)
        .min_w(0.0)
        .shrink(1.0)
        .tooltip_when_cut();
    let words = col()
        .grow(1.0)
        .w(0.0)
        .gap(3.0)
        .child(row().w_full().gap(NEAR).align(Align::Center).child(name).children(badge))
        .child(ui::note(about, cx).max_lines(1).tooltip_when_cut());
    let to = activity::leads_to(change);
    let opening = s.opening.is_some() && s.activity.opening.as_ref() == Some(&change.id);
    // The arrow has its place in every line, so that the times are under one another.
    let end = match to {
        Some(_) if opening => Spinner::new("opening", "Opening").size(14.0).build(cx),
        Some(_) => icon(Builtin::ChevronRight).size(14.0).color(t.colors.text_muted).el(),
        None => el(),
    };
    let line = row()
        .key(format!("change-{}", change.id))
        .w_full()
        .h(56.0)
        .pad_xy(PART + 4.0, 0.0)
        .gap(PART)
        .align(Align::Center)
        .child(icon(art(glyph)).size(16.0).color(t.colors.text_body).el().shrink(0.0))
        .child(words)
        .child(ui::note(clock, cx).shrink(0.0))
        .child(row().size(14.0, 14.0).shrink(0.0).center().child(end));
    let Some(to) = to else { return line };
    let id = change.id.clone();
    ui::pressable(line.hover_fill(ui::wash(t)).animate(Motion::ease(0.12)), &change.object_name, cx)
        .on_press_with(move |s: &mut App, a| s.open_change(a, &id, to))
}

fn pages(x: &Activity, log: &Log, cx: &Cx) -> El<App> {
    let first = x.page * PAGE;
    let shown: usize = log.days.iter().map(|day| day.changes.len()).sum();
    let turn = |key: &str, does: &str, glyph: Builtin, to: Option<usize>| {
        ui::tool(key, does, glyph, cx, |b| {
            let b = b.disabled(to.is_none() || x.reading);
            b.on_press(move |s: &mut App, _| to.into_iter().for_each(|to| s.turn_to(to)))
        })
    };
    let older = (x.page < log.last_page()).then_some(x.page + 1);
    row()
        .w_full()
        .pad(PART)
        .pad_start(PART + 4.0)
        .gap(NEAR)
        .align(Align::Center)
        .child(ui::note(format!("{}–{} of {}", first + 1, first + shown, log.total), cx).grow(1.0))
        .child(turn("newer", "Newer changes", Builtin::ChevronLeft, x.page.checked_sub(1)))
        .child(turn("older", "Older changes", Builtin::ChevronRight, older))
}
