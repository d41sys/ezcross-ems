//! What the person sees: signing in, and the environments. An open one is in `editor_screen`.

use weft::Size;
use weft::motion::Motion;
use weft::prelude::*;
use weft_kit::{
    Banner, Button, ButtonSize, ButtonVariant, EmptyState, InputSize, Segmented, Spinner,
    TextInput, ToastStack, Tone,
};

use crate::activity_screen::activity;
use crate::api::Environment;
use crate::app::{App, Entry, Kinds, Listing, Screen, TAKEN};
use crate::datasets_screen::datasets;
use crate::editor_screen::editor;
use crate::icons::art;
use crate::manage_screen;
use crate::schedules_screen::schedules;
use crate::shell;
use crate::ui::{self, Figure, GAP, Mark, NEAR, PART, Tint};

pub fn view(s: &App, cx: &Cx) -> El<App> {
    let screen = match s.screen {
        Screen::Starting => alone(Spinner::new("starting", "Starting").build(cx)),
        Screen::SignIn => sign_in(s, cx),
        Screen::Environments => shell::window(s, environments(s, cx), cx),
        Screen::Activity => shell::window(s, activity(s, cx), cx),
        Screen::Datasets => shell::window(s, datasets(s, cx), cx),
        Screen::Schedules => shell::window(s, schedules(s, cx), cx),
        Screen::Diagram => match &s.editor {
            Some(e) => shell::window(s, editor(e, s.filling, cx), cx),
            None => el(),
        },
    };
    let toasts =
        ToastStack::new("toasts", "Notices", "Close", &s.toasts, |s: &mut App| &mut s.toasts);
    let (w, h) = cx.size();
    el().size(w, h)
        .fill(cx.theme().colors.page)
        .child(screen)
        .children(manage_screen::dialog(s, cx).into_iter().flatten())
        .child(toasts.build(cx))
}

/// A screen with one thing in its middle.
fn alone(what: El<App>) -> El<App> {
    let bar = shell::bare_bar().absolute().left(0.0).top(0.0);
    el().w_full().h_full().child(ui::middle(what)).child(bar)
}

/// A field of the sign-in screen with its name over it, and what is wrong with it under it.
fn typed(
    s: &App,
    field: Entry,
    cx: &Cx,
    finish: impl FnOnce(TextInput<App>, &Cx) -> El<App>,
) -> El<App> {
    let t = cx.theme();
    let (key, label, value) = match field {
        Entry::Name => ("name", "Name", &s.name),
        Entry::Email => ("email", "Email", &s.email),
        Entry::Password => ("password", "Password", &s.password),
    };
    let fault = s.fault.filter(|(of, _)| *of == field);
    let wrong = fault.is_some() || s.sign_in_error.is_some() && s.fields_wrong;
    let input = ui::field(key, t.text.sm.size, cx, |cx| {
        let input = TextInput::new(key, label, value)
            .size(InputSize::Small)
            .invalid(wrong)
            .disabled(s.signing_in)
            .on_change(move |s: &mut App, _, v| {
                s.fault.take_if(|(of, _)| *of == field);
                *match field {
                    Entry::Name => &mut s.name,
                    Entry::Email => &mut s.email,
                    Entry::Password => &mut s.password,
                } = v;
            })
            .on_submit(|s: &mut App, a| if s.joining { s.register(a) } else { s.sign_in(a) });
        finish(input, cx)
    });
    let under = fault.map(|(_, why)| {
        let why = ui::note(why, cx).color(Tint::Danger.hue(t).ink).role(Role::Alert);
        let way = (s.fault == Some((Entry::Email, TAKEN)))
            .then(|| small("sign-in-instead", "Sign in", cx, |s, a| s.join(a, false)));
        // The button is higher than the words, and what is under it stays where it is.
        let line = row().h(t.text.xs.line).gap(NEAR).align(Align::Center);
        line.child(why).children(way).shake(s.failures)
    });
    let hint =
        (s.joining && field == Entry::Password && fault.is_none() && s.sign_in_error.is_none())
            .then(|| ui::note("At least 8 characters.", cx));
    ui::labelled(label, input, cx).w_full().children(under).children(hint)
}

/// A way on from the sign-in screen that is not its main one.
fn small(key: &str, words: &str, cx: &Cx, does: fn(&mut App, &mut Act)) -> El<App> {
    Button::new(key, words)
        .variant(ButtonVariant::Ghost)
        .size(ButtonSize::XSmall)
        .on_press(does)
        .build(cx)
}

