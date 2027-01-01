//! What the person sees.

use std::cmp::Ordering;

use weft::prelude::*;
use weft::{Size, TextAlign};
use weft_kit::{
    Banner, Board, Button, ButtonSize, ButtonVariant, EmptyState, Field, IconButton, InputSize,
    MenuOption, Segmented, Spinner, StatusIndicator, Table, TextInput, ToastStack, Toggle, Tone,
    sort_rows,
};

use crate::api::Environment;
use crate::app::{App, Editor, Leave, Listing, Save, Screen, Tab, columns};
use crate::experiments_screen;
use crate::map::SiteMap;
use crate::map_screen;
use crate::panel;
use crate::symbols::symbol;

const HEADER: f32 = 48.0;
/// Round the canvas, and between the parts of a header.
const GUTTER: f32 = 10.0;
/// The room at the sides of a page that is read.
const MARGIN: f32 = 32.0;

pub fn view(s: &App, cx: &Cx) -> El<App> {
    let screen = match s.screen {
        Screen::Starting => middle(Spinner::new("starting", "Starting").build(cx)),
        Screen::SignIn => sign_in(s, cx),
        Screen::Environments => environments(s, cx),
        Screen::Diagram => match &s.editor {
            Some(e) => editor(e, cx),
            None => el(),
        },
    };
    let toasts =
        ToastStack::new("toasts", "Notices", "Close", &s.toasts, |s: &mut App| &mut s.toasts);
    let (w, h) = cx.size();
    el().size(w, h).fill(cx.theme().colors.page).child(screen).child(toasts.build(cx))
}

pub fn middle(what: El<App>) -> El<App> {
    col().w_full().h_full().align(Align::Center).justify(Justify::Center).child(what)
}

fn title(words: &str, cx: &Cx) -> El<App> {
    let t = cx.theme();
    text(words)
        .role(Role::Heading)
        .font_size(t.text.lg.size)
        .weight(t.text.weight.semibold)
        .color(t.colors.text_strong)
}

fn sign_in(s: &App, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let wrong = s.sign_in_error.is_some() && s.fields_wrong;
    let email = TextInput::new("email", "Email", &s.email)
        .invalid(wrong)
        .disabled(s.signing_in)
        .on_change(|s: &mut App, _, v| s.email = v)
        .on_submit(App::sign_in);
    let password = TextInput::new("password", "Password", &s.password)
        .password(true)
        .revealed(s.reveal)
        .invalid(wrong)
        .disabled(s.signing_in)
        .on_toggle_reveal(|s: &mut App, _| s.reveal = !s.reveal)
        .on_change(|s: &mut App, _, v| s.password = v)
        .on_submit(App::sign_in);
    let said = s
        .sign_in_error
        .as_ref()
        .map(|why| Banner::new("sign-in-error", Tone::Danger, why).build(cx).shake(s.failures));
    let form = col()
        .key("sign-in")
        .w(360.0)
        .gap(t.spacing.s4)
        .child(
            col().gap(t.spacing.s1).child(title("Welcome back", cx)).child(
                text("Sign in to continue to your workspace")
                    .font_size(t.text.sm.size)
                    .color(c.text_muted),
            ),
        )
        .children(said)
        .child(Field::new("email-field", "Email", email.build(cx)).build(cx))
        .child(Field::new("password-field", "Password", password.build(cx)).build(cx))
        .child(
            Button::new("submit", "Sign in")
                .loading(s.signing_in)
                .on_press(App::sign_in)
                .build(cx)
                .w_full(),
        )
        .child(
            text("Demo: demo@digires.eu / demo1234")
                .w_full()
                .text_align(TextAlign::Center)
                .font_size(t.text.xs.size)
                .color(c.text_muted),
        );
    middle(form)
}

/// `LEC` for people: the API's words are in capitals.
fn plain(word: &str) -> String {
    match word {
        "LEC" => "LEC".into(),
        _ => {
            let lower = word.to_lowercase().replace('_', " ");
            let mut letters = lower.chars();
            letters.next().map_or_else(String::new, |f| f.to_uppercase().chain(letters).collect())
        }
    }
}

