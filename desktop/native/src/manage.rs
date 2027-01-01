//! Making, copying, naming, publishing and deleting. The person is asked in a dialog, which stays until the
//! backend has answered.

use serde_json::json;
use weft::prelude::*;
use weft_kit::{Toast, Tone};

use crate::api::ApiError;
use crate::app::{App, Editor, Leave, Listing, Loaded, Save};

/// The backend lists no more experiments than this, so that many is not a count.
const MOST_LISTED: usize = 1000;
const LONGEST_NAME: usize = 200;
const LONGEST_ABOUT: usize = 2000;

/// What is to be deleted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Target {
    /// The one that is open.
    Environment,
    Building(i64),
}

pub enum Task {
    New {
        name: String,
        about: String,
    },
    Copy {
        source: i64,
        name: String,
    },
    Rename {
        name: String,
    },
    Delete {
        target: Target,
        name: String,
        /// The experiments that go with it. `Failed` when they can not be counted.
        runs: Loaded<usize>,
    },
}

/// What the person is asked, and what came of their answer.
pub struct Question {
    pub task: Task,
    pub sending: bool,
    pub error: Option<String>,
    /// Where the person goes once it is done.
    pub leaving: Option<Leave>,
}

fn cut(words: &str, most: usize) -> String {
    words.chars().take(most).collect()
}

impl Editor {
    pub fn published(&self) -> bool {
        self.status == "PUBLISHED"
    }

    /// Takes a building that the backend has no more off the site. The diagram has to be saved.
    fn forget(&mut self, building: i64) {
        self.site.buildings.retain(|b| b.id != building);
        // What it had stays with the environment.
        for asset in self.assets.iter_mut().filter(|a| a.building_id == Some(building)) {
            asset.building_id = None;
        }
        self.panel.addresses.remove(&building);
        self.find.found = None;
        self.diagram.board.selection.clear();
        self.show_buildings();
        self.outdated = true;
        self.admit();
    }
}

impl App {
    fn ask_person(&mut self, task: Task) {
        self.question = Some(Question { task, sending: false, error: None, leaving: None });
    }

    pub fn new_environment(&mut self) {
        self.ask_person(Task::New { name: String::new(), about: String::new() });
    }

    /// Asks for the name of a copy, of one in the list or of the one that is open.
    pub fn copy_environment(&mut self, source: i64, name: &str) {
        self.keep_draft();
        let name = cut(&format!("Copy of {name}"), LONGEST_NAME);
        self.ask_person(Task::Copy { source, name });
    }

    pub fn rename_environment(&mut self) {
        if let Some(e) = &self.editor {
            self.ask_person(Task::Rename { name: e.name.clone() });
        }
    }

    /// Asks before something is deleted, and counts the experiments that go with it.
    pub fn ask_to_delete(&mut self, target: Target) {
        if let Target::Building(id) = target {
            self.choose(Some(id));
        }
        self.keep_draft();
        let Some(e) = &self.editor else { return };
        let (environment, name) = match target {
            Target::Environment => (e.id, e.name.clone()),
            Target::Building(id) => match e.building(id) {
                Some(b) => (e.id, b.name.clone()),
                None => return,
            },
        };
        self.ask_person(Task::Delete { target, name, runs: Loaded::Loading });
        self.work(
            move |api| api.experiments(environment),
            move |s, a, answer| {
                let count = match answer {
                    Ok(all) if all.len() >= MOST_LISTED => Loaded::Failed("Too many.".into()),
                    Ok(all) => Loaded::Ready(match target {
                        Target::Environment => all.len(),
                        Target::Building(id) => {
                            all.iter().filter(|x| x.building_id == Some(id)).count()
                        }
                    }),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => Loaded::Failed(why.to_string()),
                };
                // The person may have gone on to something else.
                if let Some(Question { task: Task::Delete { target: of, runs, .. }, .. }) =
                    &mut s.question
                    && *of == target
                {
                    *runs = count;
                }
            },
        );
    }

    /// The person types a name: of a new environment, of a copy, or of the one that is open.
    pub fn type_name(&mut self, words: &str) {
        let task = self.question.as_mut().map(|q| &mut q.task);
        if let Some(Task::New { name, .. } | Task::Copy { name, .. } | Task::Rename { name }) = task
        {
            *name = cut(words, LONGEST_NAME);
        }
    }

    pub fn type_about(&mut self, words: &str) {
        if let Some(Question { task: Task::New { about, .. }, .. }) = &mut self.question {
            *about = cut(words, LONGEST_ABOUT);
        }
    }

    /// One that is being answered by the backend stays.
    pub fn close_question(&mut self) {
        self.question.take_if(|q| !q.sending);
    }

