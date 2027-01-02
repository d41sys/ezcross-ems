//! What changed in the workspace, the newest first: the log of the web app's Activity page.

use objc2_foundation::{NSDate, NSTimeZone};
use weft::prelude::*;
use weft_kit::DateValue;

use crate::api::{ApiError, Change, Changes, quoted};
use crate::app::{App, Loaded, Screen};

/// How many changes a page has, as in the web app.
pub const PAGE: usize = 25;
/// The backend skips no more changes than this.
const MOST_SKIPPED: usize = 10_000;
/// How long the person types nothing before what they typed is looked for.
const TYPED: f32 = 0.3;

/// The kinds of things that change: what the backend calls them, and their name and picture here.
pub const KINDS: [(&str, &str, &str); 6] = [
    ("environment", "Environments", "building"),
    ("simulation", "Experiments", "runs"),
    ("forecast", "Forecasts", "graph-up"),
    ("optimisation", "Optimisations", "zap"),
    ("schedule", "Schedules", "calendar"),
    ("dataset", "Datasets", "database"),
];

/// A list that changes are chosen with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Chooser {
    Kind,
    Environment,
}

/// The changes of one day, each with its time on this computer's clock.
#[derive(Debug, PartialEq)]
pub struct Day {
    pub date: i64,
    pub changes: Vec<(String, Change)>,
}

/// A page of the log.
pub struct Log {
    pub days: Vec<Day>,
    /// How many changes all pages have.
    pub total: usize,
}

#[derive(Default)]
pub struct Activity {
    pub log: Loaded<Log>,
    pub words: String,
    /// The place in [`KINDS`] of the kind that is shown.
    pub kind: Option<usize>,
    pub environment: Option<i64>,
    /// The first page is 0.
    pub page: usize,
    /// The log is asked for. What was known of it stays on the screen.
    pub reading: bool,
    pub open: Option<Chooser>,
    /// The change whose thing is being opened.
    pub opening: Option<String>,
    asked: u64,
}

impl Activity {
    pub fn narrowed(&self) -> bool {
        self.kind.is_some() || self.environment.is_some() || !self.words.trim().is_empty()
    }

    fn query(&self) -> String {
        let mut query = format!("skip={}&limit={PAGE}", self.page * PAGE);
        if let Some(kind) = self.kind {
            query += &format!("&category={}", KINDS[kind].0);
        }
        if let Some(id) = self.environment {
            query += &format!("&environment_id={id}");
        }
        let words: String = self.words.trim().chars().take(200).collect();
        if !words.is_empty() {
            query += &format!("&q={}", quoted(&words));
        }
        query
    }
}

impl Log {
    pub fn last_page(&self) -> usize {
        self.total.saturating_sub(1).min(MOST_SKIPPED) / PAGE
    }
}

/// What a change leads to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Way {
    /// An environment, and the experiment in it.
    Environment(i64, Option<i64>),
    Dataset(i64),
    Schedule(i64),
}

/// Where the thing that changed is shown. Forecasts and optimisations have no screen here.
pub fn leads_to(change: &Change) -> Option<Way> {
    match change.object_type.as_str() {
        "environment" => Some(Way::Environment(change.environment_id?, None)),
        "simulation" => Some(Way::Environment(change.environment_id?, Some(change.object_id))),
        "dataset" => Some(Way::Dataset(change.object_id)),
        "schedule" => Some(Way::Schedule(change.object_id)),
        _ => None,
    }
}

impl App {
    pub fn show_activity(&mut self) {
        self.activity = Activity::default();
        self.refresh_activity();
    }

    /// Reads the log, and the environments that its changes are chosen by.
    pub fn refresh_activity(&mut self) {
        self.read_activity();
        self.read_list();
    }

    pub fn read_activity(&mut self) {
        // The timer of `look_for` may outlive the screen.
        if self.screen != Screen::Activity {
            return;
        }
        let x = &mut self.activity;
        x.asked += 1;
        x.reading = true;
        let (asked, query) = (x.asked, x.query());
        self.work(
            move |api| api.activity(&query),
            move |s, a, answer| {
                let x = &mut s.activity;
                if x.asked != asked {
                    return;
                }
                x.reading = false;
                match answer {
                    Ok(Changes { items, total }) => {
                        let log = Log { days: by_day(items, zone), total };
                        // Things were deleted, and this page with them.
                        if log.days.is_empty() && x.page > 0 {
                            x.page = log.last_page().min(x.page - 1);
                            return s.read_activity();
                        }
                        x.log = Loaded::Ready(log);
                    }
                    Err(ApiError::SignedOut) => s.session_ended(a),
                    Err(why) => x.log = Loaded::Failed(why.to_string()),
                }
            },
        );
    }

    /// Shows other changes, from the first page on.
    pub fn narrow(&mut self, change: impl FnOnce(&mut Activity)) {
        change(&mut self.activity);
        self.activity.page = 0;
        self.read_activity();
    }

    pub fn look_for(&mut self, a: &mut Act, words: String) {
        self.activity.words = words;
        a.after("activity", TYPED, |s: &mut App, _| s.narrow(|_| ()));
    }

    pub fn turn_to(&mut self, page: usize) {
        self.activity.page = page;
        self.read_activity();
    }

