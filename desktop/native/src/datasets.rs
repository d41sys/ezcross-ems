//! The files that runs are made with: demand, PV, weather and tariffs.

use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::time::Instant;

use weft::prelude::*;
use weft::{FileChoice, OpenOptions, PanelKind, SaveOptions};
use weft_kit::{Toast, Tone};

use crate::api::{ApiError, Dataset, Preview, unheard_of};
use crate::app::{App, Leave, Loaded, Screen};
use crate::export;
use crate::manage::{LONGEST_NAME, Question, Task, cut};
use crate::profiles;

/// The kinds of datasets: what the backend calls them, and their name here.
pub const KINDS: [(&str, &str); 5] = [
    ("DEMAND", "Demand"),
    ("PV", "PV generation"),
    ("WEATHER", "Weather"),
    ("TARIFF", "Tariff"),
    ("OTHER", "Other"),
];

/// The place of `OTHER` in [`KINDS`].
const OTHER: usize = KINDS.len() - 1;

/// The files that the backend takes somewhere.
pub struct Takes {
    pub words: &'static str,
    pub kinds: &'static [&'static str],
    /// The size of the largest one, in MB.
    pub most: u64,
}

/// As the backend's `MAX_FILE_SIZE` has it.
const TAKES: Takes = Takes { words: "a CSV or a JSON file", kinds: &["csv", "json"], most: 50 };

/// What the list can be put in order by.
pub const ORDERS: [&str; 5] = ["Newest", "Oldest", "Name A–Z", "Name Z–A", "Most rows"];

/// A list that the datasets are chosen with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Chooser {
    Kind,
    Order,
}

/// A file that is to be uploaded, and what is said of it.
pub struct Upload {
    /// When the person was asked for it. No two are asked for at once.
    pub asked: Instant,
    /// With its size in bytes.
    pub file: Option<(PathBuf, u64)>,
    pub name: String,
    /// The place in [`KINDS`].
    pub kind: usize,
    pub about: String,
    /// The list of kinds is open.
    pub choosing: bool,
    /// A file is held over the place to drop it.
    pub over: bool,
}

impl Upload {
    pub fn new() -> Upload {
        Upload {
            asked: Instant::now(),
            file: None,
            name: String::new(),
            kind: OTHER,
            about: String::new(),
            choosing: false,
            over: false,
        }
    }
}

/// The size of a file that can be uploaded, or why it can not be.
pub fn weigh(file: &Path, takes: &Takes) -> Result<u64, String> {
    let kind = file.extension().unwrap_or_default().to_ascii_lowercase();
    if !takes.kinds.iter().any(|read| kind == *read) {
        return Err(format!("Choose {}.", takes.words));
    }
    let known = file.metadata().map_err(|why| format!("The file can't be read: {why}."))?;
    if !known.is_file() {
        return Err("Choose a file, not a folder.".into());
    }
    if known.len() > takes.most * 1024 * 1024 {
        return Err(format!("The file is larger than {} MB.", takes.most));
    }
    Ok(known.len())
}

/// The kind of dataset that a file of this name is likely to be. It is a port of
/// `frontend/components/datasets/dataset-upload-dialog.tsx`: change both together.
fn kind_of(name: &str) -> usize {
    let name = name.to_lowercase();
    let has = |words: &[&str]| words.iter().any(|word| name.contains(word));
    let words: [&[&str]; OTHER] = [
        &["demand", "load"],
        &["pv", "solar"],
        &["weather", "meteo", "temp"],
        &["tariff", "price", "epex"],
    ];
    words.iter().position(|words| has(words)).unwrap_or(OTHER)
}

/// Writes the file `to`, which is there as a whole or stays what it was.
pub fn write_whole(to: &Path, what: &[u8]) -> io::Result<()> {
    let part = to.with_file_name(format!(".{}", unheard_of()));
    let mut file = File::create_new(&part)?;
    let written = file.write_all(what).and_then(|()| fs::rename(&part, to));
    if written.is_err() {
        // The first error is the one to tell.
        let _ = fs::remove_file(&part);
    }
    written
}

#[derive(Default)]
pub struct Datasets {
    /// The newest first.
    pub all: Loaded<Vec<Dataset>>,
    /// The list is asked for. What was known of it stays on the screen.
    pub reading: bool,
    pub words: String,
    /// The place in [`KINDS`] of the kind that is shown.
    pub kind: Option<usize>,
    /// The place in [`ORDERS`].
    pub order: usize,
    pub open: Option<Chooser>,
    /// The one that is looked at.
    pub chosen: Option<i64>,
    /// Its first rows.
    pub preview: Loaded<Preview>,
    /// The one whose file is being saved.
    pub saving: Option<i64>,
    asked: u64,
}