fn sign_in(s: &App, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let said = s
        .sign_in_error
        .as_ref()
        .map(|why| Banner::new("sign-in-error", Tone::Danger, why).build(cx).shake(s.failures));
    let (title, why, does) = if s.joining {
        ("Create account", "Start planning district flexibility.", "Create account")
    } else if s.unsaved() {
        ("Welcome back", "Your last changes are not saved yet. Sign in to save them.", "Sign in")
    } else {
        ("Welcome back", "Sign in to continue to your workspace", "Sign in")
    };
    // All of the form has to be in the lowest window.
    let why = (!s.joining || said.is_none()).then(|| ui::prose(why, cx));
    let welcome = text(title)
        .role(Role::Heading)
        .font_size(t.text.xl.size)
        .weight(t.text.weight.semibold)
        .color(t.colors.text_strong);
    let name = s.joining.then(|| typed(s, Entry::Name, cx, TextInput::build));
    let password = typed(s, Entry::Password, cx, |input, cx| {
        input
            .password(true)
            .revealed(s.reveal)
            .on_toggle_reveal(|s: &mut App, _| s.reveal = !s.reveal)
            .build(cx)
            .pad_end(1.0)
    });
    let submit = Button::new("submit", does)
        .size(ButtonSize::Large)
        .loading(s.signing_in)
        .on_press(|s: &mut App, a| if s.joining { s.register(a) } else { s.sign_in(a) });
    // Changes that wait for their owner are not left for another account.
    let ways = (!s.unsaved()).then(|| {
        let ways = if s.joining {
            vec![small("have-account", "I have an account", cx, |s, a| s.join(a, false))]
        } else {
            vec![
                small("create-account", "Create an account", cx, |s, a| s.join(a, true)),
                small("use-demo", "Use the demo account", cx, App::use_demo),
            ]
        };
        row().w_full().justify(Justify::Center).gap(NEAR).children(ways)
    });
    let form = ui::card(cx)
        .key(if s.joining { "register" } else { "sign-in" })
        .w(414.0)
        .pad(24.0)
        .gap(PART + 4.0)
        .align(Align::Center)
        .child(shell::lockup(cx))
        .child(col().align(Align::Center).gap(3.0).child(welcome).children(why))
        .children(said.map(|said| said.w_full()))
        .children(name)
        .child(typed(s, Entry::Email, cx, TextInput::build))
        .child(password)
        .child(submit.build(cx).radius(8.0).w_full())
        .children(ways);
    alone(form)
}

/// `Draft` of `DRAFT`, and the word of the web app for a community.
pub fn plain(word: &str) -> String {
    if word == "LEC" {
        return "Energy community".into();
    }
    let lower = word.to_lowercase().replace('_', " ");
    let mut letters = lower.chars();
    letters.next().map_or_else(String::new, |f| f.to_uppercase().chain(letters).collect())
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

/// The ones of this kind that have `query` in what is shown of them, the last changed first.
fn found<'a>(all: &'a [Environment], kinds: Kinds, query: &str) -> Vec<&'a Environment> {
    let query = query.trim().to_lowercase();
    let of_kind = |e: &&Environment| match kinds {
        Kinds::All => true,
        Kinds::Communities => e.community(),
        Kinds::Buildings => !e.community(),
    };
    let has = |e: &&Environment| {
        let about = e.description.as_deref().unwrap_or_default();
        [&e.name, about, &plain(&e.environment_type), &e.country, &plain(&e.status)]
            .iter()
            .any(|words| words.to_lowercase().contains(&query))
    };
    let mut found: Vec<_> = all.iter().filter(of_kind).filter(has).collect();
    found.sort_by(|a, b| b.updated_at.cmp(&a.updated_at));
    found
}

