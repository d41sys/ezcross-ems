//! The dialogs of `manage`: a new environment, a copy, another name, a community, a dataset, and
//! whether to delete something.

use weft::prelude::*;
use weft::{DropAction, DropPayload, DropPhase, Nav};
use weft_kit::{
    Banner, Button, InputSize, NumberInput, NumberModel, OptionRow, TextInput, Textarea, Tone,
};

use crate::app::{App, Editor, Leave, Loaded, Save};
use crate::compare::listed;
use crate::datasets::{KINDS, Upload};
use crate::datasets_screen::size;
use crate::icons::art;
use crate::manage::{Question, Target, Task};
use crate::ui::{self, PART};

/// The question the person is asked, while there is one.
pub fn dialog(s: &App, cx: &Cx) -> Option<[El<App>; 2]> {
    let q = s.question.as_ref()?;
    let refused = q
        .error
        .as_ref()
        .map(|why| Banner::new("question-refused", Tone::Danger, why).build(cx).w_full());
    // What the backend has is not what is on the screen.
    let lost = matches!(s.editor.as_ref().map(|e| &e.save), Some(Save::Failed(_) | Save::Changed));
    let (dialog, body, go) = match &q.task {
        Task::New { name, about } => (
            ui::Dialog {
                key: "new-environment",
                name: "New environment",
                about: "A low-voltage grid for energy communities, buildings and assets.",
                glyph: "cube",
                danger: false,
                first: "environment-name:input",
            },
            col().gap(PART + 4.0).child(name_field(q, name, cx)).child(ui::labelled(
                "Description",
                about_field(q, about, cx),
                cx,
            )),
            Button::new("do-it", "Create environment").icon(Builtin::Plus),
        ),
        Task::Copy { name, .. } => (
            ui::Dialog {
                key: "copy-environment",
                name: "Make a copy",
                about: "Change the copy as you like. The original stays as it is.",
                glyph: "copy",
                danger: false,
                first: "environment-name:input",
            },
            col().gap(6.0).child(name_field(q, name, cx)).child(if lost {
                ui::prose("The diagram isn't saved. Save it first, then make the copy.", cx)
            } else {
                ui::note(
                    "Copies the site, its parameters, files and run settings. Experiments, scenarios, \
                     results, alerts and schedules stay with the original.",
                    cx,
                )
            }),
            Button::new("do-it", "Make a copy").icon(art("copy")),
        ),
        Task::Rename { name } => (
            ui::Dialog {
                key: "rename-environment",
                name: "Rename environment",
                about: "Its name in the list and on its tab.",
                glyph: "pencil",
                danger: false,
                first: "environment-name:input",
            },
            col().child(name_field(q, name, cx)),
            Button::new("do-it", "Save"),
        ),
        Task::Community { id, name, capacity, members, .. } => (
            ui::Dialog {
                key: "community",
                name: if id.is_some() { "Energy community" } else { "New energy community" },
                about: "Buildings that share one transformer and one local tariff.",
                glyph: "users",
                danger: false,
                first: "environment-name:input",
            },
            col()
                .gap(PART + 4.0)
                .child(name_field(q, name, cx))
                .child(capacity_field(q, capacity, cx))
                .children(
                    s.editor
                        .as_ref()
                        .filter(|e| !e.site.buildings.is_empty())
                        .map(|e| members_list(q, e, *id, members, cx)),
                ),
            match id {
                Some(_) => Button::new("do-it", "Save"),
                None => Button::new("do-it", "Create community").icon(Builtin::Plus),
            },
        ),
        Task::Upload(upload) => (
            ui::Dialog {
                key: "upload-dataset",
                name: "Upload dataset",
                about: "A file of demand, PV, weather or prices that runs are made with.",
                glyph: "upload",
                danger: false,
                first: "dataset-file",
            },
            upload_form(q, upload, cx),
            Button::new("do-it", "Upload").icon(art("upload")),
        ),
        Task::Discard { .. } => {
            let of = s.editor.as_ref().map_or("the diagram", |e| e.name.as_str());
            let words = format!(
                "Your last changes to {of} are not saved yet. Sign in as {} to save them.",
                s.owner
            );
            (
                ui::Dialog {
                    key: "discard-question",
                    name: "Discard your changes?",
                    about: "They can't be brought back.",
                    glyph: "trash",
                    danger: true,
                    first: "close-question",
                },
                col().child(ui::prose(words, cx)),
                Button::new("do-it", "Discard changes").danger(true),
            )
        }
        Task::Stop { to } => {
            let (name, go, words) = match to {
                Leave::SignIn => (
                    "Sign out now?",
                    "Sign out",
                    "It is still being sent or saved. If you sign out now, you won't be told whether \
                     it arrived.",
                ),
                _ => (
                    "Quit now?",
                    "Quit",
                    "It is still being sent or saved. If you quit now, it may not arrive.",
                ),
            };
            (
                ui::Dialog {
                    key: "stop-question",
                    name,
                    about: "A file is on its way.",
                    glyph: "database",
                    danger: true,
                    first: "close-question",
                },
                col().child(ui::prose(words, cx)),
                Button::new("do-it", go).danger(true),
            )
        }
        Task::Delete { target, name, runs } => {
            let (title, what, rest) = match target {
                Target::Environment => (
                    "Delete environment?",
                    "Environment",
                    "Its buildings, assets and monitoring runs are deleted too.",
                ),
                Target::Building(_) => {
                    ("Delete building?", "Building", "Its uploaded profiles are deleted too.")
                }
                Target::Community(_) => (
                    "Delete community?",
                    "Energy community",
                    "Its buildings stay in the environment.",
                ),
            };
            let first = (lost && matches!(target, Target::Building(_)))
                .then_some("The diagram isn't saved. Save it first, then delete the building.");
            let words = match first {
                Some(first) => first.into(),
                None => format!("{} {rest}", experiments(runs)),
            };
            deleting(title, what, name, words, cx)
        }
        Task::DeleteDataset { name, .. } => {
            let words = "It is only deleted when no forecast, experiment or schedule uses it.";
            deleting("Delete dataset?", "Dataset", name, words.into(), cx)
        }
        Task::DeleteSchedule { name, .. } => {
            let words = "It makes no more runs. The runs it made are kept.";
            deleting("Delete schedule?", "Schedule", name, words.into(), cx)
        }
        Task::DeleteExperiments { of, left } => {
            let names = |all: &[String]| {
                let all: Vec<String> = all.iter().map(|name| format!("“{name}”")).collect();
                listed(&all.iter().map(String::as_str).collect::<Vec<_>>())
            };
            let gone: Vec<String> = of.iter().map(|(_, name)| name.clone()).collect();
            let many = |n: usize| if n == 1 { "Experiment".into() } else { format!("{n} experiments") };
            let (what, named, words) = match (gone.len(), left.len()) {
                (0, n) => (
                    many(n),
                    names(left),
                    "Still waiting or running. Only what is done can be deleted.".into(),
                ),
                (n, 0) => (many(n), names(&gone), "The results are deleted too.".into()),
                (n, m) => {
                    let verb = if m == 1 { "is" } else { "are" };
                    let words = format!(
                        "The results are deleted too. {} {verb} still waiting or running and \
                         {verb} left alone.",
                        names(left)
                    );
                    (many(n), names(&gone), words)
                }
            };
            let one = of.len().max(1) == 1;
            let title = if one { "Delete experiment?" } else { "Delete experiments?" };
            deleting(title, &what, &named, words, cx)
        }
    };
    // A copy and an upload go on without the person: closing the dialog does not stop them.
    let close = if q.sending && !q.holds() { "Close" } else { "Cancel" };
    let cancel = Button::new("close-question", close)
        .disabled(q.holds())
        .on_press(|s: &mut App, _| s.close_question());
    let go = go.loading(q.sending).disabled(!s.can_do()).on_press(App::do_it);
    let body = col().gap(PART + 4.0).child(body).children(refused);
    let buttons = [ui::second_button(cancel, cx), ui::button(go, cx)];
    Some(dialog.build(body, buttons, cx, App::close_question))
}