impl Datasets {
    /// Those that are shown, in their order.
    pub fn found(&self) -> Vec<&Dataset> {
        let Loaded::Ready(all) = &self.all else { return Vec::new() };
        let words = self.words.trim().to_lowercase();
        let has = |d: &&Dataset| {
            d.name.to_lowercase().contains(&words)
                || d.description.as_ref().is_some_and(|of| of.to_lowercase().contains(&words))
        };
        let of_kind = |d: &&Dataset| self.kind.is_none_or(|at| d.category == KINDS[at].0);
        let mut found: Vec<&Dataset> = all.iter().filter(of_kind).filter(has).collect();
        let name = |d: &&Dataset| d.name.to_lowercase();
        match self.order {
            1 => found.reverse(),
            2 => found.sort_by_key(name),
            3 => found.sort_by_key(|d| std::cmp::Reverse(name(d))),
            4 => found.sort_by_key(|d| std::cmp::Reverse(d.row_count)),
            _ => {}
        }
        found
    }

    pub fn chosen(&self) -> Option<&Dataset> {
        let Loaded::Ready(all) = &self.all else { return None };
        all.iter().find(|d| Some(d.id) == self.chosen)
    }
}

impl App {
    pub fn show_datasets(&mut self) {
        self.datasets = Datasets::default();
        self.read_datasets();
    }

    pub fn read_datasets(&mut self) {
        let x = &mut self.datasets;
        x.asked += 1;
        x.reading = true;
        let asked = x.asked;
        self.work(
            |api| api.datasets(),
            move |s, a, answer| {
                let x = &mut s.datasets;
                if x.asked != asked {
                    return;
                }
                x.reading = false;
                match answer {
                    Ok(mut all) => {
                        all.sort_by(|a, b| (&b.created_at, b.id).cmp(&(&a.created_at, a.id)));
                        x.all = Loaded::Ready(all);
                    }
                    Err(ApiError::SignedOut) => s.session_ended(a),
                    Err(why) => x.all = Loaded::Failed(why.to_string()),
                }
            },
        );
    }

    /// Shows one dataset and reads its first rows.
    pub fn look_at_dataset(&mut self, id: i64) {
        self.datasets.chosen = Some(id);
        self.datasets.preview = Loaded::Loading;
        self.work(
            move |api| api.preview(id),
            move |s, a, answer| {
                let x = &mut s.datasets;
                match answer {
                    Err(ApiError::SignedOut) => s.session_ended(a),
                    _ if x.chosen != Some(id) => {}
                    Ok(rows) => x.preview = Loaded::Ready(rows),
                    Err(why) => x.preview = Loaded::Failed(why.to_string()),
                }
            },
        );
    }

    /// The file that is to be uploaded, while the person can change what is said of it.
    pub fn upload(&mut self) -> Option<&mut Upload> {
        match &mut self.question {
            Some(Question { task: Task::Upload(upload), sending: false, .. }) => Some(upload),
            _ => None,
        }
    }

    /// Lets the person choose the file to upload.
    pub fn browse(&mut self, a: &mut Act) {
        a.open_panel(
            "dataset",
            OpenOptions::new().title("Choose a file").extensions(TAKES.kinds.iter().copied()),
        );
    }

    /// Takes the file that the person chose or dropped, and names the dataset after it.
    pub fn take_files(&mut self, a: &mut Act, files: &[PathBuf]) {
        let Some(upload) = self.upload() else { return };
        let one = match files {
            [file] => weigh(file, &TAKES).map(|size| (file, size)),
            _ => Err("Choose one file at a time.".into()),
        };
        let error = match one {
            Ok((file, size)) => {
                let name = file.file_stem().unwrap_or_default().to_string_lossy();
                upload.name = cut(&name, LONGEST_NAME);
                upload.kind = kind_of(&name);
                upload.file = Some((file.clone(), size));
                a.focus("environment-name:input");
                None
            }
            Err(why) => Some(why),
        };
        if let Some(q) = &mut self.question {
            q.error = error;
        }
    }

    /// Takes the file out of the form, so that another can be chosen.
    pub fn drop_file(&mut self, a: &mut Act) {
        if let Some(upload) = self.upload() {
            upload.file = None;
            a.focus("dataset-file");
        }
        if let Some(q) = &mut self.question {
            q.error = None;
        }
    }

    /// The person chose a file, or where to save one.
    pub fn file_chosen(&mut self, a: &mut Act, choice: &FileChoice) {
        match (choice.kind, choice.paths.as_slice()) {
            // The panel was closed.
            (_, []) => {}
            (PanelKind::Open, [file, ..]) if choice.tag == profiles::PANEL => {
                self.take_profile(file.clone());
            }
            (PanelKind::Open, files) => self.take_files(a, files),
            (PanelKind::Save, [to, ..]) if choice.tag == export::PANEL => self.export(to.clone()),
            (PanelKind::Save, [to, ..]) => {
                let id = choice.tag.parse().expect("a save panel is tagged with a dataset");
                self.save_dataset(id, to.clone());
            }
        }
    }

