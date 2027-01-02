//! The hourly profiles of a building: what it needs and what its panels give, for a year.

use std::path::PathBuf;

use serde::Deserialize;
use weft::OpenOptions;
use weft::prelude::*;
use weft_kit::{Toast, Tone};

use crate::api::{ApiError, Dataset};
use crate::app::{App, Editor, Loaded};
use crate::datasets::{Takes, weigh};

/// The backend's `MAX_PROFILE_UPLOAD_BYTES`, in MB.
const TAKES: Takes = Takes { words: "a CSV file", kinds: &["csv"], most: 20 };
/// What the panel to choose a file answers to.
pub const PANEL: &str = "profile";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ProfileKind {
    Demand,
    Pv,
}

impl ProfileKind {
    pub fn name(self) -> &'static str {
        match self {
            ProfileKind::Demand => "Demand",
            ProfileKind::Pv => "PV generation",
        }
    }

    /// The word of the API for it.
    pub fn word(self) -> &'static str {
        match self {
            ProfileKind::Demand => "demand",
            ProfileKind::Pv => "pv",
        }
    }
}

/// A profile that a building has.
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Profile {
    pub kind: ProfileKind,
    pub year: i32,
}

/// Where a profile is taken from.
pub enum Source {
    File(PathBuf),
    Dataset(i64),
}

impl Editor {
    /// The years that a building has such a profile for, the newest first. `None` when that is not
    /// known.
    pub fn years(&self, building: i64, kind: ProfileKind) -> Option<Vec<i32>> {
        let Some(Loaded::Ready(all)) = self.panel.profiles.get(&building) else { return None };
        let mut years: Vec<i32> = all.iter().filter(|p| p.kind == kind).map(|p| p.year).collect();
        years.sort_unstable_by(|a, b| b.cmp(a));
        Some(years)
    }

    /// The datasets that such a profile can be taken from.
    pub fn profile_datasets(&self, kind: ProfileKind) -> impl Iterator<Item = &Dataset> {
        let all = match &self.panel.datasets {
            Some(Loaded::Ready(all)) => all.as_slice(),
            _ => &[],
        };
        let of_kind = move |d: &&Dataset| {
            d.file_type == "CSV" && d.category.eq_ignore_ascii_case(kind.word())
        };
        all.iter().filter(of_kind)
    }
}

impl App {
    pub fn ask_profiles(&mut self, building: i64) {
        let Some(e) = &mut self.editor else { return };
        e.panel.profiles.insert(building, Loaded::Loading);
        self.work(
            move |api| api.profiles(building),
            move |s, a, answer| {
                let Some(e) = &mut s.editor else { return };
                let known = match answer {
                    Ok(all) => Loaded::Ready(all),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => Loaded::Failed(why.to_string()),
                };
                e.panel.profiles.insert(building, known);
            },
        );
    }

    /// Opens or closes the list of what a profile can be taken from.
    pub fn pick_profile(&mut self, kind: Option<ProfileKind>) {
        let Some(e) = &mut self.editor else { return };
        e.panel.picking = kind;
        // One that could not be read is asked for again.
        if kind.is_none() || matches!(e.panel.datasets, Some(Loaded::Loading | Loaded::Ready(_))) {
            return;
        }
        e.panel.datasets = Some(Loaded::Loading);
        self.work(
            |api| api.datasets(),
            |s, a, answer| {
                let Some(e) = &mut s.editor else { return };
                e.panel.datasets = Some(match answer {
                    Ok(all) => Loaded::Ready(all),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => Loaded::Failed(why.to_string()),
                });
            },
        );
    }

    /// Lets the person choose the file of a profile.
    pub fn browse_profile(&mut self, a: &mut Act, building: i64, kind: ProfileKind) {
        let Some(e) = &mut self.editor else { return };
        e.panel.wanted = Some((building, kind));
        a.open_panel(
            PANEL,
            OpenOptions::new().title("Choose a file").extensions(TAKES.kinds.iter().copied()),
        );
    }

    /// Takes the file that the person chose for a profile.
    pub fn take_profile(&mut self, file: PathBuf) {
        let wanted = self.editor.as_mut().and_then(|e| e.panel.wanted.take());
        let Some((building, kind)) = wanted else { return };
        match weigh(&file, &TAKES) {
            Ok(_) => self.set_profile(building, kind, Source::File(file)),
            Err(why) => {
                self.toasts.push(Toast::new(Tone::Danger, why).title(UNSAVED));
            }
        }
    }

    /// Gives a building a profile. It takes the place of the one of the same year.
    pub fn set_profile(&mut self, building: i64, kind: ProfileKind, from: Source) {
        let Some(e) = self.editor.as_mut().filter(|e| e.panel.filling.is_none()) else { return };
        let Some(name) = e.building(building).map(|b| b.name.clone()) else { return };
        e.panel.filling = Some((building, kind));
        self.carry(
            move |api| api.set_profile(building, kind, &from),
            move |s, a, answer| {
                // The person may have opened another environment.
                let panel = s
                    .editor
                    .as_mut()
                    .map(|e| &mut e.panel)
                    .filter(|panel| panel.filling == Some((building, kind)));
                let said = match answer {
                    Ok(made) => {
                        let year = made.year;
                        if let Some(panel) = panel {
                            panel.filling = None;
                            if let Some(Loaded::Ready(all)) = panel.profiles.get_mut(&building) {
                                all.retain(|p| *p != made);
                                all.push(made);
                            }
                        }
                        let words = format!("{} of {name}, for {year}.", kind.name());
                        Toast::new(Tone::Success, words).title("Profile saved")
                    }
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => {
                        if let Some(panel) = panel {
                            panel.filling = None;
                        }
                        let title = why.title(UNSAVED);
                        Toast::new(Tone::Danger, why.to_string()).title(title)
                    }
                };
                s.toasts.push(said);
            },
        );
    }
}

const UNSAVED: &str = "The profile isn't saved";
