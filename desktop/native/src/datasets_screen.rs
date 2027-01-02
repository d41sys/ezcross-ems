//! The datasets: the list of them, and one with its first rows.

use weft::Size;
use weft::motion::Motion;
use weft::prelude::*;
use weft_kit::{Button, EmptyState, Fade, FadeEdge, Spinner};

use crate::api::{Dataset, Preview};
use crate::app::{App, Loaded};
use crate::datasets::{Chooser, Datasets, KINDS, ORDERS};
use crate::experiments_screen::instead;
use crate::icons::art;
use crate::screens::day;
use crate::shell;
use crate::ui::{self, Figure, Mark, NEAR, PART, Tint};

/// A column of the first rows, and how many of them are shown.
const COLUMN: f32 = 148.0;
const LINE: f32 = 36.0;
const MOST_COLUMNS: usize = 40;

pub fn datasets(s: &App, cx: &Cx) -> El<App> {
    let x = &s.datasets;
    let room = shell::room(cx);
    let inside = Size::new(room.w - 2.0, room.h - 2.0);
    let page = match (x.chosen, &x.all) {
        (Some(id), Loaded::Ready(_)) => {
            ui::page(&format!("rows-of-{id}"), inside, chosen(x, room.w, cx))
        }
        _ => ui::page("all-of-datasets", inside, list(x, cx)),
    };
    ui::frame(room, cx).child(page)
}