fn environments(s: &App, cx: &Cx) -> El<App> {
    let room = shell::room(cx);
    let all: Option<&[Environment]> = match &s.list {
        Listing::Ready(list) => Some(list),
        _ => None,
    };
    let count = |of: fn(&Environment) -> bool| {
        all.map_or_else(|| "–".into(), |all| all.iter().filter(|e| of(e)).count().to_string())
    };
    let figure = |name, value, about, glyph, tint| Figure {
        name,
        value,
        about: Some(about),
        mark: Some((glyph, tint)),
    };
    let figures = vec![
        figure("Total environments", count(|_| true), "In this workspace", "cube", Tint::Info),
        figure(
            "Communities",
            count(Environment::community),
            "Several buildings",
            "users",
            Tint::Violet,
        ),
        figure("Buildings", count(|e| !e.community()), "One site each", "building", Tint::Warning),
        figure(
            "Published",
            count(|e| e.status == "PUBLISHED"),
            "Ready for others",
            "circle-check",
            Tint::Success,
        ),
    ];
    let refresh = Button::new("refresh", "Refresh")
        .icon(Builtin::Refresh)
        .disabled(matches!(s.list, Listing::Loading))
        .on_press(|s: &mut App, _| s.load());
    let new = Button::new("new-environment-button", "New environment")
        .icon(Builtin::Plus)
        .on_press(|s: &mut App, _| s.new_environment());
    let head = ui::head(
        ui::title("Environments", cx),
        ui::prose("Open an environment to set up its energy system and run experiments.", cx),
        Some(row().gap(8.0).child(ui::second_button(refresh, cx)).child(ui::button(new, cx))),
        Some(ui::figures(figures, if room.w < 640.0 { 2 } else { 4 }, cx)),
        cx,
    );
    let empty = |what: EmptyState<App>| el().w_full().h(260.0).child(ui::middle(what.build(cx)));
    let body = match &s.list {
        Listing::Loading => el()
            .w_full()
            .h(260.0)
            .child(ui::middle(Spinner::new("loading", "Loading environments").build(cx))),
        Listing::Failed(why) => empty(
            EmptyState::new("failed", "Environments couldn't be loaded")
                .icon(Builtin::CircleAlert)
                .message(why)
                .action("Try again", |s: &mut App, _| s.load()),
        ),
        Listing::Ready(list) if list.is_empty() => empty(
            EmptyState::new("empty", "No environments yet")
                .icon(Builtin::Cube)
                .message("Create the first one to model buildings, energy communities and assets.")
                .action("New environment", |s: &mut App, _| s.new_environment()),
        ),
        Listing::Ready(list) => {
            let found = found(list, s.kinds, &s.query);
            if found.is_empty() {
                empty(
                    EmptyState::new("none-found", "No environment matches")
                        .icon(Builtin::Search)
                        .message("Look for other words, or among all kinds."),
                )
            } else {
                let columns = if room.w < 700.0 { 1 } else { 2 };
                el().w_full()
                    .grid(vec![Track::Fr(1.0); columns])
                    .pad(PART)
                    .gap(PART)
                    .children(found.into_iter().map(|e| card(e, s.opening == Some(e.id), cx)))
            }
        }
    };
    let list = ui::card(cx).w_full().shrink(0.0).child(list_head(s, all, cx)).child(ui::across(cx));
    let inside = Size::new(room.w - 2.0, room.h - 2.0);
    ui::frame(room, cx).child(ui::page("environments", inside, [head, list.child(body)]))
}

fn list_head(s: &App, all: Option<&[Environment]>, cx: &Cx) -> El<App> {
    let kinds = ui::choices(cx, |cx| {
        Segmented::new("kinds", "Kind", ["All", "Communities", "Buildings"])
            .size(ButtonSize::Compact)
            .selected(Some(s.kinds as usize))
            .on_select(|s: &mut App, _, i| {
                s.kinds = [Kinds::All, Kinds::Communities, Kinds::Buildings][i];
            })
            .build(cx)
    });
    let search = ui::search("search", cx, |cx| {
        TextInput::new("search", "Search environments", &s.query)
            .placeholder("Search environments")
            .size(InputSize::Small)
            .leading_icon(Builtin::Search)
            .clearable(true)
            .on_change(|s: &mut App, _, v| s.query = v)
            .build(cx)
            .pad_end(1.0)
    });
    row()
        .w_full()
        .pad(PART)
        .pad_start(PART + 4.0)
        .gap(GAP)
        .align(Align::Center)
        .child(ui::name("Workspace environments", cx).max_lines(1))
        .children(all.map(|all| ui::count(all.len(), cx)))
        .child(kinds.shrink(0.0))
        .child(el().grow(1.0))
        .child(search.w(224.0).shrink(1.0))
}

