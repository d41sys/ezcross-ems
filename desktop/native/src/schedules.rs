//! The runs that are made again and again: how often, when next, and how the last ones went.

use serde_json::Value;
use weft::prelude::*;
use weft_kit::{Toast, Tone};

use crate::api::{ApiError, Run, Schedule};
use crate::app::{App, Leave, Loaded, Screen};

/// How long it waits before the list is asked for again while a run is under way, in seconds.
const ASK_AGAIN: f32 = 5.0;

pub const STATES: [&str; 3] = ["All states", "Active", "Paused"];
/// What the list can be put in order by.
pub const ORDERS: [&str; 4] = ["Newest", "Oldest", "Name A–Z", "Name Z–A"];

/// A list that the schedules are chosen with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Chooser {
    State,
    Order,
}

#[derive(Default)]
pub struct Schedules {
    /// The newest first.
    pub all: Loaded<Vec<Schedule>>,
    /// The list is asked for. What was known of it stays on the screen.
    pub reading: bool,
    pub words: String,
    /// The place in [`STATES`].
    pub state: usize,
    /// The place in [`ORDERS`].
    pub order: usize,
    pub open: Option<Chooser>,
    /// The one that is looked at.
    pub chosen: Option<i64>,
    /// The one that is being paused, or set going again.
    pub changing: Option<i64>,
    /// The one that a run is asked for of.
    pub starting: Option<i64>,
    /// The list is asked for because a run is under way, not by the person.
    pub following: bool,
    asked: u64,
}

impl Schedules {
    /// Those that are shown, in their order.
    pub fn found(&self) -> Vec<&Schedule> {
        let Loaded::Ready(all) = &self.all else { return Vec::new() };
        let words = self.words.trim().to_lowercase();
        let has = |d: &&Schedule| {
            d.name.to_lowercase().contains(&words) || about(d).to_lowercase().contains(&words)
        };
        let in_state = |d: &&Schedule| self.state == 0 || d.enabled == (self.state == 1);
        let mut found: Vec<&Schedule> = all.iter().filter(in_state).filter(has).collect();
        let name = |d: &&Schedule| d.name.to_lowercase();
        match self.order {
            1 => found.reverse(),
            2 => found.sort_by_key(name),
            3 => found.sort_by_key(|d| std::cmp::Reverse(name(d))),
            _ => {}
        }
        found
    }

    fn under_way(&self) -> bool {
        let Loaded::Ready(all) = &self.all else { return false };
        all.iter().any(|d| d.runs.iter().any(Run::under_way))
    }

    pub fn chosen(&self) -> Option<&Schedule> {
        let Loaded::Ready(all) = &self.all else { return None };
        all.iter().find(|d| Some(d.id) == self.chosen)
    }
}

/// `Forecast · Daily at 06:00 UTC`.
pub fn about(s: &Schedule) -> String {
    // The backend forecasts when it is not told what to run.
    let kind = match s.template["service"].as_str() {
        None | Some("forecasting") => "Forecast",
        Some("optimisation" | "optimization") => "Optimisation",
        _ => "Run",
    };
    format!("{kind} · {}", cadence(s))
}

/// How often it runs. The backend looks at the three ways to say so in this order.
fn cadence(s: &Schedule) -> String {
    if let Some(seconds) = s.interval_seconds.filter(|n| *n > 0) {
        return every(seconds);
    }
    if let Some(cron) = s.cron.as_deref().filter(|cron| !cron.is_empty()) {
        let times = at_times(cron).unwrap_or_else(|| format!("Cron {cron}"));
        return format!("{times} {}", s.timezone.as_deref().unwrap_or("UTC"));
    }
    let rule = &s.template["relative_target_rule"];
    match (rule["execute_time"].as_str(), rule["timezone"].as_str()) {
        (Some(time), zone) => format!("Daily at {time} {}", zone.unwrap_or("UTC")),
        _ if s.next_run_at.is_some() => "Once".into(),
        _ => "No times set".into(),
    }
}

/// In the largest unit that fits a whole number of times.
fn every(seconds: u64) -> String {
    let units = [(86_400, "day", "days"), (3600, "hour", "h"), (60, "minute", "min")];
    let fits = units.into_iter().find(|(unit, ..)| seconds.is_multiple_of(*unit));
    let (unit, one, many) = fits.unwrap_or((1, "second", "s"));
    match seconds / unit {
        1 => format!("Every {one}"),
        n => format!("Every {n} {many}"),
    }
}