    /// Whether what is asked can be done as it is filled in now.
    pub fn can_do(&self) -> bool {
        let Some(q) = &self.question else { return false };
        let open = self.editor.as_ref();
        let saved = |e: &Editor| e.save == Save::Saved && !e.busy();
        match &q.task {
            Task::New { name, .. } => !name.trim().is_empty(),
            // The backend copies what it has.
            Task::Copy { name, .. } => !name.trim().is_empty() && open.is_none_or(saved),
            Task::Rename { name } => {
                !name.trim().is_empty() && open.is_some_and(|e| e.name != name.trim())
            }
            Task::Delete { runs: Loaded::Loading, .. } => false,
            Task::Delete { target: Target::Environment, .. } => true,
            // What is changed of it is kept first: the diagram is read anew without it.
            Task::Delete { .. } => open.is_some_and(saved),
        }
    }

    /// Does what the person was asked about.
    pub fn do_it(&mut self, _: &mut Act) {
        if !self.can_do() {
            return;
        }
        let open = self.editor.as_ref().map(|e| e.id);
        let Some(q) = self.question.as_mut().filter(|q| !q.sending) else { return };
        (q.sending, q.error) = (true, None);
        match (&q.task, open) {
            (Task::New { name, about }, _) => {
                let about = Some(about.trim()).filter(|words| !words.is_empty());
                // The kind and the country are those the web app gives one.
                let body = json!({ "name": name.trim(), "description": about,
                    "environment_type": "LEC", "country": "NL" });
                self.work(
                    move |api| api.add_environment(&body),
                    |s, a, answer| {
                        s.done(a, answer, |s, _, made| {
                            let id = made.id;
                            if let Listing::Ready(list) = &mut s.list {
                                list.push(made);
                            }
                            s.open(id);
                        });
                    },
                );
            }
            (Task::Copy { source, name }, open) => {
                let (source, name) = (*source, name.trim().to_string());
                self.work(
                    move |api| api.copy_environment(source, &name),
                    move |s, a, answer| {
                        s.done(a, answer, |s, a, made| {
                            let id = made.id;
                            // The original is closed first: nothing can be changed in it while
                            // the copy is read.
                            if open.is_some() {
                                s.leave(a, Leave::Environments);
                            } else if let Listing::Ready(list) = &mut s.list {
                                list.push(made);
                            }
                            s.open(id);
                        });
                    },
                );
            }
            (Task::Rename { name }, Some(id)) => {
                let name = name.trim().to_string();
                let body = json!({ "name": name });
                self.work(
                    move |api| api.change_environment(id, &body),
                    |s, a, answer| {
                        s.done(a, answer, |s, _, ()| {
                            if let Some(e) = &mut s.editor {
                                e.name = name;
                            }
                        });
                    },
                );
            }
            (Task::Delete { target: Target::Environment, .. }, Some(id)) => self.work(
                move |api| api.remove_environment(id),
                |s, a, answer| s.done(a, answer, |s, a, ()| s.leave(a, Leave::Environments)),
            ),
            (Task::Delete { target: Target::Building(id), .. }, Some(_)) => {
                let id = *id;
                self.work(
                    move |api| api.remove_building(id),
                    move |s, a, answer| {
                        s.done(a, answer, |s, _, ()| {
                            let Some(e) = &mut s.editor else { return };
                            e.forget(id);
                            // What the diagram had of it is written out of it.
                            if e.edited() {
                                s.save(false);
                            }
                        });
                    },
                );
            }
            (_, None) => self.question = None,
        }
    }

    /// Closes the dialog when it is done, and says in it why not when it is not.
    fn done<T>(
        &mut self,
        a: &mut Act,
        answer: Result<T, ApiError>,
        then: impl FnOnce(&mut App, &mut Act, T),
    ) {
        match answer {
            Ok(what) => {
                let leaving = self.question.take().and_then(|q| q.leaving);
                then(self, a, what);
                if let Some(to) = leaving {
                    self.leave_when_saved(a, to);
                }
            }
            Err(ApiError::SignedOut) => self.session_ended(a),
            Err(why) => {
                if let Some(q) = &mut self.question {
                    (q.sending, q.leaving) = (false, None);
                    q.error = Some(why.to_string());
                }
            }
        }
    }

    /// Publishes the environment that is open, or makes it a draft again.
    pub fn publish(&mut self) {
        let Some(e) = self.editor.as_mut().filter(|e| !e.writing) else { return };
        e.writing = true;
        let id = e.id;
        let next = if e.published() { "DRAFT" } else { "PUBLISHED" };
        self.work(
            move |api| api.change_environment(id, &json!({ "status": next })),
            move |s, a, answer| {
                let Some(e) = &mut s.editor else { return };
                e.writing = false;
                match answer {
                    Ok(()) => {
                        e.status = next.into();
                        s.go_on(a);
                    }
                    Err(ApiError::SignedOut) => s.session_ended(a),
                    Err(why) => {
                        e.stay();
                        let said = Toast::new(Tone::Danger, why.to_string());
                        s.toasts.push(said.title("The status isn't saved"));
                    }
                }
            },
        );
    }
}
