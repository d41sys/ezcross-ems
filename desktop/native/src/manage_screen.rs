//! The dialogs of `manage`: a new environment, a copy, another name, and whether to delete something.

use weft::prelude::*;
use weft_kit::{Banner, Button, InputSize, TextInput, Textarea, Tone};

use crate::app::{App, Loaded, Save};
use crate::icons::art;
use crate::manage::{Question, Target, Task};
use crate::ui::{self, NEAR, PART};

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
            };
            let first = (lost && matches!(target, Target::Building(_)))
                .then_some("The diagram isn't saved. Save it first, then delete the building.");
            let words = first.map_or_else(|| format!("{} {rest}", experiments(runs)), String::from);
            let named = col()
                .w_full()
                .pad_xy(PART, NEAR)
                .radius(8.0)
                .fill(cx.theme().colors.sunken)
                .child(ui::note(what, cx))
                .child(ui::name(name.clone(), cx).max_lines(2).tooltip_when_cut());
            (
                ui::Dialog {
                    key: "delete-question",
                    name: title,
                    about: "It can't be brought back.",
                    glyph: "trash",
                    danger: true,
                    first: "close-question",
                },
                col().gap(PART).child(named).child(ui::prose(words, cx)),
                Button::new("do-it", title.trim_end_matches('?')).danger(true),
            )
        }
    };
    let cancel = Button::new("close-question", "Cancel")
        .disabled(q.sending)
        .on_press(|s: &mut App, _| s.close_question());
    let go = go.loading(q.sending).disabled(!s.can_do()).on_press(App::do_it);
    let body = col().gap(PART + 4.0).child(body).children(refused);
    let buttons = [ui::second_button(cancel, cx), ui::button(go, cx)];
    Some(dialog.build(body, buttons, cx, App::close_question))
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
    let input = ui::field("environment-name", cx.theme().text.xs.size, cx, |cx| {
        TextInput::new("environment-name", "Name", name)
            .size(InputSize::Small)
            .placeholder("e.g. Eindhoven North")
            .disabled(q.sending)
            .on_change(|s: &mut App, _, v| s.type_name(&v))
            .on_submit(App::do_it)
            .build(cx)
    });
    ui::labelled("Name", input, cx)
}

fn about_field(q: &Question, about: &str, cx: &Cx) -> El<App> {
    ui::area("environment-about", cx.theme().text.xs.size, cx, |cx| {
        Textarea::new("environment-about", "Description", about)
            .placeholder("Optional: the scope, the place or the goals of the study")
            .min_height(76.0)
            .disabled(q.sending)
            .on_change(|s: &mut App, _, v| s.type_about(&v))
            .build(cx)
            .key("environment-about")
            // What is typed begins where it does in the field above.
            .pad_start(6.0)
    })
}