/// The plain words of a cron expression, when it says something plain.
fn at_times(cron: &str) -> Option<String> {
    let parts: Vec<&str> = cron.split_whitespace().collect();
    let [minute, hour, date, "*", days] = parts[..] else { return None };
    let number = |words: &str, most: u32| words.parse::<u32>().ok().filter(|n| *n <= most);
    let minute = number(minute, 59)?;
    if (hour, date, days) == ("*", "*", "*") {
        return Some(format!("Hourly at :{minute:02}"));
    }
    let time = format!("{:02}:{minute:02}", number(hour, 23)?);
    match (date, days) {
        ("*", "*") => Some(format!("Daily at {time}")),
        ("*", "1-5") => Some(format!("Weekdays at {time}")),
        ("*", days) => {
            const DAYS: [&str; 8] = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
            let name = |day: &str| DAYS.get(day.parse::<usize>().ok()?).copied();
            let days: Option<Vec<&str>> = days.split(',').map(name).collect();
            Some(format!("Every {} at {time}", days?.join(", ")))
        }
        (date, "*") => Some(format!("Monthly on day {} at {time}", number(date, 31)?)),
        _ => None,
    }
}

/// How a figure of a run is written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unit {
    Euro,
    Percent,
    Plain,
}

/// The figures of a run that the web app shows: of an optimisation, or of a forecast.
pub fn figures(run: &Run) -> Vec<(&'static str, f64, Unit)> {
    const KNOWN: [(&str, &str, Unit); 7] = [
        ("total_cost_eur", "Energy cost", Unit::Euro),
        ("aggregator_margin_eur", "Margin", Unit::Euro),
        ("self_sufficiency_pct", "Self-sufficiency", Unit::Percent),
        ("peak_reduction_pct", "Peak reduction", Unit::Percent),
        ("rmse", "RMSE", Unit::Plain),
        ("mae", "MAE", Unit::Plain),
        ("r2", "R²", Unit::Plain),
    ];
    let of = |key: &str| run.metrics.as_ref()?.get(key).and_then(Value::as_f64);
    KNOWN.iter().filter_map(|(key, name, unit)| Some((*name, of(key)?, *unit))).collect()
}

impl App {
    pub fn show_schedules(&mut self) {
        self.schedules = Schedules::default();
        self.read_schedules();
    }

    pub fn read_schedules(&mut self) {
        let x = &mut self.schedules;
        x.asked += 1;
        (x.reading, x.following) = (true, false);
        let asked = x.asked;
        self.work(
            |api| api.schedules(),
            move |s, a, answer| {
                let x = &mut s.schedules;
                if x.asked != asked {
                    return;
                }
                x.reading = false;
                match answer {
                    Ok(all) => x.all = Loaded::Ready(all),
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    // What is known stays on the screen, and it is asked again.
                    Err(_) if x.following => {}
                    Err(why) => x.all = Loaded::Failed(why.to_string()),
                }
                s.follow_schedules(a);
            },
        );
    }

    fn follow_schedules(&mut self, a: &mut Act) {
        if !self.schedules.under_way() {
            return;
        }
        a.after("schedules", ASK_AGAIN, |s: &mut App, _| {
            let x = &s.schedules;
            if s.screen == Screen::Schedules && x.under_way() && !x.reading {
                s.read_schedules();
                s.schedules.following = true;
            }
        });
    }

    /// Makes one run of the schedule that is looked at. Its next usual time stays.
    pub fn run_schedule_now(&mut self) {
        let x = &mut self.schedules;
        let Some(d) = x.chosen() else { return };
        let id = d.id;
        if x.starting.is_some() || d.runs.iter().any(Run::under_way) {
            return;
        }
        x.starting = Some(id);
        self.work(
            move |api| api.run_schedule(id),
            move |s, a, answer| {
                let x = &mut s.schedules;
                x.starting.take_if(|starting| *starting == id);
                match answer {
                    Ok(run) => {
                        if let Loaded::Ready(all) = &mut x.all
                            && let Some(known) = all.iter_mut().find(|d| d.id == id)
                        {
                            known.runs.insert(0, run);
                        }
                    }
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => {
                        let title = why.title("The run isn't started");
                        let said = Toast::new(Tone::Danger, why.to_string());
                        s.toasts.push(said.title(title));
                    }
                }
                s.read_schedules();
            },
        );
    }

    /// Pauses the schedule that is looked at, or sets it going again.
    pub fn pause_or_resume(&mut self) {
        let x = &mut self.schedules;
        let Some((id, on)) = x.chosen().map(|d| (d.id, !d.enabled)) else { return };
        if x.changing.is_some() {
            return;
        }
        x.changing = Some(id);
        self.work(
            move |api| api.enable_schedule(id, on),
            move |s, a, answer| {
                let x = &mut s.schedules;
                x.changing.take_if(|changing| *changing == id);
                let again = match answer {
                    Ok(now) => {
                        if let Loaded::Ready(all) = &mut x.all
                            && let Some(known) = all.iter_mut().find(|d| d.id == id)
                        {
                            (known.enabled, known.next_run_at) = (now.enabled, now.next_run_at);
                        }
                        // The list that is on its way can have it as it was.
                        x.reading
                    }
                    Err(ApiError::SignedOut) => return s.session_ended(a),
                    Err(why) => {
                        let title = why.title("The schedule isn't changed");
                        let said = Toast::new(Tone::Danger, why.to_string());
                        s.toasts.push(said.title(title));
                        // It may be changed after all, or gone.
                        true
                    }
                };
                if again {
                    s.read_schedules();
                }
            },
        );
    }

