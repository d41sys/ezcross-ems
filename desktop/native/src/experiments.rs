//! The experiments of an environment: what a building or a community would do with its energy, by
//! the backend's rule-based simulation. One is asked for here, followed until it is done, and read.

use std::collections::{BTreeSet, HashMap};
use std::ops::Range;

use serde_json::json;
use weft::prelude::*;
use weft_kit::NumberModel;

use crate::api::{ApiError, Experiment, Results, Status};
use crate::app::{App, Leave, Loaded, Screen, Tab};
use crate::export::Export;
use crate::map::Site;

/// How long an experiment that is under way is left alone before it is asked about again, as in
/// the web app.
const ASK_AGAIN: f32 = 2.0;
pub const DAY: usize = 24;
pub const WEEK: usize = 7 * DAY;
pub const YEAR: usize = 365 * DAY;
/// As many as are compared at once, as in the web app.
pub const MOST_COMPARED: usize = 3;
/// With more hours than this, all of them are shown day by day.
const HOURS_AT_MOST: usize = 2 * WEEK;

/// How much of an experiment is shown.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Span {
    Day,
    Week,
    #[default]
    All,
}

/// The part of an experiment that is shown.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Look {
    pub span: Span,
    /// The hour it begins with, when it is not all: that of a midnight.
    from: usize,
}

impl Look {
    fn hours(self, all: usize) -> usize {
        match self.span {
            Span::Day => DAY,
            Span::Week => WEEK,
            Span::All => all,
        }
    }

    /// Where the last one begins. The last day may have less than its hours.
    fn last(self, all: usize) -> usize {
        all.saturating_sub(self.hours(all)).div_ceil(DAY) * DAY
    }

    /// Whether days are shown in place of hours.
    pub fn by_day(self, all: usize) -> bool {
        self.span == Span::All && all > HOURS_AT_MOST
    }

    /// What is shown of `all` hours: hours, or days.
    pub fn shown(self, all: usize) -> Range<usize> {
        if self.by_day(all) {
            return 0..all.div_ceil(DAY);
        }
        self.from..(self.from + self.hours(all)).min(all)
    }

    /// As much as `span`, about the middle of what is shown now.
    pub fn of(self, span: Span, all: usize) -> Look {
        if span == Span::All {
            return Look::default();
        }
        let middle = self.from + self.hours(all) / 2;
        let next = Look { span, from: 0 };
        let from = middle.saturating_sub(next.hours(all) / 2 - DAY / 2) / DAY * DAY;
        Look { from: from.min(next.last(all)), ..next }
    }

    /// The day, or the days from there, at this place in the experiment.
    pub fn day(at: usize) -> Look {
        Look { span: Span::Day, from: at * DAY }
    }

    /// The one before.
    pub fn back(self, all: usize) -> Option<Look> {
        let from = self.from.saturating_sub(self.hours(all));
        (self.from > 0).then_some(Look { from, ..self })
    }

    /// The one after.
    pub fn on(self, all: usize) -> Option<Look> {
        let last = self.last(all);
        let from = (self.from + self.hours(all)).min(last);
        (self.from < last).then_some(Look { from, ..self })
    }
}

/// What an experiment is of.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Subject {
    Building(i64),
    Community(i64),
}

impl Subject {
    /// Those of an environment, with their names: its buildings, then its communities. One without
    /// buildings has nothing to simulate.
    pub fn all(site: &Site) -> Vec<(Subject, &str)> {
        let buildings = site.buildings.iter().map(|b| (Subject::Building(b.id), b.name.as_str()));
        let communities = site.communities.iter().filter(|c| !c.building_ids.is_empty());
        let communities = communities.map(|c| (Subject::Community(c.id), c.name.as_str()));
        buildings.chain(communities).collect()
    }

    /// What the transformer of a community carries, in kW.
    pub fn transformer(self, site: &Site) -> Option<f64> {
        let Subject::Community(id) = self else { return None };
        site.communities.iter().find(|c| c.id == id).map(|c| c.transformer_capacity_kw)
    }
}