    /// Asks where the file of the dataset that is looked at is to be saved.
    pub fn ask_where_to_save(&mut self, a: &mut Act) {
        if let Some(d) = self.datasets.chosen() {
            a.save_panel(d.id.to_string(), SaveOptions::new().name(d.file_name()));
        }
    }

    fn save_dataset(&mut self, id: i64, to: PathBuf) {
        self.datasets.saving = Some(id);
        let name = to.file_name().unwrap_or_default().to_string_lossy().into_owned();
        self.carry(
            move |api| {
                let file = api.download(id)?;
                write_whole(&to, &file)
                    .map_err(|why| ApiError::Refused(format!("The file can't be written: {why}.")))
            },
            move |s, a, answer| {
                s.datasets.saving.take_if(|saving| *saving == id);
                s.toasts.push(match answer {
                    Ok(()) => Toast::new(Tone::Success, name).title("File saved"),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => {
                        Toast::new(Tone::Danger, why.to_string()).title("The file isn't saved")
                    }
                });
            },
        );
    }

    /// Puts a dataset that was just made in the list, when that is shown.
    pub fn list_dataset(&mut self, made: Dataset) {
        if self.screen != Screen::Datasets {
            return;
        }
        let x = &mut self.datasets;
        if let Loaded::Ready(all) = &mut x.all
            && all.iter().all(|d| d.id != made.id)
        {
            all.insert(0, made);
        }
        // The list that is on its way can be without it.
        if x.reading || !matches!(x.all, Loaded::Ready(_)) {
            self.read_datasets();
        }
    }

    /// Says what came of an upload that the person did not wait for.
    pub fn uploaded(&mut self, a: &mut Act, name: &str, answer: Result<Dataset, ApiError>) {
        let said = match answer {
            Ok(made) => {
                self.list_dataset(made);
                Toast::new(Tone::Success, format!("{name} is in the list.")).title("File uploaded")
            }
            Err(ApiError::SignedOut) => return self.session_ended(a),
            Err(why) => Toast::new(Tone::Danger, why.to_string()).title(name),
        };
        self.toasts.push(said);
    }

    /// Takes one that the backend has no more out of the list.
    pub fn forget_dataset(&mut self, id: i64) {
        let x = &mut self.datasets;
        if let Loaded::Ready(all) = &mut x.all {
            all.retain(|d| d.id != id);
        }
        x.chosen.take_if(|chosen| *chosen == id);
        // The list that is on its way can still have it.
        if x.reading {
            self.read_datasets();
        }
    }

    /// Goes to a dataset from elsewhere.
    pub fn open_dataset(&mut self, a: &mut Act, id: i64) {
        self.leave(a, Leave::Datasets);
        self.look_at_dataset(id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dataset(id: i64, name: &str, kind: &str, rows: Option<u64>) -> Dataset {
        serde_json::from_value(serde_json::json!({ "id": id, "name": name, "description": null,
            "category": kind, "file_type": "CSV", "file_size_bytes": 10, "row_count": rows, "metadata_": null,
            "created_at": "2026-12-05T10:00:00" }))
        .unwrap()
    }

    #[test]
    fn two_files_that_are_saved_in_one_place_at_once_do_not_mix() {
        let folder = std::env::temp_dir().join(unheard_of());
        fs::create_dir(&folder).unwrap();
        let to = folder.join("mine.csv");
        let files = [vec![b'a'; 1 << 20], vec![b'b'; 1 << 20]];
        for _ in 0..20 {
            std::thread::scope(|scope| {
                for file in &files {
                    scope.spawn(|| write_whole(&to, file).unwrap());
                }
            });
            assert!(files.contains(&fs::read(&to).unwrap()));
        }
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 1);
        fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn datasets_are_found_by_kind_and_words_in_the_order_that_is_chosen() {
        let all = vec![
            dataset(3, "street.csv", "DEMAND", None),
            dataset(2, "Roof.csv", "PV", Some(24)),
            dataset(1, "avenue.csv", "DEMAND", Some(8760)),
        ];
        let mut x = Datasets { all: Loaded::Ready(all), ..Datasets::default() };
        let ids = |x: &Datasets| x.found().iter().map(|d| d.id).collect::<Vec<_>>();
        let orders: Vec<_> = (0..ORDERS.len())
            .map(|order| {
                x.order = order;
                ids(&x)
            })
            .collect();
        assert_eq!(orders, [[3, 2, 1], [1, 2, 3], [1, 2, 3], [3, 2, 1], [1, 2, 3]]);
        (x.order, x.kind) = (0, Some(0));
        assert_eq!(ids(&x), [3, 1]);
        x.words = " AVE ".into();
        assert_eq!(ids(&x), [1]);
    }
}