    pub fn open_change(&mut self, a: &mut Act, id: &str, to: Way) {
        if self.opening.is_some() {
            return;
        }
        match to {
            Way::Dataset(dataset) => self.open_dataset(a, dataset),
            Way::Schedule(schedule) => self.open_schedule(a, schedule),
            Way::Environment(environment, experiment) => {
                self.activity.opening = Some(id.into());
                self.open_at(environment, experiment);
            }
        }
    }
}

/// The changes by the day they were made, on a clock that is `zone` seconds ahead of UTC.
fn by_day(changes: Vec<Change>, zone: impl Fn(i64) -> i64) -> Vec<Day> {
    let mut days: Vec<Day> = Vec::new();
    for change in changes {
        let (date, clock) = on_clock(change.occurred_at, zone(change.occurred_at));
        let line = (clock, change);
        match days.last_mut().filter(|day| day.date == date) {
            Some(day) => day.changes.push(line),
            None => days.push(Day { date, changes: vec![line] }),
        }
    }
    days
}

const DAY: i64 = 86_400;

/// How many seconds this computer's clock was ahead of UTC at `at`, in seconds since 1970.
pub fn zone(at: i64) -> i64 {
    NSTimeZone::localTimeZone()
        .secondsFromGMTForDate(&NSDate::dateWithTimeIntervalSince1970(at as f64)) as i64
}

/// This second, since 1970.
pub fn now() -> i64 {
    NSDate::now().timeIntervalSince1970() as i64
}

/// The day and the time of `at` on a clock that is `ahead` seconds ahead of UTC.
pub fn on_clock(at: i64, ahead: i64) -> (i64, String) {
    let at = at + ahead;
    let minute = at.rem_euclid(DAY) / 60;
    (at.div_euclid(DAY), format!("{:02}:{:02}", minute / 60, minute % 60))
}

/// The day it is on this computer's clock.
pub fn today() -> i64 {
    let now = now();
    (now + zone(now)).div_euclid(DAY)
}

/// The date of a day that is counted from 1970.
pub fn date(day: i64) -> DateValue {
    DateValue::new(1970, 1, 1).add_days(day as i32)
}

/// The second since 1970 of `2026-12-28T10:00:00.5+01:00`. A stamp without a zone is in UTC.
pub fn moment(stamp: &str) -> Option<i64> {
    let date = DateValue::parse_iso(stamp.get(..10)?)?;
    let part = |words: &str, at: usize| words.get(at..at + 2)?.parse::<i64>().ok();
    let clock = stamp.get(11..19)?;
    let second = part(clock, 0)? * 3600 + part(clock, 3)? * 60 + part(clock, 6)?;
    let zone = stamp[19..].trim_start_matches(|c: char| c == '.' || c.is_ascii_digit());
    let ahead = match zone.chars().next() {
        None | Some('Z') => 0,
        Some('+') => part(zone, 1)? * 3600 + part(zone, 4)? * 60,
        Some('-') => -(part(zone, 1)? * 3600 + part(zone, 4)? * 60),
        Some(_) => return None,
    };
    // Howard Hinnant's `days_from_civil`: a year that begins in March has its leap day last.
    let (month, day) = (i64::from(date.month), i64::from(date.day));
    let year = i64::from(date.year) - i64::from(month <= 2);
    let of_year = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    let leaps = year.div_euclid(4) - year.div_euclid(100) + year.div_euclid(400);
    let days = year * 365 + leaps + of_year - 719_468;
    Some(days * DAY + second - ahead)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_stamp_is_a_moment_in_every_zone() {
        assert_eq!(moment("1970-01-01T00:00:00Z"), Some(0));
        assert_eq!(moment("2000-02-29T12:00:00+00:00"), Some(951_825_600));
        for same in [
            "2026-12-28T10:00:00",
            "2026-12-28T10:00:00.123456Z",
            "2026-12-28T11:00:00.5+01:00",
            "2026-12-28T04:30:00-05:30",
        ] {
            assert_eq!(moment(same), Some(1_798_452_000), "{same}");
        }
        for wrong in ["", "2026-12-28", "2026-13-28T10:00:00Z", "2026-12-28T10:00:00é"] {
            assert_eq!(moment(wrong), None, "{wrong}");
        }
    }

    #[test]
    fn a_day_begins_at_midnight_on_the_clock_of_the_person() {
        let change = |stamp: &str| Change {
            id: stamp.into(),
            occurred_at: moment(stamp).unwrap(),
            ..Change::default()
        };
        let changes = ["2026-12-31T23:30:00Z", "2026-12-31T22:59:00Z", "2026-12-31T00:05:00Z"];
        let days = by_day(changes.map(change).into(), |_| 3600);
        let shown: Vec<(String, Vec<&str>)> = days
            .iter()
            .map(|d| (date(d.date).to_iso(), d.changes.iter().map(|(at, _)| at.as_str()).collect()))
            .collect();
        let wanted = [
            ("2027-01-01".to_string(), vec!["00:30"]),
            ("2026-12-31".to_string(), vec!["23:59", "01:05"]),
        ];
        assert_eq!(shown, wanted);
    }
}
