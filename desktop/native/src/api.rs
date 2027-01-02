//! The calls the app makes to the backend. Each one blocks: they are made on a thread
//! (`App::work`), never in a handler.

use std::collections::HashMap;
use std::fmt;
use std::fs::File;
use std::hash::{BuildHasher, Hasher, RandomState};
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::de::{DeserializeOwned, Error};
use serde::{Deserialize, Deserializer};
use serde_json::{Map, Value, json};
use ureq::Body;
use ureq::http::{Method, Request, Response, StatusCode};

use crate::activity;
use crate::profiles::{Profile, ProfileKind, Source};
use crate::shapes::LonLat;

/// The most the backend gives in one answer to a list.
const PAGE: usize = 100;
const PATIENCE: Duration = Duration::from_secs(20);
/// For a dataset, and for a copy of an environment, which has all files of the original.
const PATIENCE_FOR_FILES: Duration = Duration::from_secs(600);

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ApiError {
    /// The session is over, or the password was wrong.
    SignedOut,
    /// The backend said no, and why.
    Refused(String),
    Unreachable,
    /// It was asked to make something, and its answer did not come.
    NoAnswer,
}

impl ApiError {
    /// What is said of a change that failed. Only one that was refused is known not to be made.
    pub fn title(&self, refused: &'static str) -> &'static str {
        match self {
            ApiError::Refused(_) => refused,
            _ => "The change was not confirmed",
        }
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ApiError::SignedOut => f.write_str("Your session has ended. Sign in again."),
            ApiError::Refused(why) => f.write_str(why),
            ApiError::Unreachable => {
                f.write_str("The server can't be reached. Check that the backend is running.")
            }
            ApiError::NoAnswer => f.write_str(
                "The server gave no answer. It may have been made: look before you try again.",
            ),
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct Environment {
    pub id: i64,
    pub name: String,
    pub description: Option<String>,
    pub environment_type: String,
    pub status: String,
    pub country: String,
    pub updated_at: String,
    pub latitude: Option<f64>,
    pub longitude: Option<f64>,
    pub metadata: Option<Value>,
    /// Only the list of environments says it. A new one has none.
    #[serde(default)]
    pub experiment_count: usize,
}

impl Environment {
    pub fn canvas(&self) -> Option<&Value> {
        self.metadata.as_ref()?.get("grid_canvas_state")
    }

    /// It is of an energy community, and not of a building.
    pub fn community(&self) -> bool {
        self.environment_type == "LEC"
    }
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Building {
    pub id: i64,
    pub name: String,
    pub building_type: String,
    pub connected_to_network: bool,
    pub floor_area_m2: Option<f64>,
    pub num_floors: Option<f64>,
    pub construction_year: Option<f64>,
    pub height_m: Option<f64>,
    pub latitude: Option<f64>,
    pub longitude: Option<f64>,
}

/// An energy community, and the buildings in it. A building is in one at most.
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Community {
    pub id: i64,
    pub name: String,
    pub transformer_capacity_kw: f64,
    pub building_ids: Vec<i64>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Asset {
    pub id: i64,
    pub name: String,
    pub asset_type: String,
    pub building_id: Option<i64>,
    pub capacity_kw: Option<f64>,
    pub storage_kwh: Option<f64>,
    /// A share of one. A heat pump's is its COP over ten.
    pub efficiency: Option<f64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum Status {
    Pending,
    Running,
    Completed,
    Failed,
}

impl Status {
    pub fn under_way(self) -> bool {
        matches!(self, Status::Pending | Status::Running)
    }
}

/// A simulation of a building, or of a community.
#[derive(Clone, Debug, Deserialize)]
pub struct Experiment {
    pub id: i64,
    pub name: String,
    pub building_id: Option<i64>,
    pub building_name: Option<String>,
    /// The community, when it is of one.
    pub lec_id: Option<i64>,
    pub lec_name: Option<String>,
    pub status: Status,
    /// `rule_based` is what this app runs.
    pub algorithm_used: Option<String>,
    /// The year it is of. One that is run here is of none in particular.
    pub sim_year: Option<i32>,
    pub horizon_hours: usize,
    pub pv_factor: Option<f64>,
    pub bess_factor: Option<f64>,
    pub power_contract_kw: Option<f64>,
    pub kpis: Option<Value>,
    pub error_message: Option<String>,
    pub created_at: String,
}

/// A line of the activity log.
#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
pub struct Change {
    pub id: String,
    pub category: String,
    pub action: String,
    pub object_type: String,
    pub object_id: i64,
    pub object_name: String,
    pub status: Option<String>,
    pub detail: Option<String>,
    pub environment_id: Option<i64>,
    pub environment_name: Option<String>,
    pub schedule_id: Option<i64>,
    pub actor_name: Option<String>,
    /// In seconds since 1970.
    #[serde(deserialize_with = "moment")]
    pub occurred_at: i64,
}

fn moment<'de, D: Deserializer<'de>>(stamp: D) -> Result<i64, D::Error> {
    let stamp = String::deserialize(stamp)?;
    activity::moment(&stamp).ok_or_else(|| D::Error::custom(format!("{stamp} is no moment")))
}

/// A page of the activity log.
#[derive(Deserialize)]
pub struct Changes {
    pub items: Vec<Change>,
    /// How many all pages have.
    pub total: usize,
}

/// A file that runs are made with.
#[derive(Clone, Debug, Deserialize)]
pub struct Dataset {
    pub id: i64,
    pub name: String,
    pub description: Option<String>,
    /// `DEMAND`, `PV`, `WEATHER`, `TARIFF` or `OTHER`.
    pub category: String,
    /// `CSV` or `JSON`.
    pub file_type: String,
    pub file_size_bytes: u64,
    /// Only the rows of a CSV file are counted.
    pub row_count: Option<u64>,
    /// What was read in the file.
    #[serde(rename = "metadata_")]
    known: Option<Value>,
    pub created_at: String,
}

/// A name that nothing else has.
pub fn unheard_of() -> String {
    format!("ezcross-{:016x}", RandomState::new().build_hasher().finish())
}

/// A file that becomes a dataset.
pub struct NewDataset {
    pub file: PathBuf,
    pub name: String,
    pub category: &'static str,
    pub description: String,
}

/// The type of a form, and the form.
type Form = (String, Vec<u8>);

/// The form that the backend takes a file in. `words` go with it, those that are not empty.
fn form(words: &[(&str, &str)], name: &str, size: usize, mut file: impl Read) -> io::Result<Form> {
    // Nobody can write a file that has it.
    let mark = unheard_of();
    let room: usize = words.iter().map(|(_, what)| what.len()).sum();
    let mut form = Vec::with_capacity(size + room + 1024);
    let head = |about: &str| format!("--{mark}\r\ncontent-disposition: form-data; {about}\r\n\r\n");
    for (name, what) in words.iter().filter(|(_, what)| !what.is_empty()) {
        form.extend_from_slice(head(&format!("name=\"{name}\"")).as_bytes());
        form.extend_from_slice(what.as_bytes());
        form.extend_from_slice(b"\r\n");
    }
    // As a browser writes a name in a form.
    let name = name.replace('"', "%22").replace('\r', "%0D").replace('\n', "%0A");
    form.extend_from_slice(head(&format!("name=\"file\"; filename=\"{name}\"")).as_bytes());
    file.read_to_end(&mut form)?;
    form.extend_from_slice(format!("\r\n--{mark}--\r\n").as_bytes());
    Ok((format!("multipart/form-data; boundary={mark}"), form))
}

fn form_of(file: &Path, words: &[(&str, &str)]) -> Result<Form, ApiError> {
    let read = || {
        let open = File::open(file)?;
        let size = open.metadata()?.len() as usize;
        form(words, &file.file_name().unwrap_or_default().to_string_lossy(), size, open)
    };
    read().map_err(|why| ApiError::Refused(format!("The file can't be read: {why}.")))
}

impl Dataset {
    /// What its file is called when it is saved.
    pub fn file_name(&self) -> String {
        let was = self.known.as_ref().and_then(|k| k["original_filename"].as_str());
        let kind = was.and_then(|name| Path::new(name).extension()?.to_str()).unwrap_or("csv");
        let name = self.name.replace(['/', ':'], "-");
        if name.to_lowercase().ends_with(&format!(".{}", kind.to_lowercase())) {
            name
        } else {
            format!("{name}.{kind}")
        }
    }

    /// The first and the last date in the file, as they are written there.
    pub fn dates(&self) -> Option<(&str, &str)> {
        let of = |key| self.known.as_ref()?[key].as_str().filter(|date| !date.is_empty());
        Some((of("first_date")?, of("last_date")?))
    }
}

/// The first rows of a dataset.
#[derive(Debug, PartialEq)]
pub struct Preview {
    pub columns: Vec<String>,
    /// Each has a value for every column.
    pub rows: Vec<Vec<String>>,
}

/// What an account is made with.
pub struct NewAccount {
    pub name: String,
    pub email: String,
    pub password: String,
}

/// What the backend says of an email that has an account.
pub const KNOWN_EMAIL: &str = "Email already registered";

/// Runs that are made again and again.
#[derive(Clone, Debug, Deserialize)]
pub struct Schedule {
    pub id: i64,
    pub name: String,
    /// What is run.
    #[serde(rename = "template_config")]
    pub template: Value,
    /// In the time zone below.
    #[serde(rename = "cron_expression")]
    pub cron: Option<String>,
    /// UTC when it is not told.
    #[serde(default)]
    pub timezone: Option<String>,
    pub interval_seconds: Option<u64>,
    pub enabled: bool,
    /// In seconds since 1970. One that is paused keeps the time it had.
    #[serde(default, deserialize_with = "maybe_moment")]
    pub next_run_at: Option<i64>,
    /// The newest first, no more than eight.
    #[serde(rename = "recent_runs", default)]
    pub runs: Vec<Run>,
}

/// A run that a schedule made.
#[derive(Clone, Debug, Deserialize)]
pub struct Run {
    pub id: i64,
    pub status: String,
    #[serde(default, deserialize_with = "maybe_moment")]
    pub created_at: Option<i64>,
    pub duration_sec: Option<f64>,
    pub metrics: Option<Value>,
    pub error_message: Option<String>,
}

impl Run {
    pub fn under_way(&self) -> bool {
        matches!(self.status.as_str(), "queued" | "running")
    }
}

fn maybe_moment<'de, D: Deserializer<'de>>(stamp: D) -> Result<Option<i64>, D::Error> {
    Ok(Option::<String>::deserialize(stamp)?.and_then(|stamp| activity::moment(&stamp)))
}

/// `words` as they are written in an address.
pub fn quoted(words: &str) -> String {
    let mut out = String::with_capacity(words.len());
    for byte in words.bytes() {
        match byte {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => {
                out.push(byte.into());
            }
            _ => out += &format!("%{byte:02X}"),
        }
    }
    out
}

/// What a building took and gave, hour by hour in kW or day by day in kWh. All of them are as
/// long.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Series {
    pub demand: Vec<f64>,
    pub solar: Vec<f64>,
    pub from_grid: Vec<f64>,
    /// Below zero.
    pub to_grid: Vec<f64>,
    /// The kWh in the battery at each hour. Days have none.
    pub charge: Vec<f64>,
}

/// What came of an experiment. It has no hours when only the totals were kept.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Results {
    pub hours: Series,
    pub days: Series,
    /// The demand in kWh that nothing supplied.
    pub unmet: f64,
    /// The solar energy in kWh that was neither used nor given to the grid.
    pub cut: f64,
}

#[derive(Deserialize)]
struct Hour {
    pv_kw: f64,
    battery_charge_kw: f64,
    battery_discharge_kw: f64,
    grid_import_kw: f64,
    grid_export_kw: f64,
    battery_soc: f64,
}

#[derive(Deserialize)]
struct Forecast {
    #[serde(default)]
    demand: Vec<f64>,
    /// What the panels could give.
    pv_p50_kwh_total: Option<f64>,
}

#[derive(Deserialize)]
struct Detail {
    dispatch: Option<Vec<Hour>>,
    forecast_data: Option<Forecast>,
}

impl Results {
    /// Without the hours, what the grid limit held back is not known either.
    pub fn has_hours(&self) -> bool {
        !self.hours.demand.is_empty()
    }
}

impl From<Detail> for Results {
    fn from(detail: Detail) -> Results {
        let hours = detail.dispatch.unwrap_or_default();
        let (demand, panels) =
            detail.forecast_data.map(|f| (f.demand, f.pv_p50_kwh_total)).unwrap_or_default();
        if hours.len() != demand.len() {
            return Results::default();
        }
        let of = |what: fn(&Hour) -> f64| hours.iter().map(what).collect::<Vec<f64>>();
        let supply = of(|h| {
            h.pv_kw + h.grid_import_kw - h.grid_export_kw + h.battery_discharge_kw
                - h.battery_charge_kw
        });
        let unmet = demand.iter().zip(&supply).map(|(need, has)| (need - has).max(0.0)).sum();
        let used: f64 = hours.iter().map(|h| h.pv_kw).sum();
        let cut = panels.map_or(0.0, |all| (all - used).max(0.0));
        let hours = Series {
            solar: of(|h| h.pv_kw),
            from_grid: of(|h| h.grid_import_kw),
            to_grid: of(|h| -h.grid_export_kw),
            charge: of(|h| h.battery_soc),
            demand,
        };
        let days = |of: &[f64]| of.chunks(24).map(|day| day.iter().sum()).collect();
        let days = Series {
            demand: days(&hours.demand),
            solar: days(&hours.solar),
            from_grid: days(&hours.from_grid),
            to_grid: days(&hours.to_grid),
            charge: Vec::new(),
        };
        Results { hours, days, unmet, cut }
    }
}

/// What an environment's diagram and map are made from.
pub struct Opened {
    pub environment: Environment,
    pub buildings: Vec<Building>,
    pub assets: Vec<Asset>,
    pub communities: Vec<Community>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum SaveError {
    /// The diagram was changed elsewhere since it was read here.
    Changed,
    Api(ApiError),
}

impl From<ApiError> for SaveError {
    fn from(e: ApiError) -> SaveError {
        SaveError::Api(e)
    }
}

/// The backend at one address, for one person once they are signed in.
#[derive(Clone)]
pub struct Api {
    base: String,
    token: Option<String>,
    agent: ureq::Agent,
}

/// The reason in an error answer of FastAPI: a sentence, or the list of the fields that are wrong.
fn reason(body: &str, status: StatusCode) -> String {
    let detail = serde_json::from_str::<Value>(body).map(|v| v["detail"].clone());
    match detail {
        Ok(Value::String(words)) if !words.trim().is_empty() => words,
        Ok(Value::Array(list)) => {
            let words: Vec<&str> = list.iter().filter_map(|e| e["msg"].as_str()).collect();
            words.join(". ")
        }
        // A dataset is not deleted while something uses it.
        Ok(detail) if detail["references"].is_array() => used(&detail["references"]),
        _ => format!("The server answered with an error ({}).", status.as_u16()),
    }
}

/// What uses a thing, the first ones by their name.
fn used(references: &Value) -> String {
    const NAMED: usize = 3;
    let all = references.as_array().map_or(&[][..], Vec::as_slice);
    let name = |one: &Value| match one["name"].as_str() {
        Some(name) => name.to_string(),
        None => {
            let kind = one["entity_type"].as_str().unwrap_or_default().replace('_', " ");
            format!("{kind} {}", one["entity_id"])
        }
    };
    let mut names: Vec<String> = all.iter().take(NAMED).map(name).collect();
    if all.len() > NAMED {
        names.push(format!("{} more", all.len() - NAMED));
    }
    let last = names.pop().unwrap_or_default();
    let names = if names.is_empty() { last } else { format!("{} and {last}", names.join(", ")) };
    format!("It is used by {names}.")
}

fn read<T: DeserializeOwned>(answer: &str) -> Result<T, ApiError> {
    serde_json::from_str(answer)
        .map_err(|e| ApiError::Refused(format!("The server's answer can't be read: {e}.")))
}

/// Whether the server may have made what it was asked for, or can not have.
fn not_heard(made: bool, why: ureq::Error) -> ApiError {
    use ureq::{Error, Timeout};
    match why {
        _ if !made => ApiError::Unreachable,
        Error::HostNotFound
        | Error::ConnectionFailed
        | Error::Timeout(Timeout::Resolve | Timeout::Connect) => ApiError::Unreachable,
        Error::Io(why) if why.kind() == std::io::ErrorKind::ConnectionRefused => {
            ApiError::Unreachable
        }
        _ => ApiError::NoAnswer,
    }
}

/// What the backend answers, of which the words are still on their way.
struct Answer {
    /// See [`not_heard`].
    made: bool,
    answer: Response<Body>,
}

impl Answer {
    fn text(mut self) -> Result<String, ApiError> {
        self.answer.body_mut().read_to_string().map_err(|why| not_heard(self.made, why))
    }
}

impl Api {
    pub fn new(base: &str) -> Api {
        let config = ureq::Agent::config_builder()
            .timeout_global(Some(PATIENCE))
            .http_status_as_error(false)
            .build();
        Api {
            base: format!("{}/api/v1", base.trim_end_matches('/')),
            token: None,
            agent: config.into(),
        }
    }

    pub fn with_token(mut self, token: impl Into<String>) -> Api {
        self.token = Some(token.into());
        self
    }

    /// The text of the answer.
    fn ask(&self, method: Method, path: &str, body: Option<&Value>) -> Result<String, ApiError> {
        self.ask_within(PATIENCE, method, path, body)
    }

    fn ask_within(
        &self,
        patience: Duration,
        method: Method,
        path: &str,
        body: Option<&Value>,
    ) -> Result<String, ApiError> {
        let body = body.map(Value::to_string).unwrap_or_default();
        self.send(patience, method, path, "application/json", body.as_bytes())?.text()
    }

    /// Sends `body`, which is of this `kind`, and returns what is answered when that is no
    /// refusal.
    fn send(
        &self,
        patience: Duration,
        method: Method,
        path: &str,
        kind: &str,
        body: &[u8],
    ) -> Result<Answer, ApiError> {
        // All that is posted makes something, but for the sign-in.
        let made = method == Method::POST && path != "/auth/login";
        let mut request = Request::builder()
            .method(method)
            .uri(format!("{}{path}", self.base))
            .header("content-type", kind);
        if let Some(token) = &self.token {
            request = request.header("authorization", format!("Bearer {token}"));
        }
        let request = request.body(body).map_err(|e| ApiError::Refused(e.to_string()))?;
        let request = self.agent.configure_request(request).timeout_global(Some(patience)).build();
        let answer = self.agent.run(request).map_err(|why| not_heard(made, why))?;
        let status = answer.status();
        let answer = Answer { made, answer };
        if status == StatusCode::UNAUTHORIZED {
            return Err(ApiError::SignedOut);
        }
        if !status.is_success() {
            return Err(ApiError::Refused(reason(&answer.text()?, status)));
        }
        Ok(answer)
    }

    /// Deletes `what`. One that is gone already is deleted: in the web app, or when the answer to
    /// it was lost. The backend says so in these words; another 404 is not of the thing itself.
    fn remove(&self, what: &str, path: &str) -> Result<(), ApiError> {
        match self.ask(Method::DELETE, path, None) {
            Err(ApiError::Refused(why)) if why == format!("{what} not found") => Ok(()),
            answer => answer.map(drop),
        }
    }

    fn call<T: DeserializeOwned>(
        &self,
        method: Method,
        path: &str,
        body: Option<&Value>,
    ) -> Result<T, ApiError> {
        read(&self.ask(method, path, body)?)
    }

    /// Everything in the list at `path`.
    fn all<T: DeserializeOwned>(&self, path: &str) -> Result<Vec<T>, ApiError> {
        let mut out = Vec::new();
        loop {
            let page = format!("{path}?skip={}&limit={PAGE}", out.len());
            let part: Vec<T> = self.call(Method::GET, &page, None)?;
            let last = part.len() < PAGE;
            out.extend(part);
            if last {
                return Ok(out);
            }
        }
    }

    /// The token of a session for this person.
    pub fn sign_in(&self, email: &str, password: &str) -> Result<String, ApiError> {
        #[derive(Deserialize)]
        struct Token {
            access_token: String,
        }
        let body = json!({ "email": email, "password": password });
        let token: Token = self.call(Method::POST, "/auth/login", Some(&body))?;
        Ok(token.access_token)
    }

    /// Makes an account. The answer is its email as the backend writes it, and the token of its
    /// first session.
    pub fn register(&self, who: &NewAccount) -> Result<(String, String), ApiError> {
        #[derive(Deserialize)]
        struct Account {
            email: String,
            access_token: String,
        }
        let body = json!({ "name": who.name, "email": who.email, "password": who.password });
        let made: Account = self.call(Method::POST, "/auth/register", Some(&body))?;
        Ok((made.email, made.access_token))
    }

    pub fn environments(&self) -> Result<Vec<Environment>, ApiError> {
        self.all("/environments")
    }

    fn environment(&self, id: i64) -> Result<Environment, ApiError> {
        self.call(Method::GET, &format!("/environments/{id}"), None)
    }

    pub fn add_environment(&self, environment: &Value) -> Result<Environment, ApiError> {
        self.call(Method::POST, "/environments", Some(environment))
    }

    /// Another environment with the site and the inputs of this one, without its results.
    pub fn copy_environment(&self, id: i64, name: &str) -> Result<Environment, ApiError> {
        let body = json!({ "name": name });
        let path = format!("/environments/{id}/copy");
        read(&self.ask_within(PATIENCE_FOR_FILES, Method::POST, &path, Some(&body))?)
    }

    /// Changes what `changes` names, and nothing else.
    pub fn change_environment(&self, id: i64, changes: &Value) -> Result<(), ApiError> {
        self.ask(Method::PATCH, &format!("/environments/{id}"), Some(changes)).map(drop)
    }

    /// Deletes an environment with all there is in it.
    pub fn remove_environment(&self, id: i64) -> Result<(), ApiError> {
        self.remove("Environment", &format!("/environments/{id}"))
    }

    pub fn open(&self, id: i64) -> Result<Opened, ApiError> {
        Ok(Opened {
            environment: self.environment(id)?,
            buildings: self.all(&format!("/environments/{id}/buildings"))?,
            assets: self.all(&format!("/environments/{id}/assets"))?,
            communities: self.communities(id)?,
        })
    }

    pub fn communities(&self, environment: i64) -> Result<Vec<Community>, ApiError> {
        // This list has no pages.
        self.call(Method::GET, &format!("/environments/{environment}/lecs"), None)
    }

    /// Gives a building its place on the map.
    pub fn place_building(&self, id: i64, [lon, lat]: LonLat) -> Result<Building, ApiError> {
        let at = json!({ "latitude": lat, "longitude": lon });
        self.call(Method::PATCH, &format!("/buildings/{id}"), Some(&at))
    }

    /// Adds a building to an environment. Of what it is only its place is known: the rest is
    /// what the web app starts one with.
    pub fn add_building(
        &self,
        environment: i64,
        name: &str,
        [lon, lat]: LonLat,
    ) -> Result<Building, ApiError> {
        let building = json!({ "name": name, "building_type": "RESIDENTIAL",
            "floor_area_m2": 100, "latitude": lat, "longitude": lon });
        let path = format!("/environments/{environment}/buildings");
        self.call(Method::POST, &path, Some(&building))
    }

    /// Changes what a building is. What `changes` does not name stays as it is.
    pub fn change_building(&self, id: i64, changes: Map<String, Value>) -> Result<(), ApiError> {
        let path = format!("/buildings/{id}");
        self.ask(Method::PATCH, &path, Some(&changes.into())).map(drop)
    }

    /// Deletes a building with its experiments and its profiles.
    pub fn remove_building(&self, id: i64) -> Result<(), ApiError> {
        self.remove("Building", &format!("/buildings/{id}"))
    }

    /// Makes a community, or changes `known`, and then puts the buildings `joins` in it one by one
    /// and `leaves` out. Those that somebody else put in or out stay so. Returns the community as
    /// far as it came, and why it came no further.
    pub fn set_community(
        &self,
        environment: i64,
        known: Option<i64>,
        community: &Value,
        joins: &[i64],
        leaves: &[i64],
    ) -> (Option<Community>, Result<(), ApiError>) {
        let first = match known {
            Some(id) => self.call(Method::PATCH, &format!("/lecs/{id}"), Some(community)),
            None => {
                let path = format!("/environments/{environment}/lecs");
                self.call(Method::POST, &path, Some(community))
            }
        };
        let mut now: Community = match first {
            Ok(made) => made,
            Err(why) => return (None, Err(why)),
        };
        let done = self.fill_community(&mut now, joins, leaves);
        (Some(now), done)
    }

    fn fill_community(
        &self,
        now: &mut Community,
        joins: &[i64],
        leaves: &[i64],
    ) -> Result<(), ApiError> {
        let path = format!("/lecs/{}/buildings", now.id);
        let had = now.building_ids.clone();
        for building in joins.iter().filter(|id| !had.contains(id)) {
            *now = self.call(Method::POST, &path, Some(&json!({ "building_id": building })))?;
        }
        for building in leaves.iter().filter(|id| had.contains(id)) {
            *now = self.call(Method::DELETE, &format!("{path}/{building}"), None)?;
        }
        Ok(())
    }

    /// Deletes a community. Its buildings stay.
    pub fn remove_community(&self, id: i64) -> Result<(), ApiError> {
        self.remove("LEC", &format!("/lecs/{id}"))
    }

    /// The street address of a building; empty when it has none.
    pub fn address(&self, building: i64) -> Result<String, ApiError> {
        let path = format!("/buildings/{building}/parameters");
        let all: Value = self.call(Method::GET, &path, None)?;
        Ok(all["parameters"]["identity.address"].as_str().unwrap_or_default().into())
    }

    /// Keeps the street address of a building. Its other parameters stay as they are.
    pub fn set_address(&self, building: i64, address: &str) -> Result<(), ApiError> {
        let body = json!({ "parameters": { "identity.address": address } });
        let path = format!("/buildings/{building}/parameters");
        self.ask(Method::PUT, &path, Some(&body)).map(drop)
    }

    pub fn profiles(&self, building: i64) -> Result<Vec<Profile>, ApiError> {
        self.call(Method::GET, &format!("/buildings/{building}/profiles"), None)
    }

    pub fn set_profile(
        &self,
        building: i64,
        kind: ProfileKind,
        from: &Source,
    ) -> Result<Profile, ApiError> {
        let (of, form) = match from {
            Source::File(file) => form_of(file, &[])?,
            Source::Dataset(id) => {
                let file = self.download(*id)?;
                form(&[], "dataset.csv", file.len(), &*file).expect("memory can be read")
            }
        };
        let path = format!("/buildings/{building}/profiles/{}", kind.word());
        read(&self.send(PATIENCE_FOR_FILES, Method::POST, &path, &of, &form)?.text()?)
    }

    pub fn add_asset(&self, environment: i64, asset: &Value) -> Result<Asset, ApiError> {
        self.call(Method::POST, &format!("/environments/{environment}/assets"), Some(asset))
    }

    pub fn change_asset(&self, id: i64, changes: Map<String, Value>) -> Result<(), ApiError> {
        self.ask(Method::PATCH, &format!("/assets/{id}"), Some(&changes.into())).map(drop)
    }

    pub fn remove_asset(&self, id: i64) -> Result<(), ApiError> {
        self.remove("Asset", &format!("/assets/{id}"))
    }

    /// The experiments of an environment, the newest first. This list has no pages.
    pub fn experiments(&self, environment: i64) -> Result<Vec<Experiment>, ApiError> {
        self.call(Method::GET, &format!("/environments/{environment}/simulations"), None)
    }

    /// Starts an experiment and returns its id. It is done later.
    pub fn run_experiment(&self, environment: i64, experiment: &Value) -> Result<i64, ApiError> {
        #[derive(Deserialize)]
        struct Started {
            id: i64,
        }
        let path = format!("/environments/{environment}/simulations");
        self.call(Method::POST, &path, Some(experiment)).map(|s: Started| s.id)
    }

    /// The changes that `query` asks for, the newest first.
    pub fn activity(&self, query: &str) -> Result<Changes, ApiError> {
        self.call(Method::GET, &format!("/activity?{query}"), None)
    }

    pub fn datasets(&self) -> Result<Vec<Dataset>, ApiError> {
        self.call(Method::GET, "/datasets", None)
    }

    pub fn preview(&self, dataset: i64) -> Result<Preview, ApiError> {
        #[derive(Deserialize)]
        struct Answer {
            columns: Vec<String>,
            rows: Vec<HashMap<String, String>>,
        }
        let path = format!("/datasets/{dataset}/preview?rows=50");
        let Answer { columns, rows } = self.call(Method::GET, &path, None)?;
        let values = |row: &HashMap<String, String>| {
            columns.iter().map(|name| row.get(name).cloned().unwrap_or_default()).collect()
        };
        let rows = rows.iter().map(values).collect();
        Ok(Preview { columns, rows })
    }

    pub fn add_dataset(&self, new: &NewDataset) -> Result<Dataset, ApiError> {
        let words =
            [("name", &*new.name), ("category", new.category), ("description", &new.description)];
        let (kind, form) = form_of(&new.file, &words)?;
        read(&self.send(PATIENCE_FOR_FILES, Method::POST, "/datasets", &kind, &form)?.text()?)
    }

    /// The file of a dataset.
    pub fn download(&self, dataset: i64) -> Result<Vec<u8>, ApiError> {
        let path = format!("/datasets/{dataset}/download");
        let mut got = self.send(PATIENCE_FOR_FILES, Method::GET, &path, "application/json", &[])?;
        // ureq reads no more than 10 MB when it is not told.
        got.answer.body_mut().with_config().limit(u64::MAX).read_to_vec().map_err(|_| {
            ApiError::Refused("The connection was lost before all of the file was here.".into())
        })
    }

    /// Refused while something uses it.
    pub fn remove_dataset(&self, id: i64) -> Result<(), ApiError> {
        self.remove("Dataset", &format!("/datasets/{id}"))
    }

    pub fn schedules(&self) -> Result<Vec<Schedule>, ApiError> {
        self.call(Method::GET, "/schedules", None)
    }

    /// Pauses a schedule, or lets it run again. The answer is without its runs.
    pub fn enable_schedule(&self, id: i64, on: bool) -> Result<Schedule, ApiError> {
        self.call(Method::PATCH, &format!("/schedules/{id}"), Some(&json!({ "enabled": on })))
    }

    /// Makes one run of a schedule now, which waits for a worker. Refused while one of it is under
    /// way.
    pub fn run_schedule(&self, id: i64) -> Result<Run, ApiError> {
        #[derive(Deserialize)]
        struct Job {
            target_id: i64,
            #[serde(default, deserialize_with = "maybe_moment")]
            created_at: Option<i64>,
        }
        let job: Job = self.call(Method::POST, &format!("/schedules/{id}/trigger"), None)?;
        let (id, created_at) = (job.target_id, job.created_at);
        let status = "queued".into();
        Ok(Run { id, status, created_at, duration_sec: None, metrics: None, error_message: None })
    }

    /// Deletes a schedule. Its runs stay.
    pub fn remove_schedule(&self, id: i64) -> Result<(), ApiError> {
        self.remove("Schedule", &format!("/schedules/{id}"))
    }

    pub fn remove_experiment(&self, id: i64) -> Result<(), ApiError> {
        self.remove("Simulation", &format!("/simulations/{id}"))
    }

    pub fn results(&self, experiment: i64) -> Result<Results, ApiError> {
        let path = format!("/simulations/{experiment}/detail");
        self.call(Method::GET, &path, None).map(Detail::into)
    }

    /// Replaces the diagram of environment `id` by `next`, and tells whether each building of
    /// `connections` is on the network. The rest of the metadata is read first and sent back as
    /// it is, for the backend replaces all of it. `known` is the diagram as this app last saw
    /// it: when the backend has another, nothing is written. `None` writes whatever is there.
    /// Returns what is kept now.
    pub fn save(
        &self,
        id: i64,
        known: Option<&Value>,
        next: &Value,
        connections: &[(i64, bool)],
    ) -> Result<Value, SaveError> {
        let current = self.environment(id)?;
        if known.is_some_and(|k| k != current.canvas().unwrap_or(&Value::Null)) {
            return Err(SaveError::Changed);
        }
        let mut metadata = current.metadata.filter(Value::is_object).unwrap_or_else(|| json!({}));
        metadata["grid_canvas_state"] = next.clone();
        for (building, on) in connections {
            let on = json!({ "connected_to_network": on });
            let path = format!("/buildings/{building}");
            self.call::<Value>(Method::PATCH, &path, Some(&on))?;
        }
        let saved: Environment = self.call(
            Method::PATCH,
            &format!("/environments/{id}"),
            Some(&json!({ "metadata": metadata })),
        )?;
        Ok(saved.canvas().cloned().unwrap_or(Value::Null))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_error_says_what_the_backend_said() {
        let say = |body: &str| reason(body, StatusCode::UNPROCESSABLE_ENTITY);
        assert_eq!(say(r#"{"detail":"Not yours"}"#), "Not yours");
        assert_eq!(say(r#"{"detail":[{"msg":"Too long"},{"msg":"No"}]}"#), "Too long. No");
        assert_eq!(say("<html>"), "The server answered with an error (422).");
    }

    #[test]
    fn only_a_change_that_was_refused_is_said_not_to_be_made() {
        let say = |why: ApiError| why.title("It isn't saved");
        assert_eq!(say(ApiError::Refused("No.".into())), "It isn't saved");
        for why in [ApiError::Unreachable, ApiError::NoAnswer] {
            assert_eq!(say(why), "The change was not confirmed");
        }
    }

    #[test]
    fn what_the_grid_limit_held_back_is_counted() {
        let hour = |pv: f64, charge: f64, discharge: f64, import: f64, export: f64| {
            json!({ "hour": 0, "pv_kw": pv, "battery_charge_kw": charge,
                "battery_discharge_kw": discharge, "grid_import_kw": import,
                "grid_export_kw": export, "battery_soc": 5.0 })
        };
        let detail = json!({
            "dispatch": [hour(0.0, 0.0, 2.0, 10.0, 0.0), hour(9.0, 1.0, 0.0, 0.0, 3.0)],
            "forecast_data": { "demand": [15.0, 5.0], "pv_p50_kwh_total": 11.0 } });
        let results: Results = serde_json::from_value::<Detail>(detail).unwrap().into();
        assert_eq!((results.unmet, results.cut), (3.0, 2.0));
        assert_eq!(results.hours.to_grid, [0.0, -3.0]);
        assert_eq!((results.days.demand, results.days.from_grid), (vec![20.0], vec![10.0]));

        let old = json!({ "dispatch": null, "forecast_data": null });
        let old: Results = serde_json::from_value::<Detail>(old).unwrap().into();
        assert_eq!(old, Results::default());
    }
}
