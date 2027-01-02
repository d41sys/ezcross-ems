//! What came of an experiment, or of a few, as a CSV file.

use std::fmt::Write;
use std::path::PathBuf;

use weft::SaveOptions;
use weft::prelude::*;
use weft_kit::{Button, ButtonSize, Segmented, Toast, Tone};

use crate::api::{ApiError, Experiment, Results};
use crate::app::{App, Editor, Loaded};
use crate::compare::{MEASURES, Unit};
use crate::datasets::write_whole;
use crate::experiments::{DAY, Experiments};
use crate::experiments_screen::{month_and_day, subject_of};
use crate::icons::art;
use crate::ui::{self, PART};

/// The panel that asks where the file goes is tagged with it.
pub const PANEL: &str = "experiments";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum What {
    Hours,
    Totals,
}

/// A spreadsheet reads a file in the way numbers are written where it is used.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Format {
    /// `1.5,2.5`
    Comma,
    /// `1,5;2,5`
    Semicolon,
}

/// What is asked before a file is saved.
#[derive(Debug)]
pub struct Export {
    /// The experiments, in the order of their columns.
    of: Vec<i64>,
    what: What,
    format: Format,
}

/// An experiment with what came of it.
type Done<'a> = (&'a Experiment, &'a Results);

struct Csv {
    out: String,
    format: Format,
    /// The line has a cell already.
    within: bool,
}

impl Csv {
    fn new(format: Format) -> Csv {
        Csv { out: String::new(), format, within: false }
    }

    fn next(&mut self) {
        if self.within {
            self.out.push(if self.format == Format::Comma { ',' } else { ';' });
        }
        self.within = true;
    }

    fn end(&mut self) {
        self.out.push_str("\r\n");
        self.within = false;
    }

    fn words(&mut self, words: &str) {
        self.next();
        // A spreadsheet would work these out, as it does a formula.
        let sum = words.starts_with(['=', '+', '-', '@', '\t', '\r']);
        if sum || words.contains([',', ';', '"', '\n', '\r']) {
            let words = words.replace('"', "\"\"");
            let _ = write!(self.out, "\"{}{words}\"", if sum { "'" } else { "" });
        } else {
            self.out.push_str(words);
        }
    }

    /// To the milliwatt-hour. Nothing is written of what is not known.
    fn number(&mut self, v: Option<f64>) {
        self.next();
        let Some(v) = v else { return };
        let from = self.out.len();
        // No zero is below zero.
        let _ = write!(self.out, "{v:.6}", v = if v.abs() < 5e-7 { 0.0 } else { v });
        let kept = self.out.trim_end_matches('0').trim_end_matches('.').len();
        self.out.truncate(kept);
        if self.format == Format::Semicolon
            && let Some(point) = self.out[from..].find('.')
        {
            self.out.replace_range(from + point..=from + point, ",");
        }
    }

    /// Excel takes a file for one in the alphabet of the computer when it isn't told otherwise.
    fn done(self) -> Vec<u8> {
        let mark = if self.out.is_ascii() { "" } else { "\u{feff}" };
        [mark.as_bytes(), self.out.as_bytes()].concat()
    }
}

/// The names of the experiments, with a number when one comes again.
fn names(all: &[Done]) -> Vec<String> {
    let name = |at: usize| {
        let name = &all[at].0.name;
        match all[..at].iter().filter(|(one, _)| one.name == *name).count() {
            0 => name.clone(),
            n => format!("{name} ({})", n + 1),
        }
    };
    (0..all.len()).map(name).collect()
}

/// A line for each hour. To the grid is above zero here, so that it adds up to its total.
fn hours(all: &[Done], format: Format) -> Vec<u8> {
    const COLUMNS: [&str; 5] = [
        "Demand (kWh)",
        "Solar (kWh)",
        "From the grid (kWh)",
        "To the grid (kWh)",
        "In the battery (kWh)",
    ];
    let mut csv = Csv::new(format);
    for words in ["Hour", "Month", "Day", "Time"] {
        csv.words(words);
    }
    for name in names(all) {
        for column in COLUMNS {
            match all.len() {
                1 => csv.words(column),
                _ => csv.words(&format!("{name}: {column}")),
            }
        }
    }
    csv.end();
    let last = all.iter().map(|(_, r)| r.hours.demand.len()).max().unwrap_or(0);
    for at in 0..last {
        csv.number(Some((at + 1) as f64));
        // A date in words is read as one only by a spreadsheet in that language.
        let (month, day) = month_and_day(at / DAY);
        csv.number(Some(month as f64));
        csv.number(Some(day as f64));
        csv.words(&format!("{:02}:00", at % DAY));
        for (_, r) in all {
            let h = &r.hours;
            let of = |series: &[f64]| series.get(at).copied();
            csv.number(of(&h.demand));
            csv.number(of(&h.solar));
            csv.number(of(&h.from_grid));
            csv.number(of(&h.to_grid).map(|v| -v));
            csv.number(of(&h.charge));
        }
        csv.end();
    }
    csv.done()
}