/// kW, for a building until the person says another.
const GRID_LIMIT: f64 = 100.0;

/// A new experiment, as it is filled in.
pub struct Form {
    /// Without one it is called what it is of.
    pub name: String,
    pub of: Option<Subject>,
    /// What it can be of is being looked through.
    pub choosing: bool,
    /// How many times the solar panels, and the battery, that are there.
    pub solar: NumberModel,
    pub battery: NumberModel,
    pub days: NumberModel,
    /// kW
    pub limit: NumberModel,
    /// It is being asked for.
    pub sending: bool,
    pub error: Option<String>,
    /// Where the person goes once it runs.
    pub leaving: Option<Leave>,
}

impl Form {
    /// What an experiment of something of this name is called.
    pub fn called(&self, of: &str) -> String {
        match self.name.trim() {
            "" => format!("{of}, {}", period(self.days.value() as usize * DAY)),
            name => name.into(),
        }
    }
}

/// `1 year`, `7 days`, `30 h`.
pub fn period(hours: usize) -> String {
    match hours {
        YEAR => "1 year".into(),
        DAY => "1 day".into(),
        h if h > 0 && h % DAY == 0 => format!("{} days", h / DAY),
        h => format!("{h} h"),
    }
}

#[derive(Default)]
pub struct Experiments {
    pub list: Loaded<Vec<Experiment>>,
    /// Why the list could not be read anew, when it is an older one that is shown.
    pub lost: Option<String>,
    /// The one that is looked at, in place of the list.
    pub chosen: Option<i64>,
    /// Those to be compared, in the order in which the person chose them.
    pub picked: Vec<i64>,
    /// They are looked at side by side, in place of the list.
    pub comparing: bool,
    /// The one of them that the others are measured against, when it is not the first.
    pub base: Option<i64>,
    /// What is looked for in the list.
    pub query: String,
    /// Of each finished one that was looked at.
    pub results: HashMap<i64, Loaded<Results>>,
    pub form: Option<Form>,
    /// The file that is being asked for.
    pub export: Option<Export>,
    pub look: Look,
    /// What is under the pointer, counted from the first that is shown.
    pub hover: Option<usize>,
    /// The series that are not shown, by name.
    pub hidden: BTreeSet<&'static str>,
    /// Counts the times the list was asked for: only the last answer is taken.
    asked: u64,
}

impl Experiments {
    pub fn all(&self) -> &[Experiment] {
        match &self.list {
            Loaded::Ready(list) => list,
            _ => &[],
        }
    }

    fn with_id(&self, id: i64) -> Option<&Experiment> {
        self.all().iter().find(|x| x.id == id)
    }

    pub fn chosen(&self) -> Option<&Experiment> {
        self.with_id(self.chosen?)
    }

    pub fn compared(&self) -> Vec<&Experiment> {
        self.picked.iter().filter_map(|id| self.with_id(*id)).collect()
    }

    /// The place of the baseline among those that are compared.
    pub fn base(&self) -> usize {
        self.picked.iter().position(|id| Some(*id) == self.base).unwrap_or(0)
    }

    /// Takes one to be compared, or leaves it out.
    pub fn pick(&mut self, id: i64, on: bool) {
        self.picked.retain(|one| *one != id);
        if on && self.picked.len() < MOST_COMPARED {
            self.picked.push(id);
        }
    }

    /// Another list may have some of them no more.
    fn take(&mut self, list: Vec<Experiment>) {
        self.list = Loaded::Ready(list);
        if self.chosen().is_none() {
            self.chosen = None;
        }
        let mut picked = std::mem::take(&mut self.picked);
        picked.retain(|id| self.with_id(*id).is_some());
        self.comparing &= picked.len() > 1;
        self.picked = picked;
    }