/// The question whether to delete `what` of this name, and the button that does.
fn deleting(
    title: &'static str,
    what: &str,
    name: &str,
    words: String,
    cx: &Cx,
) -> (ui::Dialog<'static>, El<App>, Button<App>) {
    let named = ui::told(what, name, cx);
    let dialog = ui::Dialog {
        key: "delete-question",
        name: title,
        about: "It can't be brought back.",
        glyph: "trash",
        danger: true,
        first: "close-question",
    };
    let button = Button::new("do-it", title.trim_end_matches('?')).danger(true);
    (dialog, col().gap(PART).child(named).child(ui::prose(words, cx)), button)
}

fn experiments(runs: &Loaded<usize>) -> String {
    match runs {
        Loaded::Loading => "Counting its experiments…".into(),
        Loaded::Failed(_) => {
            "Its experiments could not be counted; all of them are deleted with their results."
                .into()
        }
        Loaded::Ready(0) => "It has no experiments.".into(),
        Loaded::Ready(1) => "1 experiment is deleted with its results.".into(),
        Loaded::Ready(n) => format!("{n} experiments are deleted with their results."),
    }
}

fn name_field(q: &Question, name: &str, cx: &Cx) -> El<App> {
    let label = match q.task {
        Task::Copy { .. } => "Name of the copy",
        _ => "Name",
    };
    let input = ui::field("environment-name", cx.theme().text.xs.size, cx, |cx| {
        TextInput::new("environment-name", label, name)
            .size(InputSize::Small)
            .placeholder(match q.task {
                Task::Community { .. } => "e.g. Dommelstraat",
                Task::Upload(_) => "e.g. Street demand 2025",
                _ => "e.g. Eindhoven North",
            })
            .disabled(q.sending)
            .on_change(|s: &mut App, _, v| s.type_name(&v))
            .on_submit(App::do_it)
            .build(cx)
    });
    ui::labelled(label, input, cx)
}

