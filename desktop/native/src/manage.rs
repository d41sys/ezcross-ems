//! Making, copying, naming, publishing and deleting, of environments and of the communities in one.
//! The person is asked in a dialog, which stays until the backend has answered.

use serde_json::json;
use weft::prelude::*;
use weft_kit::{NumberModel, Toast, Tone};

use crate::api::{ApiError, Community, Environment, NewDataset};
use crate::app::{App, Editor, Leave, Listing, Loaded, Save, Screen};
use crate::compare::listed;
use crate::datasets::{KINDS, Upload};

/// The backend lists no more experiments than this, so that many is not a count.
const MOST_LISTED: usize = 1000;
pub const LONGEST_NAME: usize = 200;
const LONGEST_ABOUT: usize = 2000;
/// What the web app gives the transformer of a new community, in kW.
const NEW_CAPACITY: f64 = 500.0;

/// What is to be deleted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Target {
    /// The one that is open.
    Environment,
    Building(i64),
    Community(i64),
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
    Community {
        /// The one that is changed, or the new one once the backend has made it.
        id: Option<i64>,
        name: String,
        /// What its transformer can carry, in kW.
        capacity: NumberModel,
        members: Vec<i64>,
        /// The members when it was asked: only what the person changed of them is sent.
        before: Vec<i64>,
    },
    Delete {
        target: Target,
        name: String,
        /// The experiments that go with it. `Failed` when they can not be counted.
        runs: Loaded<usize>,
    },
    Upload(Upload),
    DeleteDataset {
        id: i64,
        name: String,
    },
    DeleteSchedule {
        id: i64,
        name: String,
    },
    DeleteExperiments {
        of: Vec<(i64, String)>,
        /// Those that are under way, by name. They stay.
        left: Vec<String>,
    },
    /// Whether to drop what the session that ended did not save.
    Discard {
        /// Where the person goes then. `None` signs in as somebody else.
        to: Option<Leave>,
    },
    /// Whether to end the app, or to sign out, while a file is sent or saved.
    Stop {
        to: Leave,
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

impl Question {
    /// It is being answered, and the person waits for that. A copy and an upload can take minutes
    /// and go on without them.
    pub fn holds(&self) -> bool {
        self.sending && !matches!(self.task, Task::Copy { .. } | Task::Upload(_))
    }
}

/// The experiments that are gone, those that are not with the reason, and those not tried.
type Deleted = (Vec<i64>, Vec<(String, ApiError)>, Vec<String>);

pub fn cut(words: &str, most: usize) -> String {
    words.chars().take(most).collect()
}

impl Editor {
    pub fn published(&self) -> bool {
        self.status == "PUBLISHED"
    }

    pub fn community_of(&self, building: i64) -> Option<&Community> {
        self.site.communities.iter().find(|c| c.building_ids.contains(&building))
    }

    /// Shows a community as the backend has it now. Its buildings are in no other one.
    fn take_community(&mut self, now: Community) {
        let all = &mut self.site.communities;
        for other in all.iter_mut() {
            other.building_ids.retain(|id| !now.building_ids.contains(id));
        }
        match all.iter_mut().find(|c| c.id == now.id) {
            Some(known) => *known = now,
            None => all.push(now),
        }
        self.show_site();
    }

    /// Takes a building that the backend has no more off the site. The diagram has to be saved.
    fn forget(&mut self, building: i64) {
        self.site.buildings.retain(|b| b.id != building);
        for community in &mut self.site.communities {
            community.building_ids.retain(|id| *id != building);
        }
        // What it had stays with the environment.
        for asset in self.assets.iter_mut().filter(|a| a.building_id == Some(building)) {
            asset.building_id = None;
        }
        self.panel.addresses.remove(&building);
        self.find.found = None;
        self.diagram.board.selection.clear();
        self.show_site();
        self.outdated = true;
        self.admit();
    }
}

impl App {
    pub fn ask_person(&mut self, task: Task) {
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

    /// Asks what a community is: a new one, or the one that is changed.
    pub fn ask_about_community(&mut self, id: Option<i64>) {
        self.keep_draft();
        let Some(e) = &self.editor else { return };
        let known = e.site.communities.iter().find(|c| Some(c.id) == id);
        let members = known.map(|c| c.building_ids.clone()).unwrap_or_default();
        let task = Task::Community {
            id: known.map(|c| c.id),
            name: known.map(|c| c.name.clone()).unwrap_or_default(),
            capacity: NumberModel::new(known.map_or(NEW_CAPACITY, |c| c.transformer_capacity_kw)),
            before: members.clone(),
            members,
        };
        self.ask_person(task);
    }

    /// Puts a building in the community that is asked about, or takes it out.
    pub fn pick_member(&mut self, building: i64) {
        if let Some(Question { task: Task::Community { members, .. }, sending: false, .. }) =
            &mut self.question
        {
            match members.iter().position(|id| *id == building) {
                Some(at) => drop(members.remove(at)),
                None => members.push(building),
            }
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
            Target::Community(id) => {
                let Some(c) = e.site.communities.iter().find(|c| c.id == id) else { return };
                (e.id, c.name.clone())
            }
        };
        self.ask_person(Task::Delete { target, name, runs: Loaded::Loading });
        self.work(
            move |api| api.experiments(environment),
            move |s, a, answer| {
                let count = match answer {
                    Ok(all) if all.len() >= MOST_LISTED => Loaded::Failed("Too many.".into()),
                    Ok(all) => Loaded::Ready(match target {
                        Target::Building(id) => {
                            all.iter().filter(|x| x.building_id == Some(id)).count()
                        }
                        Target::Community(id) => {
                            all.iter().filter(|x| x.lec_id == Some(id)).count()
                        }
                        Target::Environment => all.len(),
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

    pub fn ask_to_upload(&mut self) {
        self.ask_person(Task::Upload(Upload::new()));
    }

    /// Asks before the dataset that is looked at is deleted.
    pub fn ask_to_delete_dataset(&mut self) {
        if let Some(d) = self.datasets.chosen() {
            self.ask_person(Task::DeleteDataset { id: d.id, name: d.name.clone() });
        }
    }

    /// Asks before the schedule that is looked at is deleted.
    pub fn ask_to_delete_schedule(&mut self) {
        if let Some(d) = self.schedules.chosen() {
            self.ask_person(Task::DeleteSchedule { id: d.id, name: d.name.clone() });
        }
    }

    pub fn ask_to_discard(&mut self, to: Option<Leave>) {
        self.ask_person(Task::Discard { to });
    }

    pub fn ask_to_stop(&mut self, to: Leave) {
        self.ask_person(Task::Stop { to });
    }

    /// The person types a name: of an environment, a community or a dataset.
    pub fn type_name(&mut self, words: &str) {
        let Some(q) = &mut self.question else { return };
        match &mut q.task {
            Task::New { name, .. }
            | Task::Copy { name, .. }
            | Task::Rename { name }
            | Task::Community { name, .. }
            | Task::Upload(Upload { name, .. }) => *name = cut(words, LONGEST_NAME),
            Task::Delete { .. }
            | Task::DeleteDataset { .. }
            | Task::DeleteSchedule { .. }
            | Task::DeleteExperiments { .. }
            | Task::Discard { .. }
            | Task::Stop { .. } => {}
        }
    }

    pub fn type_about(&mut self, words: &str) {
        if let Some(Question {
            task: Task::New { about, .. } | Task::Upload(Upload { about, .. }),
            ..
        }) = &mut self.question
        {
            *about = cut(words, LONGEST_ABOUT);
        }
    }

    pub fn close_question(&mut self) {
        self.question.take_if(|q| !q.holds());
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
            // One that is there may be left without buildings.
            Task::Community { id, name, members, .. } => {
                !name.trim().is_empty() && (id.is_some() || !members.is_empty())
            }
            Task::Upload(upload) => upload.file.is_some() && !upload.name.trim().is_empty(),
            Task::DeleteDataset { .. }
            | Task::DeleteSchedule { .. }
            | Task::Discard { .. }
            | Task::Stop { .. } => true,
            Task::DeleteExperiments { of, .. } => !of.is_empty(),
            Task::Delete { runs: Loaded::Loading, .. } => false,
            Task::Delete { target: Target::Environment | Target::Community(_), .. } => true,
            // What is changed of it is kept first: the diagram is read anew without it.
            Task::Delete { .. } => open.is_some_and(saved),
        }
    }

    /// Does what the person was asked about.
    pub fn do_it(&mut self, a: &mut Act) {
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
                        s.look_again(&answer);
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
            (Task::Copy { source, name }, _) => {
                let (source, name) = (*source, name.trim().to_string());
                let copy = name.clone();
                self.work_anywhere(
                    move |api| api.copy_environment(source, &copy),
                    move |s, a, answer| {
                        s.look_again(&answer);
                        let asked = s.question.as_ref().is_some_and(|q| {
                            q.sending
                                && matches!(q.task, Task::Copy { source: of, .. } if of == source)
                        });
                        if !asked {
                            return s.copied(a, &name, answer);
                        }
                        s.done(a, answer, |s, a, made| {
                            let id = made.id;
                            // The original is closed first: nothing can be changed in it while
                            // the copy is read.
                            if s.editor.is_some() {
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
            (Task::Community { id, name, capacity, members, before }, Some(environment)) => {
                let id = *id;
                let not_in = |these: &[i64], those: &[i64]| -> Vec<i64> {
                    these.iter().filter(|id| !those.contains(id)).copied().collect()
                };
                let (joins, leaves) = (not_in(members, before), not_in(before, members));
                let body = json!({ "name": name.trim(),
                    "transformer_capacity_kw": capacity.value() });
                self.work(
                    move |api| api.set_community(environment, id, &body, &joins, &leaves),
                    move |s, a, (now, answer)| {
                        let lost = matches!(answer, Err(ApiError::NoAnswer));
                        if let (Some(now), Some(e)) = (now, &mut s.editor) {
                            // It is there even when a building is refused: it is not made twice,
                            // and what was done of it can be undone.
                            if let Some(Question {
                                task: Task::Community { id, members, before, .. },
                                ..
                            }) = &mut s.question
                            {
                                let within = |id: &i64| now.building_ids.contains(id);
                                *id = Some(now.id);
                                before.retain(|id| members.contains(id) || within(id));
                                for member in members.iter().filter(|id| within(id)) {
                                    if !before.contains(member) {
                                        before.push(*member);
                                    }
                                }
                            }
                            e.take_community(now);
                        }
                        s.done(a, answer, |_, _, ()| {});
                        if lost {
                            s.read_communities(environment);
                        }
                    },
                );
            }
            (Task::Delete { target: Target::Community(id), .. }, Some(_)) => {
                let id = *id;
                self.work(
                    move |api| api.remove_community(id),
                    move |s, a, answer| {
                        s.done(a, answer, |s, _, ()| {
                            let Some(e) = &mut s.editor else { return };
                            e.site.communities.retain(|c| c.id != id);
                            e.show_site();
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
            (Task::Upload(upload), _) => {
                let Some((file, _)) = &upload.file else { return };
                let new = NewDataset {
                    file: file.clone(),
                    name: upload.name.trim().into(),
                    category: KINDS[upload.kind].0,
                    description: upload.about.trim().into(),
                };
                let (asked, name) = (upload.asked, new.name.clone());
                self.carry(
                    move |api| api.add_dataset(&new),
                    move |s, a, answer| {
                        // It may be there all the same.
                        if s.screen == Screen::Datasets && matches!(answer, Err(ApiError::NoAnswer))
                        {
                            s.read_datasets();
                        }
                        let waits = s.question.as_ref().is_some_and(
                            |q| matches!(&q.task, Task::Upload(upload) if upload.asked == asked),
                        );
                        if !waits {
                            return s.uploaded(a, &name, answer);
                        }
                        s.done(a, answer, |s, _, made| {
                            let id = made.id;
                            s.list_dataset(made);
                            s.look_at_dataset(id);
                        });
                    },
                );
            }
            (Task::DeleteDataset { id, .. }, _) => {
                let id = *id;
                self.work(
                    move |api| api.remove_dataset(id),
                    move |s, a, answer| s.done(a, answer, |s, _, ()| s.forget_dataset(id)),
                );
            }
            (Task::DeleteSchedule { id, .. }, _) => {
                let id = *id;
                self.work(
                    move |api| api.remove_schedule(id),
                    move |s, a, answer| s.done(a, answer, |s, _, ()| s.forget_schedule(id)),
                );
            }
            (Task::DeleteExperiments { of, .. }, _) => {
                let of = of.clone();
                self.work(
                    move |api| {
                        let mut kept = Vec::new();
                        let mut gone = Vec::new();
                        let mut of = of.into_iter();
                        for (id, name) in of.by_ref() {
                            match api.remove_experiment(id) {
                                Ok(()) => gone.push(id),
                                Err(why) => {
                                    // The next one would wait as long for nothing.
                                    let ends = !matches!(why, ApiError::Refused(_));
                                    kept.push((name, why));
                                    if ends {
                                        break;
                                    }
                                }
                            }
                        }
                        Ok((gone, kept, of.map(|(_, name)| name).collect()))
                    },
                    |s, a, answer| s.deleted_experiments(a, answer),
                );
            }
            (Task::Discard { to }, _) => {
                let to = *to;
                self.question = None;
                match to {
                    Some(to) => self.leave(a, to),
                    None => self.send_sign_in(),
                }
            }
            (Task::Stop { to }, _) => {
                let to = *to;
                self.question = None;
                self.forget_files();
                self.leave_when_saved(a, to);
            }
            (_, None) => self.question = None,
        }
    }

    /// Takes the experiments that are gone off the list, and names those that are not.
    fn deleted_experiments(&mut self, a: &mut Act, answer: Result<Deleted, ApiError>) {
        let answer = answer.and_then(|(gone, kept, untried)| {
            self.forget_experiments(&gone);
            let names: Vec<&str> =
                kept.iter().map(|(name, _)| name).chain(&untried).map(String::as_str).collect();
            let words = format!("Kept: {}.", listed(&names));
            match kept.into_iter().next_back() {
                Some((_, ApiError::SignedOut)) => Err(ApiError::SignedOut),
                Some((_, why)) if gone.is_empty() => Err(why),
                why => Ok(why.map(|(_, why)| format!("{words} {why}"))),
            }
        });
        self.done(a, answer, |s, _, kept: Option<String>| {
            if let Some(words) = kept {
                s.toasts.push(Toast::new(Tone::Danger, words).title("Not all of them are deleted"));
            }
        });
    }

    /// Says what came of a copy that the person did not wait for.
    fn copied(&mut self, a: &mut Act, name: &str, answer: Result<Environment, ApiError>) {
        let said = match answer {
            Ok(made) => {
                if let Listing::Ready(list) = &mut self.list
                    && list.iter().all(|e| e.id != made.id)
                {
                    list.push(made);
                }
                // The list that is asked for may have been made before the copy was.
                if self.listing {
                    self.read_list();
                }
                Toast::new(Tone::Success, format!("{name} is in the list.")).title("Copy made")
            }
            Err(ApiError::SignedOut) => return self.session_ended(a),
            Err(why) => Toast::new(Tone::Danger, why.to_string()).title(name),
        };
        self.toasts.push(said);
    }

    /// Reads the list again when what was asked for may be in it.
    fn look_again<T>(&mut self, answer: &Result<T, ApiError>) {
        if self.editor.is_none() && matches!(answer, Err(ApiError::NoAnswer)) {
            self.load();
        }
    }

    /// Shows the communities that the backend has: one may have been made without an answer.
    fn read_communities(&mut self, environment: i64) {
        self.work(
            move |api| api.communities(environment),
            |s, a, answer| match (answer, &mut s.editor) {
                (Ok(all), Some(e)) => {
                    e.site.communities = all;
                    e.show_site();
                }
                (Err(ApiError::SignedOut), _) => s.session_ended(a),
                _ => {}
            },
        );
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
                        s.toasts.push(said.title(why.title("The status isn't saved")));
                    }
                }
            },
        );
    }
}