/// What each was run with, and the figures on its page.
fn totals(all: &[Done], format: Format) -> Vec<u8> {
    let mut csv = Csv::new(format);
    csv.words("Experiment");
    for name in names(all) {
        csv.words(&name);
    }
    csv.end();
    csv.words("Building or community");
    for (one, _) in all {
        csv.words(subject_of(one));
    }
    csv.end();
    let mut line = |name: &str, of: &dyn Fn(Done) -> Option<f64>| {
        csv.words(name);
        for one in all {
            csv.number(of(*one));
        }
        csv.end();
    };
    line("Period (hours)", &|(one, _)| Some(one.horizon_hours as f64));
    line("Solar (times what is installed)", &|(one, _)| one.pv_factor);
    line("Battery (times what is installed)", &|(one, _)| one.bess_factor);
    line("Grid limit (kW)", &|(one, _)| one.power_contract_kw);
    for m in &MEASURES {
        let unit = match m.unit {
            Unit::Percent => "%",
            Unit::Energy => "kWh",
            Unit::Power => "kW",
            Unit::Euro => "EUR",
        };
        line(&format!("{} ({unit})", m.name), &|(one, _)| m.of(one));
    }
    // Without the hours it is not known what the grid limit held back.
    let held = |of: fn(&Results) -> f64| move |(_, r): Done| r.has_hours().then(|| of(r));
    line("Demand not supplied (kWh)", &held(|r| r.unmet));
    line("Solar not used (kWh)", &held(|r| r.cut));
    csv.done()
}

/// A name that a file can have.
fn file_name(name: &str) -> String {
    let fits = |c: char| if c.is_control() || "/:\\".contains(c) { '-' } else { c };
    let name: String = name.trim().trim_start_matches('.').chars().map(fits).take(80).collect();
    format!("{}.csv", if name.is_empty() { "Experiment" } else { &name })
}

impl Experiments {
    /// Those of `ids` of which it is known what came.
    fn done(&self, ids: &[i64]) -> Option<Vec<Done<'_>>> {
        let done = |id: &i64| {
            let one = self.all().iter().find(|one| one.id == *id)?;
            match self.results.get(id)? {
                Loaded::Ready(results) => Some((one, results)),
                _ => None,
            }
        };
        ids.iter().map(done).collect()
    }

    /// Those that are looked at now.
    fn looked_at(&self) -> Vec<i64> {
        self.chosen().map_or_else(|| self.picked.clone(), |one| vec![one.id])
    }
}

impl App {
    pub fn ask_to_export(&mut self, a: &mut Act) {
        let asked = self.experiments(|x| {
            let of = x.looked_at();
            let Some(done) = x.done(&of) else { return };
            let what = match done.iter().any(|(_, r)| r.has_hours()) {
                true => What::Hours,
                false => What::Totals,
            };
            x.export = Some(Export { of, what, format: Format::Comma });
        });
        if asked.is_some() {
            a.focus("choose-place");
        }
    }

    fn choose_place(&mut self, a: &mut Act) {
        let name = self.experiments(|x| {
            let export = x.export.as_ref()?;
            let name = match x.done(&export.of)?.as_slice() {
                [(one, _)] => one.name.clone(),
                _ => "Experiments".into(),
            };
            Some(match export.what {
                What::Hours => name,
                What::Totals => format!("{name} totals"),
            })
        });
        if let Some(name) = name.flatten() {
            a.save_panel(PANEL, SaveOptions::new().name(file_name(&name)));
        }
    }