fn capacity_field(q: &Question, capacity: &NumberModel, cx: &Cx) -> El<App> {
    let input = ui::field("community-capacity", cx.theme().text.xs.size, cx, |cx| {
        NumberInput::new("community-capacity", "Transformer capacity")
            .size(InputSize::Small)
            .range(1.0, 1_000_000.0)
            .step(50.0)
            .decimals(0)
            .unit("kW")
            .disabled(q.sending)
            .bind(capacity, |s: &mut App| match &mut s.question {
                Some(Question { task: Task::Community { capacity, .. }, .. }) => capacity,
                _ => unreachable!("the field is of a question about a community"),
            })
            .build(cx)
    });
    ui::labelled("Transformer capacity", input, cx)
}

/// The box of a line that is pressed as a whole: weft's checkbox takes no line round it.
fn tick(on: bool, cx: &Cx) -> El<App> {
    let c = &cx.theme().colors;
    let (fill, line) = if on { (c.accent, c.accent) } else { (c.raised, c.line_strong) };
    let mark = on.then(|| icon(art("check")).size(10.0).color(c.on_accent).el());
    el().size(14.0, 14.0).radius(4.0).fill(fill).border(1.0, line).center().children(mark)
}

/// The buildings of the site, to put in community `id` or take out. One that is in another
/// community says so: it moves.
fn members_list(q: &Question, e: &Editor, id: Option<i64>, members: &[i64], cx: &Cx) -> El<App> {
    let t = cx.theme();
    let all = &e.site.buildings;
    let rows = all.iter().map(|b| {
        let building = b.id;
        let within = members.contains(&building);
        let mut line = OptionRow::new(format!("member-{building}"), b.name.clone())
            .role(Role::Checkbox)
            .lead(tick(within, cx))
            .disabled(q.sending)
            .focusable(true)
            .on_press(move |s: &mut App, _| s.pick_member(building));
        if let Some(other) = e.community_of(building).filter(|c| Some(c.id) != id) {
            line = line.hint(format!("In {}", other.name));
        }
        line.build(cx).checked(within)
    });
    let head = row()
        .w_full()
        .child(ui::label("Buildings", cx).grow(1.0))
        .child(ui::note(format!("{} of {}", members.len(), all.len()), cx));
    let list = col()
        .key("members")
        .role(Role::Group)
        .label("Buildings")
        .w_full()
        .max_h(188.0)
        .scroll_y()
        .pad(4.0)
        .gap(2.0)
        .radius(t.radii.small + 4.0)
        .fill(t.colors.sunken)
        .hover_group()
        .arrow_nav(Nav::Vertical)
        .children(rows);
    col().w_full().gap(6.0).child(head).child(list)
}

