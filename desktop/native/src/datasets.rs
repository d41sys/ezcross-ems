//! The files that runs are made with: demand, PV, weather and tariffs.

use weft::prelude::*;

use crate::api::{ApiError, Dataset, Preview};
use crate::app::{App, Leave, Loaded};

/// The kinds of datasets: what the backend calls them, and their name here.
pub const KINDS: [(&str, &str); 5] = [
    ("DEMAND", "Demand"),
    ("PV", "PV generation"),
    ("WEATHER", "Weather"),
    ("TARIFF", "Tariff"),
    ("OTHER", "Other"),
];

/// What the list can be put in order by.
pub const ORDERS: [&str; 5] = ["Newest", "Oldest", "Name A–Z", "Name Z–A", "Most rows"];

/// A list that the datasets are chosen with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Chooser {
    Kind,
    Order,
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
            "category": kind, "file_size_bytes": 10, "row_count": rows, "metadata_": null,
            "created_at": "2026-12-05T10:00:00" }))
        .unwrap()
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