    /// Writes the file that was asked for. The window goes on meanwhile.
    pub fn export(&mut self, to: PathBuf) {
        let asked = self.experiments(|x| {
            let export = x.export.take()?;
            let own = |(one, r): Done| (one.clone(), r.clone());
            let done = x.done(&export.of).map(|all| all.into_iter().map(own).collect::<Vec<_>>());
            Some((export, done))
        });
        let Some((export, done)) = asked.flatten() else { return };
        let Some(done) = done else {
            let words = "What was to be saved was deleted meanwhile.";
            self.toasts.push(Toast::new(Tone::Danger, words).title("The file isn't saved"));
            return;
        };
        let name = to.file_name().unwrap_or_default().to_string_lossy().into_owned();
        self.carry(
            move |_| {
                let done: Vec<Done> = done.iter().map(|(one, r)| (one, r)).collect();
                let file = match export.what {
                    What::Hours => hours(&done, export.format),
                    What::Totals => totals(&done, export.format),
                };
                write_whole(&to, &file)
                    .map_err(|why| ApiError::Refused(format!("The file can't be written: {why}.")))
            },
            move |s, _, answer| {
                s.toasts.push(match answer {
                    Ok(()) => Toast::new(Tone::Success, name).title("File saved"),
                    Err(why) => {
                        Toast::new(Tone::Danger, why.to_string()).title("The file isn't saved")
                    }
                });
            },
        );
    }
}

/// The button that asks for the file of what is looked at.
pub fn button(x: &Experiments, cx: &Cx) -> Option<El<App>> {
    x.done(&x.looked_at())?;
    let save = Button::new("export", "Save as CSV…").icon(art("download"));
    Some(ui::second_button(save.on_press(App::ask_to_export), cx))
}

pub fn dialog(e: &Editor, cx: &Cx) -> Option<[El<App>; 2]> {
    const WHAT: [What; 2] = [What::Hours, What::Totals];
    const FORMATS: [Format; 2] = [Format::Comma, Format::Semicolon];
    let x = &e.experiments;
    let export = x.export.as_ref()?;
    let done = x.done(&export.of)?;
    let change = |s: &mut App, change: &dyn Fn(&mut Export)| {
        s.experiments(|x| x.export.as_mut().map(change));
    };
    let what = ui::choices(cx, |cx| {
        Segmented::new("export-what", "What is saved", ["Every hour", "Totals"])
            .size(ButtonSize::Compact)
            .selected(WHAT.iter().position(|what| *what == export.what))
            .on_select(move |s: &mut App, _, i| change(s, &|export| export.what = WHAT[i]))
            .build(cx)
    });
    let format = ui::choices(cx, |cx| {
        Segmented::new("export-format", "Between the columns", ["Comma", "Semicolon"])
            .size(ButtonSize::Compact)
            .selected(FORMATS.iter().position(|format| *format == export.format))
            .on_select(move |s: &mut App, _, i| change(s, &|export| export.format = FORMATS[i]))
            .build(cx)
    });
    let about_what = match export.what {
        What::Hours => "Demand, solar, grid and battery in kWh, one line an hour.",
        What::Totals => "What it was run with, and the figures on the page.",
    };
    let about_format = match export.format {
        Format::Comma => "Numbers are written as 1.5. For Excel in English, and for Python and R.",
        Format::Semicolon => "Numbers are written as 1,5. For Excel in Dutch, German or French.",
    };
    let part = |name, control: El<App>, about| {
        let control = row().w_full().child(control);
        ui::labelled(name, control, cx).child(ui::note(about, cx))
    };
    let hours = done.iter().any(|(_, r)| r.has_hours());
    let body = col()
        .gap(PART + 4.0)
        .children(hours.then(|| part("What is saved", what, about_what)))
        .child(part("Between the columns", format, about_format));
    let cancel = Button::new("cancel-export", "Cancel").on_press(|s: &mut App, _| close(s));
    let save = Button::new("choose-place", "Choose a place…")
        .icon(art("download"))
        .on_press(App::choose_place);
    let about = match (done.as_slice(), hours) {
        (_, false) => "The hours were not kept: the file has the totals.".into(),
        ([(one, _)], _) => one.name.clone(),
        (all, _) => format!("{} experiments beside each other in one file.", all.len()),
    };
    let dialog = ui::Dialog {
        key: "export-form",
        name: "Save as CSV",
        about: &about,
        glyph: "download",
        danger: false,
        first: "choose-place",
    };
    Some(dialog.build(body, [ui::second_button(cancel, cx), ui::button(save, cx)], cx, close))
}