/// Whether an environment is published.
pub fn state_badge(status: &str, cx: &Cx) -> El<App> {
    let tint = if status == "PUBLISHED" { Tint::Success } else { Tint::Plain };
    ui::badge(plain(status), tint, Mark::Dot, cx)
}

fn card(e: &Environment, opening: bool, cx: &Cx) -> El<App> {
    let t = cx.theme();
    let id = e.id;
    let kind = if e.community() {
        ui::badge(plain(&e.environment_type), Tint::Violet, Mark::Picture("users"), cx)
    } else {
        ui::badge(plain(&e.environment_type), Tint::Info, Mark::Picture("building"), cx)
    };
    let state = if opening {
        Spinner::new("opening", "Opening").size(14.0).build(cx)
    } else {
        state_badge(&e.status, cx)
    };
    let about = e.description.as_deref().map(str::trim).filter(|words| !words.is_empty());
    let runs = match e.experiment_count {
        0 => "None".into(),
        n => n.to_string(),
    };
    let facts =
        [("Country", e.country.clone()), ("Experiments", runs), ("Updated", day(&e.updated_at))];
    let facts = facts.into_iter().map(|(name, value)| {
        let value = ui::name(value, cx).weight(t.text.weight.medium).max_lines(1);
        col().child(ui::note(name, cx)).child(value)
    });
    // In the corner of the card, as far from its top as from its side.
    let (copied, words) = (e.name.clone(), format!("Make a copy of {}", e.name));
    let copy = ui::tool(format!("copy-{id}"), "Make a copy", art("copy"), cx, |b| {
        b.on_press(move |s: &mut App, _| s.copy_environment(id, &copied))
    });
    let copy = copy.label(words).absolute().top(9.0).right(9.0);
    let card = col()
        .key(format!("open-{id}"))
        // Its words are cut, and do not make its column wider.
        .min_w(0.0)
        .pad(PART + 2.0)
        .gap(PART)
        .radius(ui::CARD)
        .fill(t.colors.raised)
        .border(1.0, t.colors.line)
        .hover_border(t.colors.line_strong)
        .hover_fill(t.colors.raised.mix(t.colors.text_strong, 0.02))
        .animate(Motion::ease(0.12))
        .child(
            col()
                .gap(4.0)
                .child(
                    row()
                        .w_full()
                        .align(Align::Center)
                        .gap(8.0)
                        // Room for the button over the corner.
                        .pad_end(30.0)
                        .child(
                            ui::name(e.name.clone(), cx)
                                .grow(1.0)
                                .w(0.0)
                                .max_lines(1)
                                .tooltip_when_cut(),
                        )
                        .child(state),
                )
                .child(row().child(kind)),
        )
        .child(ui::prose(about.unwrap_or("No description"), cx).max_lines(2).grow(1.0))
        .child(
            el().w_full()
                .grid(vec![Track::Fr(1.0); 3])
                .pad_xy(PART, 8.0)
                .gap(PART)
                .radius(8.0)
                .fill(t.colors.sunken)
                .children(facts),
        )
        .child(copy);
    ui::pressable(card, &e.name, cx).pressed_scale(0.985).on_press(move |s: &mut App| s.open(id))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_of_the_api_read_as_words() {
        assert_eq!(plain("BUILDING"), "Building");
        assert_eq!(plain("LEC"), "Energy community");
        assert_eq!(day("2026-12-05T10:00:00Z"), "5 Dec 2026");
        assert_eq!(day("soon"), "soon");
    }

    #[test]
    fn environments_are_found_by_what_is_shown_of_them() {
        let of = |id: i64, kind: &str, name: &str, updated: &str| -> Environment {
            serde_json::from_value(serde_json::json!({ "id": id, "name": name, "status": "DRAFT",
                "environment_type": kind, "country": "NL", "updated_at": updated,
                "description": "A street" }))
            .unwrap()
        };
        let all = [of(1, "LEC", "North", "2026-01"), of(2, "BUILDING", "Office", "2026-02")];
        let ids = |kinds, query| found(&all, kinds, query).iter().map(|e| e.id).collect::<Vec<_>>();
        assert_eq!(ids(Kinds::All, ""), [2, 1], "the last changed first");
        assert_eq!(ids(Kinds::All, " COMMUNITY "), [1]);
        assert_eq!(ids(Kinds::Buildings, "street"), [2]);
        assert!(ids(Kinds::Communities, "office").is_empty());
    }
}