    /// Takes one that the backend has no more out of the list.
    pub fn forget_schedule(&mut self, id: i64) {
        let x = &mut self.schedules;
        if let Loaded::Ready(all) = &mut x.all {
            all.retain(|d| d.id != id);
        }
        x.chosen.take_if(|chosen| *chosen == id);
        // The list that is on its way can still have it.
        if x.reading {
            self.read_schedules();
        }
    }

    /// Goes to a schedule from elsewhere.
    pub fn open_schedule(&mut self, a: &mut Act, id: i64) {
        self.leave(a, Leave::Schedules);
        self.schedules.chosen = Some(id);
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn schedule(id: i64, name: &str, enabled: bool, of: Value) -> Schedule {
        let mut all = json!({ "id": id, "name": name, "enabled": enabled, "template_config": {},
            "cron_expression": null, "interval_seconds": null, "next_run_at": null });
        all.as_object_mut().unwrap().extend(of.as_object().unwrap().clone());
        serde_json::from_value(all).unwrap()
    }

    #[test]
    fn how_often_a_schedule_runs_is_said_in_plain_words() {
        let interval = |n: u64| json!({ "interval_seconds": n });
        let cron = |words: &str| json!({ "cron_expression": words });
        let rule = json!({ "template_config": { "service": "forecasting", "relative_target_rule": {
            "execute_time": "09:00", "timezone": "Europe/Amsterdam" } } });
        for (of, wanted) in [
            (interval(60), "Forecast · Every minute"),
            (interval(5400), "Forecast · Every 90 min"),
            (interval(21_600), "Forecast · Every 6 h"),
            (interval(86_400), "Forecast · Every day"),
            (interval(604_800), "Forecast · Every 7 days"),
            (interval(90), "Forecast · Every 90 s"),
            (cron("5 * * * *"), "Forecast · Hourly at :05 UTC"),
            (cron("0 6 * * *"), "Forecast · Daily at 06:00 UTC"),
            (cron("30 7 * * 1-5"), "Forecast · Weekdays at 07:30 UTC"),
            (cron("0 6 * * 1,0"), "Forecast · Every Mon, Sun at 06:00 UTC"),
            (cron("0 6 1 * *"), "Forecast · Monthly on day 1 at 06:00 UTC"),
            (
                json!({ "cron_expression": "0 6 * * *", "timezone": "Europe/Amsterdam" }),
                "Forecast · Daily at 06:00 Europe/Amsterdam",
            ),
            (cron("*/15 * * * *"), "Forecast · Cron */15 * * * * UTC"),
            (cron("0 6 1 * 1"), "Forecast · Cron 0 6 1 * 1 UTC"),
            (cron("0 6 * * 9"), "Forecast · Cron 0 6 * * 9 UTC"),
            (rule, "Forecast · Daily at 09:00 Europe/Amsterdam"),
            (json!({}), "Forecast · No times set"),
            (json!({ "next_run_at": "2027-01-04T06:00:00Z" }), "Forecast · Once"),
            (
                json!({ "template_config": { "service": "optimisation" } }),
                "Optimisation · No times set",
            ),
            (json!({ "template_config": { "service": "archive" } }), "Run · No times set"),
        ] {
            assert_eq!(about(&schedule(1, "x", true, of)), wanted);
        }
    }

    #[test]
    fn schedules_are_found_by_state_and_words_in_the_order_that_is_chosen() {
        let all = vec![
            schedule(3, "street", true, json!({ "interval_seconds": 3600 })),
            schedule(2, "Roof", false, json!({ "cron_expression": "0 6 * * *" })),
            schedule(1, "avenue", true, json!({ "cron_expression": "0 6 * * *" })),
        ];
        let mut x = Schedules { all: Loaded::Ready(all), ..Schedules::default() };
        let ids = |x: &Schedules| x.found().iter().map(|d| d.id).collect::<Vec<_>>();
        let orders: Vec<_> = (0..ORDERS.len())
            .map(|order| {
                x.order = order;
                ids(&x)
            })
            .collect();
        assert_eq!(orders, [[3, 2, 1], [1, 2, 3], [1, 2, 3], [3, 2, 1]]);
        x.order = 0;
        let states: Vec<_> = (0..STATES.len())
            .map(|state| {
                x.state = state;
                ids(&x)
            })
            .collect();
        assert_eq!(states, [vec![3, 2, 1], vec![3, 1], vec![2]]);
        (x.state, x.words) = (1, " daily ".into());
        assert_eq!(ids(&x), [1]);
    }
}