fn close(s: &mut App) {
    s.experiments(|x| x.export = None);
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;
    use crate::api::Series;

    fn one(name: &str, of: &str) -> Experiment {
        serde_json::from_value(json!({ "id": 1, "name": name, "building_id": 1,
            "building_name": of, "lec_id": null, "lec_name": null, "status": "COMPLETED",
            "horizon_hours": 24, "pv_factor": 1.5, "bess_factor": null, "power_contract_kw": 250,
            "kpis": { "self_sufficiency_pct": 40.25, "grid_import_kwh": 3.5 },
            "error_message": null, "created_at": "2026-12-05T10:00:00" }))
        .unwrap()
    }

    fn results(demand: &[f64]) -> Results {
        let hours = Series {
            demand: demand.to_vec(),
            solar: vec![0.1 + 0.2; demand.len()],
            from_grid: vec![1.0; demand.len()],
            to_grid: vec![-0.0; demand.len()],
            charge: vec![-2.5; demand.len()],
        };
        Results { hours, unmet: 1.0, ..Results::default() }
    }

    fn lines(file: Vec<u8>) -> Vec<String> {
        String::from_utf8(file).unwrap().lines().map(Into::into).collect()
    }

    #[test]
    fn hours_are_written_with_a_date_and_numbers_for_each_spreadsheet() {
        let (one, all) = (one("Roof", "House"), results(&[2.0; 26]));
        let comma = lines(hours(&[(&one, &all)], Format::Comma));
        assert_eq!(comma.len(), 27);
        assert_eq!(
            comma[0],
            "Hour,Month,Day,Time,Demand (kWh),Solar (kWh),From the grid (kWh),To the grid (kWh),\
             In the battery (kWh)"
        );
        assert_eq!(comma[26], "26,1,2,01:00,2,0.3,1,0,-2.5");
        let semicolon = lines(hours(&[(&one, &all)], Format::Semicolon));
        assert_eq!(semicolon[26], "26;1;2;01:00;2;0,3;1;0;-2,5");
    }

    #[test]
    fn experiments_are_beside_each_other_also_when_one_is_shorter_or_has_the_same_name() {
        let roof = one("Roof", "House");
        let (long, short) = (results(&[2.0, 3.0]), results(&[4.0]));
        let file = lines(hours(&[(&roof, &long), (&roof, &short)], Format::Comma));
        assert!(file[0].contains(",Roof: Demand (kWh),") && file[0].contains("Roof (2): Solar"));
        assert_eq!(file[2], "2,1,1,01:00,3,0.3,1,0,-2.5,,,,,");
    }

    #[test]
    fn a_name_does_no_harm_in_a_spreadsheet() {
        let none = Results::default();
        for (name, written) in [
            ("Roof, south", "\"Roof, south\""),
            ("=1+1", "\"'=1+1\""),
            ("-5 \"kW\"", "\"'-5 \"\"kW\"\"\""),
            ("@x", "\"'@x\""),
        ] {
            let file = lines(totals(&[(&one(name, "House"), &none)], Format::Comma));
            assert_eq!(file[0], format!("Experiment,{written}"));
        }
        let file = totals(&[(&one("Östra", "House"), &none)], Format::Comma);
        assert!(file.starts_with("\u{feff}Experiment,Östra".as_bytes()));
        assert_eq!(file_name(" ../a:b "), "-a-b.csv");
        assert_eq!(file_name(""), "Experiment.csv");
    }

    #[test]
    fn totals_have_the_settings_and_leave_out_what_is_not_known() {
        let roof = one("Roof", "House");
        let (known, none) = (results(&[2.0]), Results::default());
        let file = lines(totals(&[(&roof, &known), (&roof, &none)], Format::Semicolon));
        for line in [
            "Building or community;House;House",
            "Solar (times what is installed);1,5;1,5",
            "Battery (times what is installed);;",
            "Grid limit (kW);250;250",
            "Self-sufficiency (%);40,25;40,25",
            "From the grid (kWh);3,5;3,5",
            "Demand not supplied (kWh);1;",
        ] {
            assert!(file.iter().any(|have| have == line), "{line} in {file:#?}");
        }
    }
}