fn about_field(q: &Question, about: &str, cx: &Cx) -> El<App> {
    ui::area("environment-about", cx.theme().text.xs.size, cx, |cx| {
        Textarea::new("environment-about", "Description", about)
            .placeholder(match q.task {
                Task::Upload(_) => "Optional: where it is from, or what is in it",
                _ => "Optional: the scope, the place or the goals of the study",
            })
            .min_height(76.0)
            .disabled(q.sending)
            .on_change(|s: &mut App, _, v| s.type_about(&v))
            .build(cx)
            .key("environment-about")
            // What is typed begins where it does in the field above.
            .pad_start(6.0)
    })
}

/// The place to drop a file, and once there is one, that file and what is said of it. A file that
/// is dropped on that takes its place.
fn upload_form(q: &Question, upload: &Upload, cx: &Cx) -> El<App> {
    let place = upload.file.is_none().then(|| {
        ui::drop_place(
            "dataset-file",
            "Drop a file here, or click to choose one",
            "CSV or JSON, up to 50 MB",
            upload.over,
            cx,
        )
        .on_press_with(|s: &mut App, a| s.browse(a))
    });
    let form = upload.file.as_ref().map(|(file, bytes)| {
        let name = file.file_name().unwrap_or_default().to_string_lossy();
        let other = ui::tool("other-file", "Remove the file", Builtin::Close, cx, |b| {
            b.disabled(q.sending).on_press(App::drop_file)
        });
        let kinds = ui::Picker {
            key: "upload-kind",
            name: "Type",
            names: KINDS.iter().map(|(_, name)| *name).collect(),
            at: upload.kind,
            open: upload.choosing && !q.sending,
        };
        let kinds = kinds.build(
            cx,
            |s, open| s.upload().into_iter().for_each(|upload| upload.choosing = open),
            |s, at| s.upload().into_iter().for_each(|upload| upload.kind = at),
        );
        // As pale as weft draws a field that is off.
        let shade = if q.sending { 0.55 } else { 1.0 };
        col()
            .w_full()
            .gap(PART + 4.0)
            .child(ui::file(&name, size(*bytes, cx), upload.over, other, cx))
            .child(name_field(q, &upload.name, cx))
            .child(ui::labelled("Type", kinds.w_full().disabled(q.sending).opacity(shade), cx))
            .child(ui::labelled("Description", about_field(q, &upload.about, cx), cx))
    });
    col()
        .w_full()
        .child(ui::fold("file-place".into(), place))
        .child(ui::fold("file-form".into(), form))
        .accepts_drop(|what| matches!(what, DropPayload::Files(_)).then_some(DropAction::Copy))
        .on_drop_with(|s: &mut App, a, drop| {
            if drop.phase == DropPhase::Drop {
                s.take_files(a, &drop.paths);
            } else if let Some(upload) = s.upload() {
                upload.over = drop.phase == DropPhase::Enter;
            }
        })
}