    /// The session ended: what was asked with it is not answered.
    pub fn ask_again(&mut self) {
        self.results.retain(|_, r| matches!(r, Loaded::Ready(_)));
        if let Some(form) = &mut self.form {
            (form.sending, form.leaving) = (false, None);
        }
    }

    pub fn show(&mut self, look: Look) {
        (self.look, self.hover) = (look, None);
    }
}

impl App {
    /// Does something to the experiments of the environment that is open.
    pub fn experiments<T>(&mut self, what: impl FnOnce(&mut Experiments) -> T) -> Option<T> {
        self.editor.as_mut().map(|e| what(&mut e.experiments))
    }

    pub fn show_experiments(&mut self) {
        self.keep_draft();
        let Some(e) = &mut self.editor else { return };
        e.tab = Tab::Experiments;
        e.placing = None;
        self.load_experiments();
    }

    /// Reads the list; again and again while one of them is under way and looked at.
    pub fn load_experiments(&mut self) {
        let Some(e) = &mut self.editor else { return };
        // The timer of `follow` may outlive the session.
        if e.tab != Tab::Experiments || self.screen != Screen::Diagram {
            return;
        }
        e.experiments.asked += 1;
        let (id, asked) = (e.id, e.experiments.asked);
        self.work(
            move |api| api.experiments(id),
            move |s, a, answer| {
                let Some(x) = s.editor.as_mut().map(|e| &mut e.experiments) else { return };
                if x.asked != asked {
                    return;
                }
                x.lost = None;
                match answer {
                    Ok(list) => x.take(list),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    // What is known stays on the screen, and it is asked again.
                    Err(why) if x.all().iter().any(|one| one.status.under_way()) => {
                        x.lost = Some(why.to_string());
                    }
                    Err(why) => x.list = Loaded::Failed(why.to_string()),
                }
                s.read_results();
                s.follow(a);
            },
        );
    }

    fn follow(&mut self, a: &mut Act) {
        let under_way = |x: &mut Experiments| x.all().iter().any(|one| one.status.under_way());
        if self.experiments(under_way) == Some(true) {
            a.after("experiments", ASK_AGAIN, |s: &mut App, _| s.load_experiments());
        }
    }

    pub fn choose_experiment(&mut self, id: i64) {
        self.experiments(|x| {
            x.chosen = Some(id);
            x.show(Look::default());
        });
        self.read_results();
    }

    /// Puts those that are picked side by side.
    pub fn compare(&mut self) {
        self.experiments(|x| {
            x.comparing = x.picked.len() > 1;
            x.hover = None;
        });
        self.read_results();
    }

    /// Reads what came of the experiments that are looked at, where that is not known.
    fn read_results(&mut self) {
        let Some(x) = self.editor.as_mut().map(|e| &mut e.experiments) else { return };
        let looked_at = match x.chosen() {
            Some(one) => vec![one],
            None if x.comparing => x.compared(),
            None => return,
        };
        let unread: Vec<i64> = looked_at
            .iter()
            .filter(|one| one.status == Status::Completed && !x.results.contains_key(&one.id))
            .map(|one| one.id)
            .collect();
        x.results.extend(unread.iter().map(|id| (*id, Loaded::Loading)));
        for id in unread {
            self.work(
                move |api| api.results(id),
                move |s, a, answer| {
                    let results = match answer {
                        Ok(results) => Loaded::Ready(results),
                        Err(ApiError::SignedOut) => return s.session_ended(a),
                        Err(why) => Loaded::Failed(why.to_string()),
                    };
                    s.experiments(|x| x.results.insert(id, results));
                },
            );
        }
    }

    pub fn read_results_again(&mut self) {
        self.experiments(|x| x.results.retain(|_, r| !matches!(r, Loaded::Failed(_))));
        self.read_results();
    }