fn list(x: &Datasets, cx: &Cx) -> Vec<El<App>> {
    let again = Button::new("read-again", "Refresh")
        .icon(Builtin::Refresh)
        .loading(x.reading)
        .on_press(|s: &mut App, _| s.read_datasets());
    let upload = Button::new("upload", "Upload dataset")
        .icon(art("upload"))
        .on_press(|s: &mut App, _| s.ask_to_upload());
    let head = ui::head(
        ui::title("Datasets", cx),
        ui::prose("The files that runs are made with: demand, PV, weather and prices.", cx),
        Some(row().gap(NEAR).child(ui::second_button(again, cx)).child(ui::button(upload, cx))),
        None,
        cx,
    );
    let found = x.found();
    let body = match &x.all {
        Loaded::Loading => instead(Spinner::new("reading-datasets", "Loading").build(cx)),
        Loaded::Failed(why) => instead(
            EmptyState::new("datasets-failed", "Datasets could not be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| s.read_datasets())
                .build(cx),
        ),
        Loaded::Ready(all) if all.is_empty() => instead(
            EmptyState::new("no-datasets", "No datasets yet")
                .icon(Builtin::File)
                .message("Upload a CSV or a JSON file to make runs with it.")
                .action("Upload dataset", |s: &mut App, _| s.ask_to_upload())
                .build(cx),
        ),
        Loaded::Ready(_) if found.is_empty() => instead(
            EmptyState::new("no-dataset-found", "No matching datasets")
                .icon(Builtin::Search)
                .message("Look for something else, or show all datasets.")
                .action("Show all", |s: &mut App, _| {
                    (s.datasets.words, s.datasets.kind) = (String::new(), None);
                })
                .build(cx),
        ),
        Loaded::Ready(_) => lines(&found, cx),
    };
    let card = ui::card(cx).w_full().shrink(0.0);
    vec![head, card.child(choosers(x, found.len(), cx)).child(ui::across(cx)).child(body)]
}

fn choosers(x: &Datasets, found: usize, cx: &Cx) -> El<App> {
    let open = |which| move |s: &mut App, open: bool| s.datasets.open = open.then_some(which);
    let kinds = ui::Picker {
        key: "dataset-kind",
        name: "Type",
        names: ["All types"].into_iter().chain(KINDS.iter().map(|(_, name)| *name)).collect(),
        at: x.kind.map_or(0, |at| at + 1),
        open: x.open == Some(Chooser::Kind),
    };
    let orders = ui::Picker {
        key: "dataset-order",
        name: "Order",
        names: ORDERS.into(),
        at: x.order,
        open: x.open == Some(Chooser::Order),
    };
    let chosen_with = [
        kinds.build(cx, open(Chooser::Kind), |s, at| s.datasets.kind = at.checked_sub(1)),
        orders.build(cx, open(Chooser::Order), |s, at| s.datasets.order = at),
        ui::find("find-dataset", "Search datasets", &x.words, cx, |s, _, words| {
            s.datasets.words = words;
        }),
    ];
    ui::list_head("Files", matches!(x.all, Loaded::Ready(_)).then_some(found), chosen_with, cx)
}

fn kind(d: &Dataset, cx: &Cx) -> El<App> {
    let name = KINDS.iter().find(|(kind, _)| *kind == d.category).map_or("Other", |k| k.1);
    let tint = match d.category.as_str() {
        "DEMAND" => Tint::Violet,
        "PV" => Tint::Warning,
        "WEATHER" => Tint::Info,
        "TARIFF" => Tint::Success,
        _ => Tint::Plain,
    };
    ui::badge(name, tint, Mark::Nothing, cx)
}

/// A size with its decimals, and the largest unit in which it is not less than 1.
fn in_units(bytes: u64) -> (f64, usize, &'static str) {
    let (mut size, mut unit) = (bytes as f64, "B");
    for larger in ["KB", "MB", "GB"] {
        // What would be written as 1024 is 1 of the next.
        if size < 1023.5 {
            break;
        }
        (size, unit) = (size / 1024.0, larger);
    }
    (size, usize::from(unit != "B" && size < 99.95), unit)
}

pub fn size(bytes: u64, cx: &Cx) -> String {
    let (size, decimals, unit) = in_units(bytes);
    format!("{} {unit}", cx.number(size, decimals))
}

fn rows(d: &Dataset, cx: &Cx) -> String {
    d.row_count.map_or_else(|| "–".into(), |n| cx.number(n as f64, 0))
}

fn lines(found: &[&Dataset], cx: &Cx) -> El<App> {
    let t = cx.theme();
    let wide = |px: f32| Track::Px(px);
    let columns = ui::Columns {
        tracks: vec![Track::Fr(1.0), wide(116.0), wide(72.0), wide(72.0), wide(88.0), wide(14.0)],
        ends: 2,
    };
    let lines = found.iter().flat_map(|d| {
        let id = d.id;
        let about = match (d.dates(), &d.description) {
            (Some((from, to)), _) => Some(format!("{} to {}", day(from), day(to))),
            (None, about) => about.clone(),
        };
        let line = columns.line([
            ui::named(&d.name, about, cx),
            kind(d, cx),
            ui::prose(rows(d, cx), cx).max_lines(1),
            ui::prose(size(d.file_size_bytes, cx), cx).max_lines(1),
            ui::note(day(&d.created_at), cx).max_lines(1),
            icon(Builtin::ChevronRight).size(14.0).color(t.colors.text_muted).el(),
        ]);
        let line = line.key(format!("dataset-{id}"));
        let line = line.hover_fill(ui::wash(t)).animate(Motion::ease(0.12));
        let line =
            ui::pressable(line, &d.name, cx).on_press(move |s: &mut App| s.look_at_dataset(id));
        [ui::across(cx), line]
    });
    // The line above the names is the one below the choosers.
    let names = columns.names(&["Name", "Type", "Rows", "Size", "Added"], cx);
    col().w_full().hover_group().child(names).children(lines)
}

fn chosen(x: &Datasets, room: f32, cx: &Cx) -> Vec<El<App>> {
    let back = ui::tool("all-datasets", "All datasets", Builtin::ArrowLeft, cx, |b| {
        b.on_press(|s: &mut App, _| s.datasets.chosen = None)
    });
    let Some(d) = x.chosen() else {
        let gone = EmptyState::new("dataset-gone", "This dataset is not there any more")
            .icon(Builtin::File)
            .message("It was deleted, or you can't see it.")
            .action("All datasets", |s: &mut App, _| s.datasets.chosen = None);
        return vec![ui::card(cx).w_full().shrink(0.0).child(instead(gone.build(cx)))];
    };
    let named = row()
        .w_full()
        .gap(NEAR)
        .align(Align::Center)
        .child(ui::title(d.name.clone(), cx).min_w(0.0).shrink(1.0).max_lines(1).tooltip_when_cut())
        .child(kind(d, cx));
    let about = d.description.as_deref().filter(|words| !words.trim().is_empty());
    let about = about.map_or_else(|| format!("Added {}", day(&d.created_at)), str::to_string);
    let delete = Button::new("delete-dataset", "Delete")
        .icon(art("trash"))
        .on_press(|s: &mut App, _| s.ask_to_delete_dataset());
    let download = Button::new("download-dataset", "Download")
        .icon(art("download"))
        .loading(x.saving == Some(d.id))
        .on_press(App::ask_where_to_save);
    let buttons = [download, delete].map(|b| ui::second_button(b, cx));
    let figure = |name, value| Figure { name, value, about: None, mark: None };
    let (from, to) = d.dates().map_or(("–".into(), "–".into()), |(a, b)| (day(a), day(b)));
    let figures = vec![
        figure("Rows", rows(d, cx)),
        figure("Size", size(d.file_size_bytes, cx)),
        figure("From", from),
        figure("To", to),
    ];
    let figures = ui::figures(figures, if room < 640.0 { 2 } else { 4 }, cx);
    let head = ui::head_of_one(back, named, about, buttons, figures, cx);

    let id = d.id;
    let (said, body) = match &x.preview {
        Loaded::Loading => (None, instead(Spinner::new("preview", "Loading").build(cx))),
        Loaded::Failed(why) => {
            let failed = EmptyState::new("preview-failed", "The rows could not be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", move |s: &mut App, _| s.look_at_dataset(id));
            (None, instead(failed.build(cx)))
        }
        Loaded::Ready(p) if p.rows.is_empty() || p.columns.is_empty() => {
            let none = EmptyState::new("preview-empty", "No rows to show")
                .icon(Builtin::File)
                .message("The file is empty, or is not a CSV file.");
            (None, instead(none.build(cx)))
        }
        Loaded::Ready(p) => (Some(part(p, d, cx)), table(p, cx)),
    };
    let name = row()
        .w_full()
        .h(48.0)
        .pad_xy(PART + 4.0, 0.0)
        .gap(PART)
        .align(Align::Center)
        .child(ui::name("First rows", cx).grow(1.0))
        .children(said.map(|said| ui::note(said, cx).max_lines(1)));
    let rows = ui::card(cx).w_full().shrink(0.0).child(name).child(ui::across(cx)).child(body);
    vec![head, rows]
}

/// How much of the file is shown.
fn part(p: &Preview, d: &Dataset, cx: &Cx) -> String {
    let whole = |n: usize| cx.number(n as f64, 0);
    let mut said = match d.row_count {
        Some(all) if all > p.rows.len() as u64 => {
            format!("{} of {} rows", whole(p.rows.len()), cx.number(all as f64, 0))
        }
        _ => format!("{} rows", whole(p.rows.len())),
    };
    if p.columns.len() > MOST_COLUMNS {
        said += &format!(" · {MOST_COLUMNS} of {} columns", whole(p.columns.len()));
    }
    said
}

/// It scrolls sideways when its columns do not fit, and fades where there are more of them.
fn table(p: &Preview, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let columns = p.columns.len().min(MOST_COLUMNS);
    let least = columns as f32 * COLUMN + (columns - 1) as f32 * PART + 2.0 * (PART + 4.0);
    let line =
        || el().w_full().grid(vec![Track::Fr(1.0); columns]).gap(PART).pad_xy(PART + 4.0, 0.0);
    let cell = |words: El<App>| {
        row()
            .min_w(0.0)
            .h(LINE)
            .align(Align::Center)
            .child(words.min_w(0.0).shrink(1.0).max_lines(1).tooltip_when_cut())
    };
    let names = p.columns.iter().take(columns).map(|name| cell(ui::label(name.clone(), cx)));
    let names = line().fill(t.colors.sunken).children(names);
    let lines = p.rows.iter().flat_map(|values| {
        let values = values.iter().take(columns);
        let cells = values.map(|value| cell(ui::prose(value.clone(), cx)));
        [ui::across(cx), line().children(cells)]
    });
    let all = col().w_full().min_w(least).shrink(0.0).child(names).children(lines);

    let (before, after) = cx.scroll("first-rows").map_or((false, false), |s| {
        (s.offset.x > 0.5, s.offset.x + s.viewport.w < s.content.w - 0.5)
    });
    let corners = [0.0, 0.0, 11.0, 11.0];
    // The arrow keys scroll it while it has the focus.
    let all = row()
        .key("first-rows")
        .role(Role::Group)
        .label("First rows")
        .w_full()
        .scroll_x()
        .radius_corners(corners)
        .focusable()
        .focus_ring(t.colors.focus_ring)
        .child(all);
    let fades = |over: El<App>, base| {
        let fade = |edge| Fade::new(edge).size(20.0).base(base).build(cx);
        over.absolute()
            .left(0.0)
            .right(0.0)
            .ignore_pointer()
            .children(before.then(|| fade(FadeEdge::Start)))
            .children(after.then(|| fade(FadeEdge::End)))
    };
    let body = fades(el().top(LINE).bottom(0.0), t.colors.raised);
    el().w_full()
        .child(all)
        .child(fades(el().top(0.0).h(LINE), t.colors.sunken))
        .child(body.clip().radius_corners(corners))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_size_is_written_in_the_largest_unit_that_fits() {
        let write = |bytes| {
            let (size, decimals, unit) = in_units(bytes);
            format!("{size:.decimals$} {unit}")
        };
        let sizes = [0, 1023, 1024, 1536, 110_000, 1_048_500, 5_242_880];
        let wanted = ["0 B", "1023 B", "1.0 KB", "1.5 KB", "107 KB", "1.0 MB", "5.0 MB"];
        assert_eq!(sizes.map(write), wanted);
    }
}