pub const MONTHS: [&str; 12] =
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/// `28 Dec 2026` of `2026-12-28T10:00:00`.
pub fn day(stamp: &str) -> String {
    let mut parts = stamp.get(..10).unwrap_or_default().split('-');
    let mut number = || parts.next()?.parse::<usize>().ok();
    match (number(), number().and_then(|m| MONTHS.get(m.checked_sub(1)?)), number()) {
        (Some(year), Some(month), Some(day)) => format!("{day} {month} {year}"),
        _ => stamp.to_string(),
    }
}

fn cell_words(e: &Environment, col: usize) -> String {
    match col {
        0 => e.name.clone(),
        1 => plain(&e.environment_type),
        2 => e.country.clone(),
        3 => plain(&e.status),
        _ => day(&e.updated_at),
    }
}

fn compare(a: &Environment, b: &Environment, col: usize) -> Ordering {
    match col {
        0 => a.name.to_lowercase().cmp(&b.name.to_lowercase()),
        4 => a.updated_at.cmp(&b.updated_at),
        _ => cell_words(a, col).cmp(&cell_words(b, col)),
    }
}

fn environments(s: &App, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let (w, h) = cx.size();
    let some = matches!(&s.list, Listing::Ready(list) if !list.is_empty());
    let search = some.then(|| {
        TextInput::new("search", "Search environments", s.table.query())
            .placeholder("Search")
            .size(InputSize::Small)
            .leading_icon(Builtin::Search)
            .on_change(|s: &mut App, _, v| {
                s.table.set_query(v);
            })
            .build(cx)
            .w(240.0)
    });
    let header = row()
        .w_full()
        .shrink(0.0)
        .align(Align::Center)
        .gap(GUTTER)
        .child(title("Environments", cx))
        .child(el().grow(1.0))
        .children(search)
        .child(text(s.email.clone()).font_size(t.text.sm.size).color(c.text_muted))
        .child(
            Button::new("sign-out", "Sign out")
                .variant(ButtonVariant::Ghost)
                .size(ButtonSize::Compact)
                .on_press(|s: &mut App, a| s.leave_when_saved(a, Leave::SignIn))
                .build(cx),
        );
    let body = match &s.list {
        Listing::Loading => middle(Spinner::new("loading", "Loading environments").build(cx)),
        Listing::Failed(why) => middle(
            EmptyState::new("failed", "Environments couldn't be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| s.load())
                .build(cx),
        ),
        Listing::Ready(list) if list.is_empty() => middle(
            EmptyState::new("empty", "No environments yet")
                .message("Create one in the web app first.")
                .action("Refresh", |s: &mut App, _| s.load())
                .build(cx),
        ),
        Listing::Ready(list) => table(s, list, h - MARGIN * 2.0 - 32.0 - t.spacing.s4, cx),
    };
    col().size(w, h).pad(MARGIN).gap(t.spacing.s4).child(header).child(body)
}

/// The list, as high as its rows and at most `room`.
fn table(s: &App, list: &[Environment], room: f32, cx: &Cx) -> El<App> {
    let mut order: Vec<usize> = (0..list.len()).collect();
    sort_rows(&mut order, s.table.sort(), |a, b, col| compare(&list[a], &list[b], col));
    let ids: Vec<u64> = order.iter().map(|&i| list[i].id as u64).collect();
    let shown = order.clone();
    let cell = move |s: &App, cx: &Cx, row_at: usize, col: usize| {
        let Listing::Ready(list) = &s.list else { return el() };
        let e = &list[shown[row_at]];
        let (t, id) = (cx.theme(), e.id);
        let words = text(cell_words(e, col)).max_lines(1).font_size(t.text.sm.size);
        if col != 0 {
            return words.color(t.colors.text_muted);
        }
        let name = words
            .key(format!("open-{id}"))
            .role(Role::Link)
            .weight(t.text.weight.medium)
            .color(t.colors.text_strong)
            .cursor(weft::Cursor::Pointer)
            .on_press(move |s: &mut App| s.open(id));
        let busy = s.opening == Some(id);
        row()
            .align(Align::Center)
            .gap(t.spacing.s2)
            .child(name)
            .children(busy.then(|| Spinner::new("opening", "Opening").size(14.0).build(cx)))
    };
    let matches = |query: &str| {
        let query = query.trim().to_lowercase();
        let has =
            |i: &usize| (0..5).any(|c| cell_words(&list[*i], c).to_lowercase().contains(&query));
        order.iter().enumerate().filter(|(_, i)| has(i)).map(|(at, _)| at).collect()
    };
    let found: Vec<usize> = matches(s.table.query());
    let row_height = 38.0;
    let table = Table::new(
        "environments",
        "Environments",
        &columns(),
        list.len(),
        move |i| ids[i],
        cell,
        &s.table,
        |s: &App| &s.table,
        |s: &mut App| &mut s.table,
    )
    .row_height(row_height)
    .filter(matches)
    .empty_label("No environment matches.")
    .on_activate(|s: &mut App, _, id| s.open(id as i64));
    let scrolls = (found.len() + 1) as f32 * row_height + 2.0 > room;
    if scrolls { table.height(room).build(cx) } else { table.build(cx) }
}

fn save_status(e: &Editor, cx: &Cx) -> El<App> {
    let (tone, words) = match e.save {
        Save::Failed(_) | Save::Changed => (Tone::Danger, "Not saved"),
        Save::Saved if !e.busy() => (Tone::Success, "Saved"),
        _ => (Tone::Neutral, "Saving…"),
    };
    StatusIndicator::tone(tone).key("save-status").label(words).build(cx)
}

fn trouble(save: &Save, cx: &Cx) -> Option<El<App>> {
    let banner = match save {
        Save::Failed(why) => Banner::new("save-failed", Tone::Danger, why)
            .title("Your changes aren't saved")
            .action("Try again", |s: &mut App, _| s.save(false))
            .secondary_action("Discard changes", App::discard),
        Save::Changed => Banner::new(
            "save-changed",
            Tone::Warning,
            "Someone changed this diagram after you opened it. Load theirs, or replace it with yours.",
        )
        .title("Your changes aren't saved")
        .action("Load theirs", |s: &mut App, _| s.reopen())
        .secondary_action("Replace with mine", |s: &mut App, _| s.save(true)),
        _ => return None,
    };
    Some(banner.build(cx))
}

fn editor(e: &Editor, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let c = &t.colors;
    let (w, h) = cx.size();
    let results = e.tab == Tab::Experiments;
    let shut = e.panel.shut && !results;
    let beside = if shut { GUTTER } else { panel::width(GUTTER) };
    let canvas = Size::new(w - GUTTER - beside, h - HEADER - GUTTER);
    let tool = |key: &str, label: &str, glyph| {
        IconButton::new(key.to_string(), label, glyph).size(ButtonSize::Compact)
    };
    let header = row()
        .size(w, HEADER)
        .shrink(0.0)
        .align(Align::Center)
        .gap(GUTTER)
        .child(el().w(0.0))
        .child(
            tool("back", "Environments", Builtin::ArrowLeft)
                .on_press(|s: &mut App, a| s.leave_when_saved(a, Leave::Environments))
                .build(cx),
        )
        .child(
            text(e.name.clone())
                .max_lines(1)
                .font_size(t.text.md.size)
                .weight(t.text.weight.semibold)
                .color(c.text_strong),
        )
        .child(text(e.country.clone()).font_size(t.text.sm.size).color(c.text_muted))
        .child(
            Segmented::new("view", "View", ["Diagram", "Map", "Experiments"])
                .size(ButtonSize::Compact)
                .selected(Some(e.tab as usize))
                .on_select(|s: &mut App, a, i| match i {
                    1 => s.show_map(a),
                    2 => s.show_experiments(),
                    _ => {
                        s.keep_draft();
                        if let Some(e) = &mut s.editor {
                            e.tab = Tab::Diagram;
                            e.placing = None;
                        }
                    }
                })
                .build(cx),
        )
        .child(el().grow(1.0))
        .child(save_status(e, cx))
        .children((e.tab == Tab::Diagram).then(|| {
            row()
                .child(tool("undo", "Undo", Builtin::Undo).on_press(App::undo).build(cx))
                .child(tool("redo", "Redo", Builtin::Redo).on_press(App::redo).build(cx))
        }))
        .children((!results).then(|| {
            Button::new("fit", "Fit")
                .variant(ButtonVariant::Ghost)
                .size(ButtonSize::Compact)
                .on_press(move |s: &mut App, a| match &mut s.editor {
                    Some(e) if e.tab == Tab::Diagram => {
                        e.diagram.board.zoom_to_fit(canvas, false);
                    }
                    _ => s.on_map(a, |m: &mut SiteMap| m.fit(true)),
                })
                .build(cx)
        }))
        .children((!results).then(|| {
            Toggle::new("details", "Details", !e.panel.shut)
                .show_label(true)
                .variant(ButtonVariant::Ghost)
                .size(ButtonSize::Compact)
                .on_change(|s: &mut App, _, on| {
                    s.keep_draft();
                    s.edit(|e| e.panel.shut = !on);
                })
                .build(cx)
        }))
        .child(el().w(0.0));
    let (shown, panel) = match e.tab {
        Tab::Diagram => (diagram(e, canvas, cx), None),
        Tab::Map => (map_screen::map(e, canvas, cx), None),
        Tab::Experiments => (
            experiments_screen::result(e, canvas, cx),
            Some(experiments_screen::panel(e, canvas, GUTTER, cx)),
        ),
    };
    let panel = panel.or_else(|| (!shut).then(|| panel::panel(e, canvas, GUTTER, cx)));
    let over = trouble(&e.save, cx).map(|banner| {
        let width = (canvas.w - 24.0).min(560.0);
        let left = (canvas.w - width) * 0.5;
        el().absolute()
            .top(12.0)
            .left(left)
            .w(width)
            .radius(t.radii.medium)
            .fill(c.raised)
            .child(banner)
    });
    col().size(w, h).child(header).child(
        row()
            .w_full()
            .pad_start(GUTTER)
            .child(el().size(canvas.w, canvas.h).shrink(0.0).child(shown).children(over))
            .children(panel),
    )
}

fn diagram(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let board = &e.diagram.board;
    let mut menu = Vec::new();
    if e.diagram.chose_drawn() {
        let bent =
            board.wires.iter().any(|w| Some(&w.id) == board.wire.as_ref() && !w.bends.is_empty());
        menu.push(MenuOption::new("Straighten").disabled(!bent).on_press(|s: &mut App, a| {
            if let Some(e) = &mut s.editor {
                e.diagram.board.straighten();
            }
            s.touched(a);
        }));
    }
    menu.push(MenuOption::new("Delete").danger(true).disabled(!e.diagram.can_delete()).on_press(
        |s: &mut App, a| {
            if let Some(e) = &mut s.editor {
                e.diagram.board.delete_selection();
            }
            s.touched(a);
        },
    ));
    let stage = Board::new("diagram", "Network diagram", board, editor_board)
        .size(canvas.w, canvas.h)
        .tools("Select", "Pan")
        .outlines(false)
        .context_menu(&e.menu, editor_menu, menu)
        .item_view(move |it, chosen| match e.diagram.parts.get(&it.id) {
            Some(part) => symbol(part, chosen, cx),
            None => el(),
        })
        .on_change(App::touched)
        .build(cx);
    let fit = e.fit.then(|| {
        el().absolute().size(0.0, 0.0).on_interval(0.001, move |s: &mut App| {
            if let Some(e) = &mut s.editor {
                e.fit = false;
                e.diagram.board.zoom_to_fit(canvas, false);
                e.diagram.board.step(f32::MAX);
            }
        })
    });
    el().size(canvas.w, canvas.h).child(stage).children(fit)
}

fn editor_board(s: &mut App) -> &mut weft_kit::BoardModel {
    &mut s.editor.as_mut().expect("the board is of an editor").diagram.board
}

fn editor_menu(s: &mut App) -> &mut weft_kit::ContextMenuModel {
    &mut s.editor.as_mut().expect("the menu is of an editor").menu
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_of_the_api_read_as_words() {
        assert_eq!(plain("BUILDING"), "Building");
        assert_eq!(plain("LEC"), "LEC");
        assert_eq!(day("2026-12-05T10:00:00Z"), "5 Dec 2026");
        assert_eq!(day("soon"), "soon");
    }
}