    /// Begins a new experiment, of the building that is chosen.
    pub fn new_experiment(&mut self) {
        let Some(e) = &mut self.editor else { return };
        let of = e.chosen_building().map(Subject::Building);
        let of = of.or(Subject::all(&e.site).first().map(|(of, _)| *of));
        e.experiments.form = Some(Form {
            name: String::new(),
            of,
            choosing: false,
            solar: NumberModel::new(1.0),
            battery: NumberModel::new(1.0),
            days: NumberModel::new(365.0),
            limit: NumberModel::new(GRID_LIMIT),
            sending: false,
            error: None,
            leaving: None,
        });
    }

    /// Makes the new experiment one of this. Its grid limit is that of the connection it has.
    pub fn experiment_on(&mut self, of: Subject) {
        let Some(e) = &mut self.editor else { return };
        let Some(form) = &mut e.experiments.form else { return };
        if form.of != Some(of) {
            form.of = Some(of);
            form.limit = NumberModel::new(of.transformer(&e.site).unwrap_or(GRID_LIMIT));
        }
    }

    /// Asks for the experiment that is filled in. What is changed of the building is kept first.
    pub fn run_experiment(&mut self, _: &mut Act) {
        let Some(e) = &mut self.editor else { return };
        let (id, kept) = (e.id, e.edits.is_empty());
        let Some(form) = &mut e.experiments.form else { return };
        let all = Subject::all(&e.site);
        let Some((of, called)) = all.into_iter().find(|(of, _)| Some(*of) == form.of) else {
            return;
        };
        if form.sending || !kept {
            return;
        }
        let name = form.called(called);
        form.sending = true;
        form.error = None;
        let (key, subject) = match of {
            Subject::Building(id) => ("building_id", id),
            Subject::Community(id) => ("lec_id", id),
        };
        let body = json!({ "name": name, key: subject,
            "pv_factor": form.solar.value(), "bess_factor": form.battery.value(),
            "horizon_hours": form.days.value() as usize * DAY, "power_contract_kw": form.limit.value() });
        self.work(
            move |api| api.run_experiment(id, &body),
            |s, a, answer| {
                let Some(x) = s.editor.as_mut().map(|e| &mut e.experiments) else { return };
                match answer {
                    Ok(id) => {
                        let leaving = x.form.take().and_then(|form| form.leaving);
                        (x.chosen, x.comparing) = (Some(id), false);
                        x.show(Look::default());
                        s.show_experiments();
                        if let Some(to) = leaving {
                            s.leave_when_saved(a, to);
                        }
                    }
                    Err(ApiError::SignedOut) => s.session_ended(a),
                    Err(why) => {
                        if let Some(form) = &mut x.form {
                            (form.sending, form.leaving) = (false, None);
                            form.error = Some(why.to_string());
                        }
                    }
                }
            },
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_period_reads_as_people_say_it() {
        assert_eq!([8760, 24, 168, 30].map(period), ["1 year", "1 day", "7 days", "30 h"]);
    }

    #[test]
    fn a_closer_look_is_of_whole_days_about_the_middle() {
        let all = Look::default();
        assert!(all.by_day(YEAR) && !all.by_day(WEEK));
        assert_eq!((all.shown(YEAR), all.shown(30)), (0..365, 0..30));
        let week = all.of(Span::Week, YEAR);
        assert_eq!(week.shown(YEAR), 179 * DAY..186 * DAY);
        assert_eq!(week.of(Span::Day, YEAR).shown(YEAR), 182 * DAY..183 * DAY);
        assert_eq!(week.of(Span::Day, YEAR).of(Span::Week, YEAR), week);
    }

    #[test]
    fn going_on_ends_with_the_last_hour() {
        let day = Look::day(0);
        assert_eq!(day.back(30), None);
        let last = day.on(30).unwrap();
        assert_eq!((last.shown(30), last.on(30)), (24..30, None));
        assert_eq!(last.back(30), Some(day));

        let mut week = day.of(Span::Week, YEAR);
        let mut weeks = 1;
        while let Some(next) = week.on(YEAR) {
            (week, weeks) = (next, weeks + 1);
        }
        assert_eq!((weeks, week.shown(YEAR)), (53, YEAR - WEEK..YEAR));
    }
}
