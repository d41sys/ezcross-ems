//! The app as a person uses it, against a backend that is a few lines of this file.

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use weft::prelude::*;
use weft::{FileChoice, PanelKind};
use weft_kit::NumberEvent;

use crate::api::{Community, Status};
use crate::app::{App, Editor, Entry, Leave, Listing, Loaded, NOT_SURE, Save, Screen, TAKEN, Tab};
use crate::details::{Address, Field, KINDS};
use crate::experiments::Subject;
use crate::manage::{Target, Task};
use crate::places::Geocoder;
use crate::profiles::{PANEL, ProfileKind, Source};

/// The app's backend, and the geocoder.
struct Backend {
    /// The name and the status of the environment, while it is there.
    about: Option<Value>,
    metadata: Value,
    buildings: Vec<Value>,
    assets: Vec<Value>,
    /// The street address that each building was given.
    addresses: Vec<(i64, String)>,
    /// The profiles of every building.
    profiles: Vec<Value>,
    /// The status of every answer, when they are all refusals.
    refuses: Option<u16>,
    /// It does what it is asked next, and does not answer.
    silent: bool,
    /// A copy is not made while this is on.
    holds_copies: bool,
    /// What has this in its method and path is done, and not answered while this is so.
    holds: Option<&'static str>,
    /// The next answer stops halfway.
    breaks: bool,
    /// How many answers were held.
    held: usize,
    /// How often it refused.
    refused: usize,
    writes: usize,
    communities: Vec<Value>,
    /// The building that no community may have.
    barred: Option<i64>,
    experiments: Vec<Value>,
    /// How often the experiments were asked for.
    lists: usize,
    changes: Vec<Value>,
    /// What was asked of the activity log.
    asked: Vec<String>,
    datasets: Vec<Value>,
    /// The form that a dataset was made with.
    form: String,
    /// What uses every dataset.
    uses: Vec<Value>,
    /// The emails that have an account.
    accounts: Vec<String>,
    schedules: Vec<Value>,
}

type Shared = Arc<Mutex<Backend>>;

fn answer(b: &mut Backend, method: &str, path: &str, body: &Value) -> (u16, Value) {
    let about = b.about.clone().unwrap_or_default();
    let environment = |metadata: &Value| {
        json!({ "id": about["id"].as_i64().unwrap_or(7), "name": about["name"], "environment_type": "LEC",
                "status": about["status"], "country": "NL",
                "updated_at": "2026-12-05T10:00:00", "metadata": metadata })
    };
    if path == "/api/v1/auth/register" {
        let email = body["email"].as_str().unwrap().to_lowercase();
        if b.accounts.contains(&email) {
            return (409, json!({ "detail": "Email already registered" }));
        }
        b.accounts.push(email.clone());
        b.about = None;
        return (201, json!({ "id": 2, "email": email, "access_token": "t" }));
    }
    if path == "/api/v1/auth/login" {
        return match body["password"].as_str() {
            Some("demo1234") => (200, json!({ "access_token": "t", "token_type": "bearer" })),
            _ => (401, json!({ "detail": "Invalid" })),
        };
    }
    if let Some(status) = b.refuses {
        b.refused += 1;
        return (status, json!({ "detail": "Not now." }));
    }
    let (path, query) = path.split_once('?').unwrap_or((path, ""));
    if path == "/api/v1/activity" {
        b.asked.push(query.into());
        let skip = query.strip_prefix("skip=").unwrap().split('&').next().unwrap();
        let page: Vec<_> = b.changes.iter().skip(skip.parse().unwrap()).take(25).collect();
        return (200, json!({ "items": page, "total": b.changes.len() }));
    }
    if let Some(rest) = path.strip_prefix("/api/v1/datasets") {
        return dataset(b, method, rest, body);
    }
    if let Some(rest) = path.strip_prefix("/api/v1/schedules") {
        return schedule(b, method, rest, body);
    }
    // The copy has the site of the original.
    let path = &path.replace("/environments/8", "/environments/7");
    let building =
        |rest: &str| path.strip_prefix("/api/v1/buildings/")?.strip_suffix(rest)?.parse().ok();
    if let ("PATCH", Some(id)) = (method, building("")) {
        let id: i64 = id;
        let found = b.buildings.iter_mut().find(|b| b["id"] == id).unwrap();
        found.as_object_mut().unwrap().extend(body.as_object().unwrap().clone());
        return (200, found.clone());
    }
    if let ("DELETE", Some(id)) = (method, building("")) {
        let Some(at) = b.buildings.iter().position(|b| b["id"] == id) else {
            return (404, json!({ "detail": "Building not found" }));
        };
        b.buildings.remove(at);
        return (204, Value::Null);
    }
    if let ("GET", Some(_)) = (method, building("/profiles")) {
        return (200, b.profiles.clone().into());
    }
    for kind in ["demand", "pv"] {
        if let ("POST", Some(_)) = (method, building(&format!("/profiles/{kind}"))) {
            b.form = body.as_str().unwrap().into();
            if b.form.contains("short") {
                return (422, json!({ "detail": "Expected 8,760 hours, found 2." }));
            }
            let made = json!({ "kind": kind, "year": 2025, "row_count": 8760 });
            b.profiles.retain(|p| p != &made);
            b.profiles.push(made.clone());
            return (201, made);
        }
    }
    if let ("PUT", Some(id)) = (method, building("/parameters")) {
        let address = body["parameters"]["identity.address"].as_str().unwrap();
        b.addresses.push((id, address.into()));
        return (200, body.clone());
    }
    if let ("GET", Some(id)) = (method, building("/parameters")) {
        let known = b.addresses.iter().rev().find(|(of, _)| *of == id);
        let all = known.map_or(json!({}), |(_, a)| json!({ "identity.address": a }));
        return (200, json!({ "parameters": all }));
    }
    let asset = path.strip_prefix("/api/v1/assets/").and_then(|id| id.parse::<i64>().ok());
    if let Some(at) = asset.and_then(|id| b.assets.iter().position(|a| a["id"] == id)) {
        if method == "DELETE" {
            b.assets.remove(at);
            return (204, Value::Null);
        }
        b.assets[at].as_object_mut().unwrap().extend(body.as_object().unwrap().clone());
        return (200, b.assets[at].clone());
    }
    if let Some(rest) = path.strip_prefix("/api/v1/lecs/") {
        return community(b, method, rest, body);
    }
    match (method, path.as_str()) {
        ("GET", "/api/v1/environments") => {
            (200, b.about.iter().map(|_| environment(&b.metadata)).collect())
        }
        ("POST", "/api/v1/environments") => {
            assert_eq!(body["description"], Value::Null, "an empty one is none");
            b.about = Some(json!({ "name": body["name"], "status": "DRAFT" }));
            (b.metadata, b.buildings) = (Value::Null, Vec::new());
            let made = json!({ "id": 7, "name": body["name"], "environment_type": "LEC",
                "status": "DRAFT", "country": "NL", "updated_at": "2026-12-05T10:00:00" });
            (201, made)
        }
        ("POST", "/api/v1/environments/7/copy") => {
            b.about = Some(json!({ "id": 8, "name": body["name"], "status": "DRAFT" }));
            let made = json!({ "id": 8, "name": body["name"], "environment_type": "LEC",
                "status": "DRAFT", "country": "NL", "updated_at": "2026-12-05T10:00:00" });
            (201, made)
        }
        ("DELETE", "/api/v1/environments/7") => {
            b.about = None;
            (204, Value::Null)
        }
        ("GET", "/api/v1/environments/7") => (200, environment(&b.metadata)),
        ("PATCH", "/api/v1/environments/7") => {
            if let Some(metadata) = body.get("metadata") {
                b.metadata = metadata.clone();
                b.writes += 1;
            } else {
                let about = b.about.as_mut().unwrap().as_object_mut().unwrap();
                about.extend(body.as_object().unwrap().clone());
            }
            (200, environment(&b.metadata))
        }
        ("GET", "/api/v1/environments/7/buildings") => (200, b.buildings.clone().into()),
        ("POST", "/api/v1/environments/7/buildings") => {
            let mut building = body.clone();
            building["id"] = (b.buildings.len() + 1).into();
            building["connected_to_network"] = false.into();
            b.buildings.push(building.clone());
            (200, building)
        }
        ("GET", "/reverse") => {
            (200, json!({ "address": { "road": "Dommelstraat", "house_number": "12" } }))
        }
        ("GET", "/search") => (
            200,
            json!([{ "display_name": "House of Arts, Eindhoven", "lat": "51.4", "lon": "5.4" }]),
        ),
        ("GET", "/api/v1/environments/7/assets") => (200, b.assets.clone().into()),
        ("POST", "/api/v1/environments/7/assets") => {
            let mut asset = body.clone();
            asset["id"] = (b.assets.len() + 1).into();
            b.assets.push(asset.clone());
            (201, asset)
        }
        ("GET", "/api/v1/environments/7/lecs") => (200, b.communities.clone().into()),
        ("POST", "/api/v1/environments/7/lecs") => {
            let mut community = body.clone();
            community["id"] = (b.communities.len() + 1).into();
            community["building_ids"] = json!([]);
            b.communities.push(community.clone());
            (201, community)
        }
        ("GET", "/api/v1/environments/7/simulations") => {
            b.lists += 1;
            let all: Vec<Value> = b.experiments.iter().rev().cloned().collect();
            // Each one goes on a step between two questions.
            for one in &mut b.experiments {
                let next = match one["status"].as_str().unwrap() {
                    "PENDING" => "RUNNING",
                    "RUNNING" if one["name"] == "Bad" => "FAILED",
                    "RUNNING" => "COMPLETED",
                    _ => continue,
                };
                one["status"] = next.into();
                if next == "FAILED" {
                    one["error_message"] = "No tariff.".into();
                }
            }
            (200, all.into())
        }
        ("POST", "/api/v1/environments/7/simulations") => {
            let mut one = body.clone();
            one["id"] = (b.experiments.len() + 1).into();
            one["status"] = "PENDING".into();
            one["created_at"] = "2026-12-05T10:00:00".into();
            b.experiments.push(one.clone());
            (201, one)
        }
        ("DELETE", p) if p.starts_with("/api/v1/simulations/") => {
            let at = b.experiments.iter().position(|one| p.ends_with(&format!("/{}", one["id"])));
            match at {
                Some(at) if b.experiments[at]["name"] == "Kept" => {
                    (409, json!({ "detail": "It is used." }))
                }
                Some(at) => (204, b.experiments.remove(at)),
                None => (404, json!({ "detail": "Simulation not found" })),
            }
        }
        ("GET", p) if p.starts_with("/api/v1/simulations/") => {
            let one =
                b.experiments.iter().find(|one| p.ends_with(&format!("/{}/detail", one["id"])));
            let one = one.cloned().unwrap_or_default();
            (
                200,
                json!({ "id": 1, "dispatch": one["dispatch"], "forecast_data": one["forecast_data"] }),
            )
        }
        _ => (404, json!({ "detail": format!("no {method} {path}") })),
    }
}

/// What is asked of the datasets: all of them, or `/3`, `/3/preview` and `/3/download`.
fn dataset(b: &mut Backend, method: &str, rest: &str, body: &Value) -> (u16, Value) {
    let Some(id) = rest.split('/').nth(1).and_then(|id| id.parse::<i64>().ok()) else {
        if method == "POST" {
            b.form = body.as_str().unwrap().into();
            b.datasets.push(file(9, "made.csv"));
            return (201, file(9, "made.csv"));
        }
        return (200, b.datasets.clone().into());
    };
    let Some(at) = b.datasets.iter().position(|d| d["id"] == id) else {
        return (404, json!({ "detail": "Dataset not found" }));
    };
    match method {
        "DELETE" if !b.uses.is_empty() => {
            (409, json!({ "detail": { "message": "Pass force=true", "references": b.uses } }))
        }
        "DELETE" => {
            b.datasets.remove(at);
            (204, Value::Null)
        }
        _ if rest.ends_with("/download") => (200, "time,kW\n00:00,2.5\n".into()),
        _ if b.datasets[at]["name"] == "no-header.csv" => {
            (200, json!({ "columns": [], "rows": [{}] }))
        }
        _ => (
            200,
            json!({ "id": id, "name": "x", "total_rows": 1, "columns": ["time", "kW"],
                "rows": [{ "kW": format!("{id}.5"), "time": "00:00" }] }),
        ),
    }
}

/// What is asked of the schedules: all of them, or `/3`.
fn schedule(b: &mut Backend, method: &str, rest: &str, body: &Value) -> (u16, Value) {
    let (rest, now) = match rest.strip_suffix("/trigger") {
        Some(rest) => (rest, true),
        None => (rest, false),
    };
    let Some(id) = rest.strip_prefix('/').and_then(|id| id.parse::<i64>().ok()) else {
        return (200, b.schedules.clone().into());
    };
    let Some(at) = b.schedules.iter().position(|d| d["id"] == id) else {
        return (404, json!({ "detail": "Schedule not found" }));
    };
    if now {
        let runs = b.schedules[at]["recent_runs"].as_array_mut().unwrap();
        if runs.iter().any(|run| run["status"] == "queued") {
            return (409, json!({ "detail": "A run of this schedule is still under way." }));
        }
        let id = 100 + runs.len();
        runs.insert(
            0,
            json!({ "id": id, "status": "queued", "created_at": "", "duration_sec": null,
            "metrics": null, "error_message": null }),
        );
        return (201, json!({ "job_id": "j", "target_id": id, "created_at": "" }));
    }
    if method == "DELETE" {
        b.schedules.remove(at);
        return (204, Value::Null);
    }
    b.schedules[at]["enabled"] = body["enabled"].clone();
    let mut now = b.schedules[at].clone();
    now["recent_runs"] = json!([]);
    (200, now)
}

/// What is asked of one community: `3`, `3/buildings` or `3/buildings/1`.
fn community(b: &mut Backend, method: &str, rest: &str, body: &Value) -> (u16, Value) {
    let mut ids = rest.split('/').filter_map(|part| part.parse::<i64>().ok());
    let (id, building) = (ids.next().unwrap(), ids.next());
    let at = b.communities.iter().position(|c| c["id"] == id).unwrap();
    let no_building = || (404, json!({ "detail": "Building not found" }));
    let out = |c: &mut Value, id: i64| {
        c["building_ids"].as_array_mut().unwrap().retain(|of| *of != id);
    };
    match (method, building) {
        ("PATCH", _) => {
            b.communities[at].as_object_mut().unwrap().extend(body.as_object().unwrap().clone());
        }
        ("POST", _) => {
            let building = body["building_id"].as_i64().unwrap();
            if b.barred == Some(building) {
                return no_building();
            }
            b.communities.iter_mut().for_each(|c| out(c, building));
            b.communities[at]["building_ids"].as_array_mut().unwrap().push(building.into());
        }
        (_, Some(building)) if b.barred == Some(building) => return no_building(),
        (_, Some(building)) => out(&mut b.communities[at], building),
        _ => {
            b.communities.remove(at);
            return (204, Value::Null);
        }
    }
    (200, b.communities[at].clone())
}

fn serve(stream: TcpStream, backend: &Shared) -> Option<()> {
    let mut read = BufReader::new(stream.try_clone().ok()?);
    let mut line = String::new();
    read.read_line(&mut line).ok()?;
    let mut words = line.split(' ');
    let (method, path) = (words.next()?.to_string(), words.next()?.to_string());
    let mut length = 0;
    loop {
        let mut header = String::new();
        read.read_line(&mut header).ok()?;
        let header = header.trim().to_lowercase();
        if header.is_empty() {
            break;
        }
        if let Some(n) = header.strip_prefix("content-length:") {
            length = n.trim().parse().ok()?;
        }
    }
    let mut body = vec![0; length];
    read.read_exact(&mut body).ok()?;
    // A form with a file is no JSON.
    let body =
        serde_json::from_slice(&body).unwrap_or_else(|_| String::from_utf8(body).unwrap().into());
    while path.ends_with("/copy") && backend.lock().unwrap().holds_copies {
        std::thread::sleep(Duration::from_millis(1));
    }
    let (status, value) = {
        let mut backend = backend.lock().unwrap();
        let silent = std::mem::take(&mut backend.silent);
        let answer = answer(&mut backend, &method, &path, &body);
        if silent {
            return None;
        }
        answer
    };
    let asked = format!("{method} {path}");
    let holds = || backend.lock().unwrap().holds.is_some_and(|part| asked.contains(part));
    if holds() {
        backend.lock().unwrap().held += 1;
        while holds() {
            std::thread::sleep(Duration::from_millis(1));
        }
    }
    let text = match value {
        _ if status == 204 => String::new(),
        Value::String(file) => file,
        value => value.to_string(),
    };
    let sent = match std::mem::take(&mut backend.lock().unwrap().breaks) {
        true => &text[..text.len() / 2],
        false => &text,
    };
    let mut stream = stream;
    write!(
        stream,
        "HTTP/1.1 {status} X\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{sent}",
        text.len()
    )
    .ok()
}

/// A backend with one environment of two houses, and the app on its sign-in screen.
fn start() -> (Shared, Runtime<App>) {
    let house = |id: i64, connected: bool| {
        json!({ "id": id, "name": format!("House {id}"), "building_type": "RESIDENTIAL",
                "connected_to_network": connected })
    };
    let backend = Arc::new(Mutex::new(Backend {
        about: Some(json!({ "name": "Street", "status": "DRAFT" })),
        metadata: json!({ "notes": "kept", "grid_canvas_state": {
            "version": 1, "layoutVersion": 3, "annotations": [1] } }),
        buildings: vec![house(1, true), house(2, false)],
        assets: Vec::new(),
        addresses: Vec::new(),
        profiles: Vec::new(),
        refuses: None,
        silent: false,
        holds_copies: false,
        holds: None,
        breaks: false,
        held: 0,
        refused: 0,
        writes: 0,
        communities: Vec::new(),
        barred: None,
        experiments: Vec::new(),
        lists: 0,
        changes: Vec::new(),
        asked: Vec::new(),
        datasets: Vec::new(),
        form: String::new(),
        uses: Vec::new(),
        accounts: vec!["demo@digires.eu".into()],
        schedules: Vec::new(),
    }));
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    let shared = backend.clone();
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let shared = shared.clone();
            std::thread::spawn(move || serve(stream, &shared));
        }
    });
    let mut app = App::new(&address);
    app.geocoder = Geocoder::new(&address);
    let mut rt = Runtime::new(app, crate::screens::view, (1180.0, 780.0), 1.0, false);
    crate::setup(&mut rt);
    until(&mut rt, |s| s.screen == Screen::SignIn);
    rt.update(|s, a| s.use_demo(a));
    (backend, rt)
}

#[track_caller]
fn until(rt: &mut Runtime<App>, done: impl Fn(&App) -> bool) {
    let began = Instant::now();
    while !done(rt.state()) {
        assert!(began.elapsed() < Duration::from_secs(10), "waited too long");
        rt.advance(0.016);
        rt.frame();
        std::thread::sleep(Duration::from_millis(1));
    }
    rt.frame();
}

fn opened() -> (Shared, Runtime<App>) {
    let (backend, mut rt) = start();
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.update(|s, _| s.open(7));
    until(&mut rt, |s| s.editor.as_ref().is_some_and(|e| !e.fit));
    (backend, rt)
}

fn save_of(s: &App) -> &Save {
    &s.editor.as_ref().unwrap().save
}

/// Moves the first house by hand.
fn move_house(rt: &mut Runtime<App>, dx: f32) {
    rt.update(|s, a| {
        let board = &mut s.editor.as_mut().unwrap().diagram.board;
        board.select("building-1", false);
        board.nudge(dx, 0.0);
        s.touched(a);
    });
}

fn canvas(b: &Shared) -> Value {
    b.lock().unwrap().metadata["grid_canvas_state"].clone()
}

fn type_account(rt: &mut Runtime<App>, name: &str, email: &str, password: &str) {
    rt.update(|s, _| {
        (s.name, s.email, s.password) = (name.into(), email.into(), password.into());
    });
}

#[test]
fn an_account_is_made_once_and_opens_an_empty_list() {
    let (backend, mut rt) = start();
    press(&mut rt, "create-account");
    let typed = |s: &App| (s.joining, s.email.clone(), s.password.clone());
    assert_eq!(
        typed(rt.state()),
        (true, "".into(), "".into()),
        "the demo account is not taken over"
    );
    type_account(&mut rt, "", "an@example.com", "longenough");
    press(&mut rt, "have-account");
    press(&mut rt, "create-account");
    assert_eq!(typed(rt.state()), (true, "an@example.com".into(), "longenough".into()));
    type_account(&mut rt, " An ", " An@Example.com ", "longenough");
    backend.lock().unwrap().holds = Some("POST /api/v1/auth/register");
    for _ in 0..2 {
        rt.update(|s, a| s.register(a));
    }
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| matches!(&s.list, Listing::Ready(list) if list.is_empty()));
    assert_eq!(backend.lock().unwrap().accounts.len(), 2);
    let s = rt.state();
    assert_eq!(
        (s.owner.as_str(), s.password.as_str(), s.name.as_str()),
        ("an@example.com", "", "")
    );
    assert!(rt.rect_of("empty").is_some(), "it says what to do first");
}

#[test]
fn what_is_wrong_with_a_new_account_is_said_at_its_field_and_nothing_is_sent() {
    let (backend, mut rt) = start();
    rt.update(|s, a| s.join(a, true));
    let (long_name, long_password) = ("é".repeat(256), "é".repeat(129));
    for (name, email, password, wrong) in [
        (" ", "an@example.com", "longenough", Some(Entry::Name)),
        (&long_name, "an@example.com", "longenough", Some(Entry::Name)),
        ("An", "an@example.com", &long_password, Some(Entry::Password)),
        ("An", "", "longenough", Some(Entry::Email)),
        ("An", "an@example", "longenough", Some(Entry::Email)),
        ("An", "@example.com", "longenough", Some(Entry::Email)),
        ("An", "an@example..com", "longenough", Some(Entry::Email)),
        ("An", "an@example.com", "1234567", Some(Entry::Password)),
        ("An", "an@example.com", "        ", Some(Entry::Password)),
    ] {
        type_account(&mut rt, name, email, password);
        rt.update(|s, a| s.register(a));
        assert_eq!(rt.state().fault.map(|(field, _)| field), wrong, "{name} {email} {password}");
        rt.frame();
        assert_eq!(rt.focused(), wrong.map(|field| field.key().into()));
    }
    assert_eq!(backend.lock().unwrap().accounts.len(), 1);
}

#[test]
fn a_known_email_leads_to_signing_in_with_what_was_typed() {
    let (_backend, mut rt) = start();
    rt.update(|s, a| s.join(a, true));
    type_account(&mut rt, "An", "demo@digires.eu", "demo1234");
    rt.update(|s, a| s.register(a));
    until(&mut rt, |s| !s.signing_in);
    let s = rt.state();
    assert_eq!(
        (s.fault, &s.sign_in_error, s.name.as_str()),
        (Some((Entry::Email, TAKEN)), &None, "An")
    );
    press(&mut rt, "sign-in-instead");
    press(&mut rt, "submit");
    until(&mut rt, |s| s.screen == Screen::Environments);
}

#[test]
fn an_account_that_was_made_without_an_answer_is_not_said_to_be_refused() {
    let (backend, mut rt) = start();
    rt.update(|s, a| s.join(a, true));
    type_account(&mut rt, "An", "an@example.com", "longenough");
    backend.lock().unwrap().silent = true;
    rt.update(|s, a| s.register(a));
    until(&mut rt, |s| !s.signing_in);
    assert_eq!(rt.state().sign_in_error, Some(NOT_SURE.into()));
    rt.resize((760.0, 520.0), 1.0);
    rt.frame();
    let form = rt.rect_of("register").unwrap();
    assert!(form.y >= 12.0 && form.y + form.h <= 508.0, "{form:?}");
    rt.update(|s, a| s.register(a));
    until(&mut rt, |s| !s.signing_in);
    assert_eq!(rt.state().fault, Some((Entry::Email, TAKEN)));
}

#[test]
fn a_wrong_password_is_said_and_can_be_put_right() {
    let (_backend, mut rt) = start();
    rt.update(|s, a| {
        s.password = "wrong".into();
        s.sign_in(a);
    });
    assert!(rt.state().signing_in);
    until(&mut rt, |s| !s.signing_in);
    let why = rt.state().sign_in_error.clone().unwrap();
    assert!(why.contains("don't match an account"), "{why}");
    rt.update(|s, a| {
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(&mut rt, |s| s.screen == Screen::Environments);
    assert_eq!(rt.state().password, "");
}

#[test]
fn a_backend_that_is_not_there_is_said() {
    let mut rt = Runtime::new(
        App::new("http://127.0.0.1:1"),
        crate::screens::view,
        (1180.0, 780.0),
        1.0,
        false,
    );
    crate::setup(&mut rt);
    until(&mut rt, |s| s.screen == Screen::SignIn);
    rt.update(|s, a| {
        s.use_demo(a);
        s.sign_in(a);
    });
    until(&mut rt, |s| s.sign_in_error.is_some());
    assert!(rt.state().sign_in_error.as_ref().unwrap().contains("can't be reached"));
    assert!(!rt.state().fields_wrong);
}

#[test]
fn an_edit_is_saved_with_the_rest_of_the_metadata_left_alone() {
    let (backend, mut rt) = opened();
    move_house(&mut rt, 40.0);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    {
        let b = backend.lock().unwrap();
        assert_eq!(b.metadata["notes"], "kept");
        assert_eq!(b.metadata["grid_canvas_state"]["annotations"], json!([1]));
        assert_eq!(b.metadata["grid_canvas_state"]["nodePositions"]["building-1"]["x"], 140.0);
        assert_eq!(b.writes, 1, "two edits in a row are one save");
    }
    // A second save goes through: what the backend gave back is what it has.
    move_house(&mut rt, 1.0);
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    assert_eq!(canvas(&backend)["nodePositions"]["building-1"]["x"], 141.0);
}

#[test]
fn choosing_a_thing_saves_nothing() {
    let (backend, mut rt) = opened();
    move_house(&mut rt, 0.0);
    assert_eq!(*save_of(rt.state()), Save::Saved);
    assert_eq!(backend.lock().unwrap().writes, 0);
}

#[test]
fn a_new_line_connects_the_house_it_goes_to() {
    let (backend, mut rt) = opened();
    rt.update(|s, a| {
        let end = |item, port| weft_kit::WireEnd::new(item, port);
        let board = &mut s.editor.as_mut().unwrap().diagram.board;
        assert!(board.connect(&end("building-1", "right"), &end("building-2", "left")));
        s.touched(a);
    });
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    assert_eq!(backend.lock().unwrap().buildings[1]["connected_to_network"], true);
    assert_eq!(canvas(&backend)["customEdges"].as_array().unwrap().len(), 1);
}

const AT: [f64; 2] = [5.49, 51.448];

#[test]
fn a_building_that_is_placed_keeps_its_place_and_its_address() {
    let (backend, mut rt) = opened();
    rt.update(|s, a| s.place_building(a, 2, AT));
    assert!(rt.state().editor.as_ref().unwrap().writing);
    until(&mut rt, |_| !backend.lock().unwrap().addresses.is_empty());
    let b = backend.lock().unwrap();
    assert_eq!(
        (&b.buildings[1]["longitude"], &b.buildings[1]["latitude"]),
        (&json!(5.49), &json!(51.448))
    );
    assert_eq!(b.addresses, [(2, "Dommelstraat 12".to_string())]);
    assert_eq!(b.writes, 0, "the diagram is not written for it");
    let e = rt.state().editor.as_ref().unwrap();
    assert_eq!(e.site.buildings[1].latitude, Some(51.448));
    assert!(!e.writing && rt.state().toasts.is_empty());
}

#[test]
fn an_address_that_is_typed_while_the_place_is_looked_up_stays() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().addresses.push((1, "Old street 1".into()));
    rt.update(|s, _| s.ask_address(1));
    until(&mut rt, |s| matches!(editor(s).panel.addresses.get(&1), Some(Address::Known(_))));
    backend.lock().unwrap().holds = Some("/reverse");
    rt.update(|s, a| s.place_building(a, 1, AT));
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    type_in(&mut rt, Field::Address, "Markt 1");
    until(&mut rt, |s| !editor(s).busy());
    backend.lock().unwrap().holds = None;
    for _ in 0..100 {
        rt.advance(0.016);
        rt.frame();
        std::thread::sleep(Duration::from_millis(2));
    }
    let known = editor(rt.state()).panel.addresses.get(&1);
    assert!(matches!(known, Some(Address::Known(address)) if address == "Markt 1"));
    assert_eq!(backend.lock().unwrap().addresses.last(), Some(&(1, "Markt 1".to_string())));
}

#[test]
fn a_building_that_is_added_joins_a_diagram_that_is_being_edited() {
    let (backend, mut rt) = opened();
    let on_diagram = |s: &App| {
        s.editor.as_ref().unwrap().diagram.board.items.iter().any(|i| i.id == "building-3")
    };
    rt.update(|s, _| {
        s.editor.as_mut().unwrap().site.buildings[1].name = "Building 1".into();
    });
    // The edit can not be saved yet, and is not lost.
    backend.lock().unwrap().refuses = Some(503);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(_)));
    backend.lock().unwrap().refuses = None;
    rt.update(|s, a| s.add_building(a, AT));
    until(&mut rt, |s| s.editor.as_ref().unwrap().site.buildings.len() == 3);
    assert!(!on_diagram(rt.state()));
    assert_eq!(rt.state().editor.as_ref().unwrap().chosen_building(), Some(3));

    rt.update(|s, _| s.save(false));
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    assert!(on_diagram(rt.state()));
    assert_eq!(rt.state().editor.as_ref().unwrap().chosen_building(), Some(3));
    assert_eq!(
        canvas(&backend)["nodePositions"],
        json!({ "building-1": { "x": 100.0, "y": 530.0 } })
    );
    let b = backend.lock().unwrap();
    assert_eq!((&b.buildings[2]["name"], b.writes), (&json!("Building 2"), 1));
}

#[test]
fn the_person_leaves_once_the_place_is_saved() {
    let (backend, mut rt) = opened();
    rt.update(|s, a| {
        s.place_building(a, 1, AT);
        s.leave_when_saved(a, Leave::Environments);
    });
    assert_eq!(rt.state().screen, Screen::Diagram);
    until(&mut rt, |s| s.screen == Screen::Environments);
    assert_eq!(backend.lock().unwrap().buildings[0]["latitude"], 51.448);
}

#[test]
fn a_place_that_is_refused_is_said_and_keeps_the_person_there() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(422);
    rt.update(|s, a| {
        s.place_building(a, 1, AT);
        s.leave_when_saved(a, Leave::Environments);
    });
    until(&mut rt, |s| !s.editor.as_ref().unwrap().writing);
    assert_eq!(rt.state().screen, Screen::Diagram);
    assert!(!rt.state().toasts.is_empty());
    assert_eq!(rt.state().editor.as_ref().unwrap().site.buildings[0].latitude, None);
}

fn editor(s: &App) -> &Editor {
    s.editor.as_ref().unwrap()
}

/// Types in a field of the first house, and goes on.
fn type_in(rt: &mut Runtime<App>, field: Field, text: &str) {
    rt.update(|s, _| {
        s.typed(1, field, text.into());
        s.keep_draft();
    });
}

fn name_on_diagram(s: &App) -> &str {
    &editor(s).diagram.parts["building-1"].label
}

#[test]
fn what_a_building_is_can_be_changed() {
    let (backend, mut rt) = opened();
    type_in(&mut rt, Field::Name, "  Town hall ");
    type_in(&mut rt, Field::Area, "85,5");
    type_in(&mut rt, Field::Floors, "900");
    type_in(&mut rt, Field::Built, "not a year");
    rt.update(|s, _| s.edit(|e| e.set_type(1, 1)));
    assert_eq!(name_on_diagram(rt.state()), "Town hall", "it shows before it is kept");
    until(&mut rt, |s| !editor(s).busy());
    type_in(&mut rt, Field::Name, "   ");
    assert!(!editor(rt.state()).busy(), "a building keeps its name");

    let b = backend.lock().unwrap();
    let house = &b.buildings[0];
    assert_eq!((&house["name"], &house["building_type"]), (&json!("Town hall"), &json!("OFFICE")));
    assert_eq!((&house["floor_area_m2"], &house["num_floors"]), (&json!(85.5), &json!(200)));
    assert_eq!(house.get("construction_year"), None);
    assert_eq!(b.writes, 0, "the diagram is not written for it");
}

#[test]
fn a_change_of_a_building_loses_nothing_of_a_diagram_that_is_being_edited() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(503);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(_)));
    backend.lock().unwrap().refuses = None;
    type_in(&mut rt, Field::Name, "Town hall");
    until(&mut rt, |s| !editor(s).busy());
    assert_eq!(name_on_diagram(rt.state()), "House 1");
    rt.update(|s, _| s.save(false));
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    assert_eq!(name_on_diagram(rt.state()), "Town hall");
    assert_eq!(canvas(&backend)["nodePositions"]["building-1"]["x"], 100.0);
}

#[test]
fn a_change_that_is_refused_is_taken_back_with_what_came_after() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(422);
    rt.update(|s, a| {
        for (field, text) in [(Field::Name, "A"), (Field::Name, "B"), (Field::Area, "10")] {
            s.typed(1, field, text.into());
            s.keep_draft();
        }
        s.leave_when_saved(a, Leave::Environments);
    });
    until(&mut rt, |s| !editor(s).busy());
    let house = &editor(rt.state()).site.buildings[0];
    assert_eq!((house.name.as_str(), house.floor_area_m2), ("House 1", None));
    assert_eq!(name_on_diagram(rt.state()), "House 1");
    assert_eq!(rt.state().screen, Screen::Diagram);
    assert!(!rt.state().toasts.is_empty());
}

#[test]
fn what_is_still_being_typed_is_kept_before_the_person_leaves() {
    let (backend, mut rt) = opened();
    rt.update(|s, a| {
        s.typed(1, Field::Name, "Town hall".into());
        s.leave_when_saved(a, Leave::Environments);
    });
    assert_eq!(rt.state().screen, Screen::Diagram);
    until(&mut rt, |s| s.screen == Screen::Environments);
    assert_eq!(backend.lock().unwrap().buildings[0]["name"], "Town hall");
}

#[test]
fn a_change_outlives_the_session_it_was_made_in() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(401);
    type_in(&mut rt, Field::Name, "Town hall");
    type_in(&mut rt, Field::Area, "85");
    until(&mut rt, |s| s.screen == Screen::SignIn);
    backend.lock().unwrap().refuses = None;
    rt.update(|s, a| {
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(&mut rt, |s| s.screen == Screen::Diagram && !editor(s).busy());
    let b = backend.lock().unwrap();
    assert_eq!(b.buildings[0]["name"], "Town hall");
    assert_eq!(b.buildings[0]["floor_area_m2"], 85.0);
}

#[test]
fn a_building_that_is_looked_at_asks_for_no_more_frames() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().addresses.push((1, "Dommelstraat 12".into()));
    rt.update(|s, _| s.choose(Some(1)));
    until(&mut rt, |s| {
        let address = editor(s).panel.addresses.get(&1);
        matches!(address, Some(Address::Known(a)) if a == "Dommelstraat 12")
    });
    for _ in 0..120 {
        rt.advance(0.016);
        rt.frame();
    }
    assert!(!rt.is_animating());
}

#[test]
fn assets_are_added_sized_and_removed() {
    let (backend, mut rt) = opened();
    let badges = |s: &App| editor(s).diagram.parts["building-1"].badges.clone();
    let pump = KINDS.iter().find(|k| k.asset_type == "HEAT_PUMP").unwrap();
    rt.update(|s, _| s.edit(|e| e.add_asset(1, pump)));
    until(&mut rt, |s| !editor(s).busy());
    let id = editor(rt.state()).assets[0].id;
    assert_eq!(badges(rt.state()), ["HP"]);
    assert_eq!(editor(rt.state()).number(1, Field::Efficiency(id)), Some(3.5));

    type_in(&mut rt, Field::Power(id), "8");
    type_in(&mut rt, Field::Efficiency(id), "4.2");
    until(&mut rt, |s| !editor(s).busy());
    {
        let b = backend.lock().unwrap();
        let kept = &b.assets[0];
        assert_eq!((&kept["capacity_kw"], &kept["efficiency"]), (&json!(8.0), &json!(0.42)));
        assert_eq!((&kept["building_id"], &kept["name"]), (&json!(1), &json!("Heat pump")));
    }

    // One that can not be removed comes back.
    backend.lock().unwrap().refuses = Some(503);
    rt.update(|s, _| s.edit(|e| e.remove_asset(id)));
    assert!(badges(rt.state()).is_empty());
    until(&mut rt, |s| !editor(s).busy());
    assert_eq!(badges(rt.state()), ["HP"]);
    backend.lock().unwrap().refuses = None;
    rt.update(|s, _| s.edit(|e| e.remove_asset(id)));
    until(&mut rt, |s| !editor(s).busy());
    assert!(backend.lock().unwrap().assets.is_empty());
    assert!(badges(rt.state()).is_empty());
}

#[test]
fn a_search_finds_the_buildings_of_the_site_first() {
    let (backend, mut rt) = opened();
    let ask = |rt: &mut Runtime<App>, words: &str| {
        rt.update(|s, a| {
            s.editor.as_mut().unwrap().find.words = words.into();
            s.search(a);
        });
    };
    let find = |s: &App| {
        let found = s.editor.as_ref().unwrap().find.found.as_ref()?;
        let names = found.places.iter().map(|p| (p.name.clone(), p.building)).collect::<Vec<_>>();
        Some((names, found.failed))
    };
    let house = |id: i64| (format!("House {id}"), Some(id));
    ask(&mut rt, " house ");
    until(&mut rt, |s| find(s).is_some());
    let all = vec![house(1), house(2), ("House of Arts".to_string(), None)];
    assert_eq!(find(rt.state()), Some((all, false)));

    // Without the geocoder there is still the site.
    backend.lock().unwrap().refuses = Some(503);
    ask(&mut rt, "house 2");
    until(&mut rt, |s| find(s).is_some_and(|f| f.1));
    assert_eq!(find(rt.state()), Some((vec![house(2)], true)));

    // What is typed on is not answered with what was asked before.
    rt.update(|s, _| s.editor.as_mut().unwrap().find.found = None);
    ask(&mut rt, "house");
    rt.update(|s, _| s.editor.as_mut().unwrap().find.words = "houses".into());
    until(&mut rt, |s| !s.editor.as_ref().unwrap().find.asking);
    assert_eq!(find(rt.state()), None);
}

#[test]
fn a_diagram_changed_elsewhere_is_not_written_over() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().metadata["grid_canvas_state"]["annotations"] = json!([2]);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| *save_of(s) == Save::Changed);
    assert_eq!(backend.lock().unwrap().writes, 0);
    // An edit more does not write over it either.
    move_house(&mut rt, 1.0);
    assert_eq!(*save_of(rt.state()), Save::Changed);
    rt.update(|s, _| s.reopen());
    until(&mut rt, |s| *save_of(s) == Save::Saved && s.opening.is_none());
    assert_eq!(backend.lock().unwrap().writes, 0);

    backend.lock().unwrap().metadata["grid_canvas_state"]["annotations"] = json!([3]);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| *save_of(s) == Save::Changed);
    rt.update(|s, _| s.save(true));
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    assert_eq!(canvas(&backend)["annotations"], json!([2]));
}

#[test]
fn the_person_leaves_once_the_diagram_is_saved() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(503);
    move_house(&mut rt, 40.0);
    assert!(!rt.update(|s, a| s.may_leave(a, Leave::Close)), "closing would lose the edit");
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(why) if why == "Not now."));
    rt.update(|s, a| s.leave_when_saved(a, Leave::Environments));
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(_)));
    assert_eq!(rt.state().screen, Screen::Diagram);

    backend.lock().unwrap().refuses = None;
    rt.update(|s, _| s.save(false));
    until(&mut rt, |s| s.screen == Screen::Environments);
    assert_eq!(canvas(&backend)["nodePositions"]["building-1"]["x"], 100.0);
}

#[test]
fn a_change_that_cannot_be_saved_can_be_discarded() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(500);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(_)));
    rt.update(|s, a| s.discard(a));
    assert_eq!(rt.state().screen, Screen::Environments);
    assert_eq!(backend.lock().unwrap().writes, 0);
}

#[test]
fn an_edit_outlives_the_session_it_was_made_in() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(401);
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| s.screen == Screen::SignIn);
    assert!(rt.state().sign_in_error.as_ref().unwrap().contains("ended"));
    the_move_is_saved_by_the_next_session(&backend, &mut rt);
}

fn the_move_is_saved_by_the_next_session(backend: &Shared, rt: &mut Runtime<App>) {
    backend.lock().unwrap().refuses = None;
    rt.update(|s, a| {
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(rt, |s| s.screen == Screen::Diagram && *save_of(s) == Save::Saved);
    assert_eq!(canvas(backend)["nodePositions"]["building-1"]["x"], 100.0);
}

#[test]
fn a_diagram_without_edits_is_not_saved_by_the_next_session() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().metadata["grid_canvas_state"]["nodePositions"] =
        json!({ "building-1": { "x": 7.0, "y": 7.0 } });
    rt.update(|s, a| {
        s.session_ended(a);
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(&mut rt, |s| s.screen == Screen::Diagram);
    assert_eq!(*save_of(rt.state()), Save::Saved);
    assert_eq!(backend.lock().unwrap().writes, 0);
}

#[test]
fn an_edit_outlives_a_session_that_ends_while_it_is_being_saved() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(401);
    move_house(&mut rt, 40.0);
    // Something else that was asked is answered before the save.
    rt.update(|s, a| {
        s.save(false);
        s.session_ended(a);
    });
    until(&mut rt, |_| backend.lock().unwrap().refused == 1);
    the_move_is_saved_by_the_next_session(&backend, &mut rt);
}

#[test]
fn a_person_who_was_leaving_when_the_session_ended_stays_after_the_next_sign_in() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(401);
    move_house(&mut rt, 40.0);
    rt.update(|s, a| s.leave_when_saved(a, Leave::Environments));
    until(&mut rt, |s| s.screen == Screen::SignIn);
    the_move_is_saved_by_the_next_session(&backend, &mut rt);
}

#[test]
fn work_that_waits_for_the_next_session_is_not_dropped_without_asking() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(401);
    move_house(&mut rt, 40.0);
    rt.update(|s, _| s.save(false));
    until(&mut rt, |s| s.screen == Screen::SignIn);
    backend.lock().unwrap().refuses = None;
    assert!(rt.state().unsaved());

    rt.update(|s, a| {
        assert!(!s.may_leave(a, Leave::Close), "closing would lose the edit");
        assert!(matches!(s.question.as_ref().unwrap().task, Task::Discard { .. }));
        s.close_question();
        s.email = "someone@else.eu".into();
        s.password = "demo1234".into();
        s.sign_in(a);
        assert!(!s.signing_in, "somebody else can't save it");
        s.password = "wrong".into();
        s.do_it(a);
    });
    until(&mut rt, |s| !s.signing_in);
    assert!(rt.state().unsaved(), "nobody is in, and the edit is there");

    rt.update(|s, a| {
        s.password = "demo1234".into();
        s.sign_in(a);
        s.do_it(a);
    });
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    assert_eq!(rt.state().screen, Screen::Environments);
    assert_eq!(backend.lock().unwrap().writes, 0);
    assert!(rt.update(|s, a| s.may_leave(a, Leave::Close)), "nothing is left to lose");
}

#[test]
fn what_was_being_typed_when_the_session_ended_is_kept_by_the_next_one() {
    let (backend, mut rt) = opened();
    rt.update(|s, a| {
        s.typed(1, Field::Name, "Town hall".into());
        s.session_ended(a);
        assert!(s.unsaved());
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(&mut rt, |_| backend.lock().unwrap().buildings[0]["name"] == "Town hall");
}

#[test]
fn an_edit_is_not_sent_between_two_sessions() {
    let (backend, mut rt) = opened();
    move_house(&mut rt, 40.0);
    rt.update(|s, a| s.session_ended(a));
    for _ in 0..300 {
        rt.advance(0.016);
        rt.frame();
    }
    assert_eq!(*save_of(rt.state()), Save::Waiting, "the time to save it came");
    the_move_is_saved_by_the_next_session(&backend, &mut rt);
}

/// Shows the experiments, and waits for the list of them.
fn experiments(rt: &mut Runtime<App>) {
    rt.update(|s, _| s.show_experiments());
    until(rt, |s| matches!(editor(s).experiments.list, Loaded::Ready(_)));
}

fn run(rt: &mut Runtime<App>, name: &str) {
    rt.update(|s, a| {
        s.new_experiment();
        s.experiments(|x| x.form.as_mut().unwrap().name = name.into());
        s.run_experiment(a);
    });
}

fn status(s: &App) -> Option<Status> {
    editor(s).experiments.chosen().map(|one| one.status)
}

#[test]
fn an_experiment_is_followed_until_it_is_done_and_read() {
    let (backend, mut rt) = opened();
    rt.update(|s, _| s.choose(Some(2)));
    experiments(&mut rt);
    assert!(editor(rt.state()).experiments.form.is_none(), "it is the person who asks for one");
    rt.update(|s, _| s.new_experiment());
    let form = editor(rt.state()).experiments.form.as_ref();
    assert_eq!(form.unwrap().of, Some(Subject::Building(2)), "it is of the chosen building");

    run(&mut rt, " A year ");
    until(&mut rt, |s| status(s) == Some(Status::Running));
    assert!(editor(rt.state()).experiments.form.is_none());
    until(&mut rt, |s| status(s) == Some(Status::Completed));
    until(&mut rt, |s| matches!(editor(s).experiments.results.get(&1), Some(Loaded::Ready(_))));
    let b = backend.lock().unwrap();
    let sent = &b.experiments[0];
    assert_eq!((&sent["name"], &sent["building_id"]), (&json!("A year"), &json!(2)));
    assert_eq!((&sent["horizon_hours"], &sent["pv_factor"]), (&json!(8760), &json!(1.0)));
}

#[test]
fn an_experiment_of_a_community_is_held_to_its_transformer() {
    let (backend, mut rt) = opened();
    rt.update(|s, _| {
        let community = |id, name: &str, carries, building_ids| Community {
            id,
            name: name.into(),
            transformer_capacity_kw: carries,
            building_ids,
        };
        let site = &mut s.editor.as_mut().unwrap().site;
        site.communities =
            vec![community(1, "Empty", 50.0, vec![]), community(3, "North", 250.0, vec![1, 2])];
        s.new_experiment();
    });
    let can_be: Vec<Subject> =
        Subject::all(&editor(rt.state()).site).into_iter().map(|(of, _)| of).collect();
    assert!(!can_be.contains(&Subject::Community(1)), "it has nothing to simulate");
    assert!(can_be.contains(&Subject::Building(1)));

    let limit =
        |rt: &Runtime<App>| editor(rt.state()).experiments.form.as_ref().unwrap().limit.value();
    let before = limit(&rt);
    rt.update(|s, _| s.experiment_on(Subject::Community(3)));
    assert_eq!(limit(&rt), 250.0);
    rt.update(|s, _| s.experiment_on(Subject::Building(1)));
    assert_eq!(limit(&rt), before, "a building has its own connection");

    rt.update(|s, a| {
        s.experiment_on(Subject::Community(3));
        s.run_experiment(a);
    });
    until(&mut rt, |s| status(s) == Some(Status::Completed));
    let sent = backend.lock().unwrap().experiments[0].clone();
    assert_eq!((&sent["lec_id"], &sent["building_id"]), (&json!(3), &Value::Null));
    assert_eq!(
        (&sent["name"], &sent["power_contract_kw"]),
        (&json!("North, 1 year"), &json!(250.0))
    );
}

#[test]
fn nothing_is_asked_when_no_experiment_is_under_way_or_looked_at() {
    let (backend, mut rt) = opened();
    experiments(&mut rt);
    run(&mut rt, "One");
    until(&mut rt, |s| status(s) == Some(Status::Running));
    let wait = |rt: &mut Runtime<App>| {
        for _ in 0..10 {
            rt.advance(1.0);
            rt.frame();
            std::thread::sleep(Duration::from_millis(5));
        }
        backend.lock().unwrap().lists
    };
    rt.update(|s, _| s.editor.as_mut().unwrap().tab = Tab::Diagram);
    let asked = wait(&mut rt);
    assert_eq!(wait(&mut rt), asked, "the diagram is looked at");

    rt.update(|s, _| s.show_experiments());
    until(&mut rt, |s| status(s) == Some(Status::Completed));
    let asked = wait(&mut rt);
    assert_eq!(wait(&mut rt), asked, "it is done");
    assert!(!rt.is_animating());
}

#[test]
fn a_run_that_can_not_be_asked_about_is_said_to_be_out_of_date() {
    let (backend, mut rt) = opened();
    experiments(&mut rt);
    run(&mut rt, "One");
    until(&mut rt, |s| status(s) == Some(Status::Running));
    backend.lock().unwrap().refuses = Some(503);
    until(&mut rt, |s| editor(s).experiments.lost.is_some());
    assert_eq!(status(rt.state()), Some(Status::Running), "what is known stays");
    backend.lock().unwrap().refuses = None;
    until(&mut rt, |s| status(s) == Some(Status::Completed));
    assert_eq!(editor(rt.state()).experiments.lost, None);
}

#[test]
fn an_experiment_that_is_refused_or_fails_says_why() {
    let (backend, mut rt) = opened();
    experiments(&mut rt);
    backend.lock().unwrap().refuses = Some(503);
    run(&mut rt, "Bad");
    until(&mut rt, |s| editor(s).experiments.form.as_ref().unwrap().error.is_some());
    backend.lock().unwrap().refuses = None;
    let form = editor(rt.state()).experiments.form.as_ref().unwrap();
    assert_eq!((form.name.as_str(), form.error.as_deref()), ("Bad", Some("Not now.")));

    rt.update(|s, a| s.run_experiment(a));
    until(&mut rt, |s| status(s) == Some(Status::Failed));
    let why = editor(rt.state()).experiments.chosen().unwrap().error_message.clone();
    assert_eq!(why.as_deref(), Some("No tariff."));
}

/// One that is done, as the backend lists it.
fn done(id: i64, name: &str) -> Value {
    json!({ "id": id, "name": name, "building_id": 1, "building_name": "House 1",
        "status": "COMPLETED", "horizon_hours": 24, "created_at": "2026-12-05T10:00:00",
        "kpis": { "grid_import_kwh": 10.0 * id as f64 } })
}

fn press(rt: &mut Runtime<App>, key: &str) {
    for _ in 0..30 {
        rt.advance(0.016);
        rt.frame();
    }
    let at = rt.rect_of(key).unwrap();
    let (x, y) = (at.x + at.w / 2.0, at.y + at.h / 2.0);
    rt.pointer_move(x, y);
    rt.pointer_down(x, y);
    rt.pointer_up(x, y);
    rt.frame();
}

#[test]
fn up_to_three_experiments_are_put_side_by_side() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().experiments =
        vec![done(1, "One"), done(2, "Two"), done(3, "Three"), done(4, "Four")];
    experiments(&mut rt);
    press(&mut rt, "pick-3");
    assert_eq!(editor(rt.state()).experiments.chosen, None, "the line under it is not pressed");
    press(&mut rt, "compare");
    assert!(!editor(rt.state()).experiments.comparing, "one is compared with nothing");
    for key in ["pick-1", "pick-4", "pick-2", "compare"] {
        press(&mut rt, key);
    }
    assert!(!editor(rt.state()).experiments.comparing, "there is room for three");
    press(&mut rt, "pick-2");
    assert_eq!(editor(rt.state()).experiments.picked, [3, 1, 4]);

    press(&mut rt, "compare");
    until(&mut rt, |s| {
        let x = &editor(s).experiments;
        x.picked.iter().all(|id| matches!(x.results.get(id), Some(Loaded::Ready(_))))
    });
    assert_eq!(editor(rt.state()).experiments.base(), 0);
    press(&mut rt, "base-4");
    assert_eq!(editor(rt.state()).experiments.base(), 2);

    // Others are deleted elsewhere meanwhile, until there is nothing to compare one with.
    backend.lock().unwrap().experiments.retain(|one| one["id"] == 1);
    rt.update(|s, _| s.load_experiments());
    until(&mut rt, |s| !editor(s).experiments.comparing);
    assert_eq!(editor(rt.state()).experiments.picked, [1]);
}

#[test]
fn an_experiment_is_run_again_as_it_was_and_compared_with_the_one_before() {
    let (backend, mut rt) = opened();
    let asked = json!({ "building_id": 1, "pv_factor": 1.25, "bess_factor": 2.0,
        "horizon_hours": 30, "power_contract_kw": 40.0 });
    let mut first = done(1, "Roof");
    first.as_object_mut().unwrap().extend(asked.as_object().unwrap().clone());
    let mut gone = first.clone();
    (gone["id"], gone["name"], gone["building_id"]) = (2.into(), "Old".into(), 99.into());
    backend.lock().unwrap().experiments = vec![first, gone];
    experiments(&mut rt);

    rt.update(|s, _| s.choose_experiment(2));
    press(&mut rt, "run-again");
    rt.frame();
    assert!(rt.tree().to_string().contains("is not there any more"));
    rt.update(App::run_experiment);
    assert_eq!(backend.lock().unwrap().experiments.len(), 2, "it is not known of what");

    rt.update(|s, _| {
        s.experiments(|x| x.form = None);
        s.choose_experiment(1);
    });
    press(&mut rt, "run-again");
    press(&mut rt, "run-experiment");
    until(&mut rt, |s| editor(s).experiments.chosen == Some(3));
    {
        let mut b = backend.lock().unwrap();
        for (key, value) in asked.as_object().unwrap() {
            assert_eq!(b.experiments[2][key], *value, "{key}");
        }
        assert_eq!(b.experiments[2]["name"], "Roof 2");
        b.experiments[2]["status"] = "COMPLETED".into();
    }
    rt.update(|s, _| s.load_experiments());
    until(&mut rt, |s| editor(s).experiments.chosen().is_some_and(|one| !one.status.under_way()));
    press(&mut rt, "compare-before");
    let x = &editor(rt.state()).experiments;
    assert!(x.comparing && x.picked == [1, 3] && x.chosen.is_none());

    // The next one that is new has nothing of it.
    rt.update(|s, _| s.new_experiment());
    let form = editor(rt.state()).experiments.form.as_ref().unwrap();
    assert!(form.again.is_none() && form.battery.value() == 1.0 && form.name.is_empty());
}

#[test]
fn those_that_can_be_deleted_are_and_the_others_are_named() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().experiments =
        vec![done(1, "One"), done(2, "Kept"), done(3, "Three"), done(4, "Four")];
    experiments(&mut rt);
    for key in ["pick-1", "pick-2", "pick-3", "delete-picked", "do-it"] {
        press(&mut rt, key);
    }
    until(&mut rt, |s| s.question.is_none());
    rt.frame();
    assert!(rt.tree().to_string().contains("Kept: Kept. It is used."));
    let left = |s: &App| -> Vec<i64> { editor(s).experiments.all().iter().map(|x| x.id).collect() };
    assert_eq!(left(rt.state()), [4, 2]);
    assert_eq!(editor(rt.state()).experiments.picked, [2]);

    // On its page the reason is in the question, which stays.
    rt.update(|s, _| s.choose_experiment(2));
    press(&mut rt, "delete-experiment");
    press(&mut rt, "do-it");
    until(&mut rt, |s| s.question.as_ref().is_some_and(|q| q.error.is_some()));
    rt.update(|s, _| s.close_question());

    // Another app deleted it already: then it is gone too.
    rt.update(|s, _| s.choose_experiment(4));
    press(&mut rt, "delete-experiment");
    backend.lock().unwrap().experiments.retain(|one| one["id"] != 4);
    press(&mut rt, "do-it");
    until(&mut rt, |s| s.question.is_none());
    assert_eq!(editor(rt.state()).experiments.chosen, None, "its page is closed");
    assert_eq!(left(rt.state()), [2]);
}

#[test]
fn experiments_are_not_tried_one_by_one_when_the_backend_does_not_answer() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().experiments =
        vec![done(1, "One"), done(2, "Two"), done(3, "Three"), done(4, "Four")];
    experiments(&mut rt);
    for key in ["pick-2", "pick-3", "pick-4", "delete-picked"] {
        press(&mut rt, key);
    }
    backend.lock().unwrap().silent = true;
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| s.question.as_ref().is_some_and(|q| q.error.is_some()));
    assert_eq!(backend.lock().unwrap().experiments.len(), 3, "only the first was tried");
}

#[test]
fn an_experiment_that_this_app_can_not_run_as_it_was_says_so() {
    let (backend, mut rt) = opened();
    let (mut planned, mut same) = (done(1, "Planned"), done(2, "Same"));
    (planned["algorithm_used"], planned["sim_year"]) = ("district_milp".into(), 2024.into());
    same["algorithm_used"] = "rule_based".into();
    backend.lock().unwrap().experiments = vec![planned, same];
    experiments(&mut rt);
    for (id, can) in [(1, false), (2, true)] {
        rt.update(|s, _| s.choose_experiment(id));
        press(&mut rt, "run-again");
        rt.frame();
        let shown = rt.tree().to_string();
        assert_eq!(shown.contains("With the same settings"), can);
        assert_eq!(shown.contains("was planned by district milp"), !can);
        assert_eq!(shown.contains("was 2024"), !can);
        rt.update(|s, _| s.experiments(|x| x.form = None));
        rt.frame();
    }
}

#[test]
fn an_experiment_that_is_under_way_is_not_deleted() {
    let (backend, mut rt) = opened();
    run(&mut rt, "One");
    until(&mut rt, |s| editor(s).experiments.chosen().is_some());
    rt.update(|s, a| {
        s.experiments(|x| {
            let Loaded::Ready(all) = &mut x.list else { return };
            all[0].status = crate::api::Status::Running;
        });
        s.ask_to_delete_experiments();
        assert!(!s.can_do());
        s.do_it(a);
    });
    rt.frame();
    assert!(rt.tree().to_string().contains("Only what is done can be deleted"));
    assert_eq!(backend.lock().unwrap().experiments.len(), 1);
}

#[test]
fn the_person_leaves_once_the_experiment_is_asked_for() {
    let (backend, mut rt) = opened();
    run(&mut rt, "One");
    rt.update(|s, a| {
        assert!(!s.may_leave(a, Leave::Quit), "quitting would lose it");
        s.leave_when_saved(a, Leave::Environments);
    });
    until(&mut rt, |s| s.screen == Screen::Environments);
    assert_eq!(backend.lock().unwrap().experiments.len(), 1);
}

#[test]
fn a_session_that_ends_while_an_experiment_is_asked_for_lets_the_person_leave() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(401);
    run(&mut rt, "One");
    until(&mut rt, |s| s.screen == Screen::SignIn);
    assert!(rt.update(|s, a| s.may_leave(a, Leave::Quit)));
    let form = editor(rt.state()).experiments.form.as_ref().unwrap();
    assert_eq!(form.name, "One", "it can be asked for again after the next sign-in");
}

/// One that is done, of which the hours of a day were kept.
fn with_hours(id: i64, name: &str) -> Value {
    let hour = json!({ "pv_kw": 1.0, "battery_charge_kw": 0.0, "battery_discharge_kw": 0.0,
        "grid_import_kw": 1.0, "grid_export_kw": 0.0, "battery_soc": 0.0 });
    let mut one = done(id, name);
    one["dispatch"] = vec![hour; 24].into();
    one["forecast_data"] = json!({ "demand": vec![2.0; 24], "pv_p50_kwh_total": 24.0 });
    one
}

#[test]
fn what_came_of_an_experiment_is_saved_whole_or_not_at_all() {
    let folder = folder("export");
    let (backend, mut rt) = opened();
    backend.lock().unwrap().experiments = vec![done(1, "One"), with_hours(3, "Three")];
    experiments(&mut rt);
    let read = |rt: &mut Runtime<App>, id: i64| {
        rt.update(|s, _| s.choose_experiment(id));
        until(rt, |s| matches!(editor(s).experiments.results.get(&id), Some(Loaded::Ready(_))));
        press(rt, "export");
        for _ in 0..30 {
            rt.advance(0.016);
            rt.frame();
        }
    };
    let save = |rt: &mut Runtime<App>, to: std::path::PathBuf| {
        rt.update(|s, _| s.toasts.clear());
        let tag = crate::export::PANEL.into();
        let choice = FileChoice { tag, kind: PanelKind::Save, paths: vec![to] };
        rt.update(|s, a| s.file_chosen(a, &choice));
        assert!(editor(rt.state()).experiments.export.is_none(), "the dialog is closed");
        until(rt, |s| !s.toasts.is_empty());
    };

    read(&mut rt, 3);
    let nothing =
        FileChoice { tag: crate::export::PANEL.into(), kind: PanelKind::Save, paths: Vec::new() };
    rt.update(|s, a| s.file_chosen(a, &nothing));
    assert!(editor(rt.state()).experiments.export.is_some(), "another place can be chosen");
    save(&mut rt, folder.join("hours.csv"));
    let file = fs::read_to_string(folder.join("hours.csv")).unwrap();
    assert_eq!(file.lines().count(), 25);
    assert_eq!(file.lines().last(), Some("24,1,1,23:00,2,1,1,0,0"));

    // It is deleted elsewhere while a place is chosen.
    read(&mut rt, 1);
    rt.update(|s, _| s.forget_experiments(&[1]));
    save(&mut rt, folder.join("gone.csv"));
    assert!(rt.tree().to_string().contains("The file isn't saved"));
    assert!(!folder.join("gone.csv").exists());
    until(&mut rt, |s| editor(s).experiments.all().iter().any(|one| one.id == 1));

    // Only the totals are known of this one.
    read(&mut rt, 1);
    assert!(rt.rect_of("export-what").is_none());
    save(&mut rt, folder.join("totals.csv"));
    let file = fs::read_to_string(folder.join("totals.csv")).unwrap();
    assert!(file.starts_with("Experiment,One\r\n"), "{file}");

    read(&mut rt, 1);
    save(&mut rt, folder.join("not there").join("totals.csv"));
    rt.frame();
    assert!(rt.tree().to_string().contains("The file can't be written"));
    assert_eq!(fs::read_dir(&folder).unwrap().count(), 2, "nothing else is left there");
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn experiments_without_their_hours_are_not_drawn_as_zeros() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().experiments =
        vec![done(1, "One"), done(2, "Two"), with_hours(3, "Three")];
    experiments(&mut rt);
    let mut compare = |keys: [&str; 2]| {
        for key in keys.into_iter().chain(["compare"]) {
            press(&mut rt, key);
        }
        until(&mut rt, |s| {
            let x = &editor(s).experiments;
            x.picked.iter().all(|id| matches!(x.results.get(id), Some(Loaded::Ready(_))))
        });
        rt.frame();
        let drawn = (rt.rect_of("compare-grid").is_some(), rt.rect_of("no-hours").is_some());
        rt.update(|s, _| {
            s.experiments(|x| {
                x.comparing = false;
                x.picked.clear();
            })
        });
        drawn
    };
    assert_eq!(compare(["pick-1", "pick-2"]), (false, true), "nothing is known");
    assert_eq!(compare(["pick-1", "pick-3"]), (true, false), "one is known");
}

#[test]
fn an_experiment_is_of_the_building_as_it_was_changed() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().experiments.push(json!({ "id": 9, "name": "Old",
        "building_name": null, "status": "COMPLETED", "horizon_hours": 8760,
        "created_at": "2026-09-14T10:00:00", "kpis": { "SC": 0.7 } }));
    rt.update(|s, a| {
        s.typed(1, Field::Area, "250".into());
        s.show_experiments();
        s.new_experiment();
        s.run_experiment(a);
    });
    let form = editor(rt.state()).experiments.form.as_ref().unwrap();
    assert!(!form.sending, "the area is on its way");
    until(&mut rt, |s| !editor(s).busy());
    assert_eq!(backend.lock().unwrap().buildings[0]["floor_area_m2"], 250.0);
    rt.update(App::run_experiment);
    until(&mut rt, |s| editor(s).experiments.chosen == Some(2));

    // One of before the hours were kept is read too.
    rt.update(|s, _| s.choose_experiment(9));
    until(&mut rt, |s| matches!(editor(s).experiments.results.get(&9), Some(Loaded::Ready(_))));
    let Some(Loaded::Ready(results)) = editor(rt.state()).experiments.results.get(&9) else {
        panic!("it was read")
    };
    assert!(results.hours.demand.is_empty());
}

#[test]
fn a_number_that_is_still_being_typed_is_run_with() {
    let (backend, mut rt) = opened();
    // From the diagram, and with no name.
    rt.update(|s, _| s.new_experiment());
    for _ in 0..30 {
        rt.advance(0.016);
        rt.frame();
    }
    rt.update(|_, a| a.focus("experiment-limit:field"));
    rt.frame();
    rt.type_text("5");
    let button = rt.rect_of("run-experiment").unwrap();
    let (x, y) = (button.x + button.w / 2.0, button.y + button.h / 2.0);
    rt.pointer_move(x, y);
    rt.pointer_down(x, y);
    rt.pointer_up(x, y);
    until(&mut rt, |s| editor(s).experiments.form.is_none());
    assert_eq!(editor(rt.state()).tab, Tab::Experiments);
    let sent = backend.lock().unwrap().experiments[0].clone();
    let limit = &sent["power_contract_kw"];
    assert!(*limit == 1005.0 || *limit == 5.0, "{limit}");
    assert_eq!(sent["name"], "House 1, 1 year");
}

#[test]
fn an_environment_is_made_renamed_published_and_deleted() {
    let (backend, mut rt) = start();
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.update(|s, a| {
        s.new_environment();
        s.type_name("   ");
        s.do_it(a);
    });
    assert!(!rt.state().question.as_ref().unwrap().sending, "one without a name is not made");
    rt.update(|s, a| {
        s.type_name(" North ");
        s.do_it(a);
    });
    until(&mut rt, |s| s.editor.is_some());
    assert!(rt.state().question.is_none());
    assert_eq!(editor(rt.state()).name, "North");

    rt.update(|s, a| {
        s.rename_environment();
        assert!(!s.can_do(), "it has this name already");
        s.type_name("South");
        s.do_it(a);
    });
    until(&mut rt, |s| s.question.is_none());
    assert_eq!(editor(rt.state()).name, "South");
    rt.update(|s, _| s.publish());
    until(&mut rt, |s| !editor(s).writing);
    assert!(editor(rt.state()).published());
    assert_eq!(
        backend.lock().unwrap().about,
        Some(json!({ "name": "South", "status": "PUBLISHED" }))
    );

    rt.update(|s, a| {
        s.ask_to_delete(Target::Environment);
        s.do_it(a);
    });
    assert!(!rt.state().question.as_ref().unwrap().sending, "its experiments are counted first");
    until(&mut rt, App::can_do);
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| matches!(&s.list, Listing::Ready(list) if list.is_empty()));
    assert_eq!(rt.state().screen, Screen::Environments);
}

#[test]
fn a_copy_is_made_from_the_list_and_opened() {
    let (backend, mut rt) = start();
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.frame();
    let button = rt.rect_of("copy-7").unwrap();
    let (x, y) = (button.x + button.w / 2.0, button.y + button.h / 2.0);
    rt.pointer_move(x, y);
    rt.pointer_down(x, y);
    rt.pointer_up(x, y);
    assert!(rt.state().opening.is_none(), "the card under the button is not pressed");
    assert!(rt.state().can_do());
    backend.lock().unwrap().refuses = Some(500);
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| s.question.as_ref().unwrap().error.is_some());
    backend.lock().unwrap().refuses = None;
    rt.update(|s, a| {
        s.type_name("  ");
        assert!(!s.can_do(), "one without a name is not made");
        s.type_name(" Winter ");
        s.do_it(a);
    });
    until(&mut rt, |s| s.editor.is_some());
    assert_eq!((editor(rt.state()).id, editor(rt.state()).name.as_str()), (8, "Winter"));
    assert!(rt.state().question.is_none());
}

#[test]
fn a_copy_whose_answer_is_lost_may_have_been_made() {
    let (backend, mut rt) = start();
    backend.lock().unwrap().silent = true;
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| !s.signing_in);
    let why = rt.state().sign_in_error.clone().unwrap();
    assert!(why.contains("can't be reached"), "a sign-in makes nothing: {why}");
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    backend.lock().unwrap().silent = true;
    rt.update(|s, a| {
        s.copy_environment(7, "Street");
        s.do_it(a);
    });
    until(&mut rt, |s| s.question.as_ref().unwrap().error.is_some());
    let why = rt.state().question.as_ref().unwrap().error.clone().unwrap();
    assert!(why.contains("may have been made"), "{why}");
    until(&mut rt, |s| match &s.list {
        Listing::Ready(list) => list[0].name == "Copy of Street",
        _ => false,
    });
}

#[test]
fn a_copy_does_not_keep_the_person_waiting() {
    let (_, mut rt) = start();
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.update(|s, a| {
        s.copy_environment(7, "Street");
        s.do_it(a);
        assert!(s.question.as_ref().unwrap().sending);
        assert!(s.may_leave(a, Leave::Close));
        s.close_question();
        assert!(s.question.is_none());
    });
    until(&mut rt, |s| matches!(&s.list, Listing::Ready(list) if list.len() == 2));
    assert_eq!(rt.state().screen, Screen::Environments, "nobody waits for it to be opened");
    assert_eq!(rt.state().opening, None);
}

#[test]
fn a_copy_is_told_to_who_opened_another_environment_and_to_nobody_after_the_session() {
    let (backend, mut rt) = opened();
    let hold = |on| backend.lock().unwrap().holds_copies = on;
    let copy = |s: &mut App, a: &mut Act| {
        s.copy_environment(7, "Street");
        s.do_it(a);
        s.close_question();
    };
    hold(true);
    rt.update(|s, a| {
        copy(s, a);
        s.leave(a, Leave::Environments);
    });
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.update(|s, _| s.open(7));
    until(&mut rt, |s| s.editor.is_some());
    assert!(rt.state().toasts.is_empty(), "the copy is still being made");
    hold(false);
    until(&mut rt, |s| !s.toasts.is_empty());
    assert_eq!(editor(rt.state()).id, 7, "the person stays where they are");

    hold(true);
    backend.lock().unwrap().about = Some(json!({ "name": "Street", "status": "DRAFT" }));
    rt.update(|s, a| {
        s.toasts.clear();
        copy(s, a);
        s.leave(a, Leave::SignIn);
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    hold(false);
    until(&mut rt, |_| backend.lock().unwrap().about.as_ref().unwrap()["id"] == 8);
    let made = Instant::now();
    until(&mut rt, |_| made.elapsed() > Duration::from_millis(100));
    assert!(rt.state().toasts.is_empty());
}

#[test]
fn a_copy_is_listed_once_when_the_list_is_read_while_it_is_made() {
    let (backend, mut rt) = opened();
    let held = |path: Option<&'static str>| backend.lock().unwrap().holds = path;
    backend.lock().unwrap().holds_copies = true;
    rt.update(|s, a| {
        s.leave(a, Leave::Environments);
        s.copy_environment(7, "Street");
        s.do_it(a);
        s.close_question();
    });
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    held(Some("/environments?"));
    rt.update(|s, _| s.load());
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    // That list has no copy in it. The copy is made before the list comes.
    backend.lock().unwrap().holds_copies = false;
    until(&mut rt, |s| !s.toasts.is_empty());
    until(&mut rt, |_| backend.lock().unwrap().held == 2);
    held(None);
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    assert_eq!(listed(rt.state()), [(8, "Copy of Street")]);
}

fn listed(s: &App) -> Vec<(i64, &str)> {
    let Listing::Ready(list) = &s.list else { panic!("the list is read") };
    list.iter().map(|e| (e.id, e.name.as_str())).collect()
}

#[test]
fn a_copy_of_the_open_environment_waits_until_it_is_saved() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(500);
    rt.update(|s, a| {
        let board = &mut s.editor.as_mut().unwrap().diagram.board;
        board.select("building-2", false);
        board.nudge(40.0, 0.0);
        s.touched(a);
        s.copy_environment(7, "North");
        assert!(!s.can_do(), "the backend would copy the diagram as it was");
    });
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(_)));
    assert!(!rt.state().can_do());

    backend.lock().unwrap().refuses = None;
    rt.update(|s, _| s.save(false));
    until(&mut rt, App::can_do);
    assert_eq!(backend.lock().unwrap().writes, 1);
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| s.editor.as_ref().is_some_and(|e| e.id == 8));
    assert_eq!(editor(rt.state()).name, "Copy of North");
    assert_eq!(rt.state().screen, Screen::Diagram);
}

/// The Delete key on a house, with a line of the person's own to it.
fn ask_about_the_second_house(rt: &mut Runtime<App>) {
    rt.update(|s, a| {
        let end = |item, port| weft_kit::WireEnd::new(item, port);
        let board = &mut s.editor.as_mut().unwrap().diagram.board;
        assert!(board.connect(&end("building-1", "right"), &end("building-2", "left")));
        board.select("building-2", false);
        board.nudge(40.0, 0.0);
        s.touched(a);
    });
    until(rt, |s| *save_of(s) == Save::Saved);
    rt.update(|s, a| {
        let board = &mut s.editor.as_mut().unwrap().diagram.board;
        board.select("building-2", false);
        board.delete_selection();
        s.touched(a);
    });
}

fn runs_lost(s: &App) -> Option<usize> {
    match &s.question.as_ref()?.task {
        Task::Delete { runs: Loaded::Ready(n), .. } => Some(*n),
        _ => None,
    }
}

#[test]
fn a_building_is_deleted_with_what_the_diagram_had_of_it() {
    let (backend, mut rt) = opened();
    for building in [1, 2, 2] {
        backend.lock().unwrap().experiments.push(json!({ "id": 1, "name": "One",
            "building_id": building, "status": "COMPLETED", "horizon_hours": 24,
            "created_at": "2026-12-05T10:00:00" }));
    }
    ask_about_the_second_house(&mut rt);
    let on_board = |s: &App| editor(s).diagram.board.items.iter().any(|i| i.id == "building-2");
    assert!(on_board(rt.state()), "it stays until the backend has deleted it");
    until(&mut rt, |s| runs_lost(s).is_some());
    assert_eq!(runs_lost(rt.state()), Some(2));

    rt.update(|s, _| s.close_question());
    assert_eq!(backend.lock().unwrap().buildings.len(), 2, "the person said no");

    rt.update(|s, _| s.ask_to_delete(Target::Building(2)));
    until(&mut rt, App::can_do);
    let writes = backend.lock().unwrap().writes;
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |_| backend.lock().unwrap().writes > writes);
    until(&mut rt, |s| *save_of(s) == Save::Saved);
    assert!(rt.state().question.is_none() && !on_board(rt.state()));
    assert_eq!(backend.lock().unwrap().buildings.len(), 1);
    let kept = canvas(&backend);
    assert_eq!(kept["customEdges"], json!([]));
    assert_eq!(kept["nodePositions"].get("building-2"), None);
    assert_eq!(kept["buildingNodePositions"].get("2"), None);
}

#[test]
fn a_building_that_is_gone_already_can_be_deleted() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().buildings.remove(1);
    rt.update(|s, _| s.ask_to_delete(Target::Building(2)));
    until(&mut rt, App::can_do);
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| s.question.is_none());
    assert_eq!(editor(rt.state()).site.buildings.len(), 1);
}

#[test]
fn the_person_leaves_once_the_new_name_is_saved() {
    let (backend, mut rt) = opened();
    let rename = |rt: &mut Runtime<App>, name: &str| {
        rt.update(|s, a| {
            s.rename_environment();
            s.type_name(name);
            s.do_it(a);
            assert!(!s.may_leave(a, Leave::Quit), "quitting would lose the name");
            s.leave_when_saved(a, Leave::SignIn);
        });
    };
    backend.lock().unwrap().refuses = Some(500);
    rename(&mut rt, "South");
    until(&mut rt, |s| s.question.as_ref().unwrap().error.is_some());
    assert_eq!(rt.state().screen, Screen::Diagram, "why it isn't saved is to be read");

    backend.lock().unwrap().refuses = None;
    rename(&mut rt, "West");
    until(&mut rt, |s| s.screen == Screen::SignIn);
    assert_eq!(backend.lock().unwrap().about.as_ref().unwrap()["name"], "West");
}

#[test]
fn the_person_leaves_once_the_new_environment_is_made() {
    let (backend, mut rt) = start();
    rt.update(|s, a| s.sign_in(a));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.update(|s, a| {
        s.new_environment();
        s.type_name("North");
        s.do_it(a);
        s.leave_when_saved(a, Leave::SignIn);
    });
    assert_eq!(rt.state().screen, Screen::Environments);
    until(&mut rt, |s| s.screen == Screen::SignIn);
    assert_eq!(backend.lock().unwrap().about.as_ref().unwrap()["name"], "North");
}

#[test]
fn a_building_that_can_not_be_deleted_stays() {
    let (backend, mut rt) = opened();
    // Something between the app and the backend does not know the address.
    backend.lock().unwrap().refuses = Some(404);
    rt.update(|s, _| s.ask_to_delete(Target::Building(1)));
    until(&mut rt, App::can_do);
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| s.question.as_ref().unwrap().error.is_some());
    rt.update(|s, _| s.close_question());
    backend.lock().unwrap().refuses = None;

    rt.update(|s, _| s.ask_to_delete(Target::Building(1)));
    until(&mut rt, App::can_do);
    backend.lock().unwrap().refuses = Some(500);
    rt.update(|s, a| s.do_it(a));
    until(&mut rt, |s| s.question.as_ref().unwrap().error.is_some());
    assert_eq!(rt.state().question.as_ref().unwrap().error.as_deref(), Some("Not now."));
    assert_eq!(editor(rt.state()).site.buildings.len(), 2);

    // Nor while the diagram is not saved.
    rt.update(|s, _| s.close_question());
    move_house(&mut rt, 40.0);
    until(&mut rt, |s| matches!(save_of(s), Save::Failed(_)));
    rt.update(|s, _| s.ask_to_delete(Target::Building(1)));
    for _ in 0..50 {
        rt.advance(0.016);
        rt.frame();
        std::thread::sleep(Duration::from_millis(2));
    }
    assert!(!rt.state().can_do());
}

fn answered(rt: &mut Runtime<App>) {
    rt.update(|s, a| {
        assert!(s.can_do());
        s.do_it(a);
    });
    until(rt, |s| s.question.as_ref().is_none_or(|q| !q.sending));
}

/// The name of each community and the houses in it, as the app shows them.
fn communities(s: &App) -> Vec<(String, Vec<i64>)> {
    let all = editor(s).site.communities.iter();
    all.map(|c| (c.name.clone(), c.building_ids.clone())).collect()
}

#[test]
fn a_community_is_made_changed_and_deleted() {
    let (backend, mut rt) = opened();
    rt.update(|s, _| s.edit(|e| e.panel.listed = true));
    press(&mut rt, "add-community");
    rt.update(|s, _| {
        s.type_name(" North ");
        assert!(!s.can_do(), "a new one has a building");
    });
    press(&mut rt, "member-1");
    press(&mut rt, "member-2");
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert_eq!(communities(rt.state()), [("North".into(), vec![1, 2])]);

    // A house is in one community: the second takes it from the first.
    press(&mut rt, "add-community");
    rt.update(|s, _| s.type_name("South"));
    press(&mut rt, "member-2");
    answered(&mut rt);
    assert_eq!(communities(rt.state()), [("North".into(), vec![1]), ("South".into(), vec![2])]);

    press(&mut rt, "community-1");
    press(&mut rt, "member-1");
    rt.update(|s, _| {
        let Some(Task::Community { capacity, .. }) = s.question.as_mut().map(|q| &mut q.task)
        else {
            panic!("the community is asked about");
        };
        assert_eq!(capacity.value(), 500.0);
        capacity.set(250.0);
    });
    answered(&mut rt);
    let kept = json!({ "id": 1, "name": "North", "transformer_capacity_kw": 250.0,
        "building_ids": [] });
    assert_eq!(backend.lock().unwrap().communities[0], kept);

    // A number that is half typed goes with the dialog.
    press(&mut rt, "community-1");
    rt.update(|_, a| a.focus("community-capacity:field"));
    rt.frame();
    rt.type_text("9");
    rt.update(|s, _| s.close_question());

    // Its own experiments go with it, and those of its buildings stay.
    for (building, community) in [(None, Some(1)), (Some(1), None), (None, Some(2))] {
        backend.lock().unwrap().experiments.push(json!({ "id": 1, "name": "One",
            "building_id": building, "lec_id": community, "status": "COMPLETED",
            "horizon_hours": 24, "created_at": "2026-12-05T10:00:00" }));
    }
    press(&mut rt, "delete-community-1");
    until(&mut rt, |s| runs_lost(s).is_some());
    assert_eq!(runs_lost(rt.state()), Some(1));
    answered(&mut rt);
    assert_eq!(communities(rt.state()), [("South".into(), vec![2])]);
    assert_eq!(backend.lock().unwrap().communities.len(), 1);
    assert_eq!(editor(rt.state()).site.buildings.len(), 2);
}

#[test]
fn a_community_keeps_what_was_changed_elsewhere() {
    let (backend, mut rt) = opened();
    rt.update(|s, _| {
        s.edit(|e| e.panel.listed = true);
        s.ask_about_community(None);
        s.type_name("North");
        s.pick_member(1);
    });
    answered(&mut rt);
    let members = |ids: &[i64]| backend.lock().unwrap().communities[0]["building_ids"] = json!(ids);

    // The second house was put in by somebody else.
    members(&[1, 2]);
    press(&mut rt, "community-1");
    rt.update(|s, _| s.type_name("South"));
    answered(&mut rt);
    assert_eq!(communities(rt.state()), [("South".into(), vec![1, 2])]);

    // And the first one was taken out.
    members(&[2]);
    press(&mut rt, "community-1");
    press(&mut rt, "member-2");
    answered(&mut rt);
    assert_eq!(communities(rt.state()), [("South".into(), vec![])]);

    // A site without buildings may still have a community.
    rt.update(|s, _| s.edit(|e| e.site.buildings.clear()));
    press(&mut rt, "delete-community-1");
    until(&mut rt, App::can_do);
    answered(&mut rt);
    assert!(communities(rt.state()).is_empty());
}

#[test]
fn a_community_that_is_half_made_is_not_made_twice() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().barred = Some(2);
    rt.update(|s, _| {
        s.ask_about_community(None);
        s.type_name("North");
        s.pick_member(1);
        s.pick_member(2);
    });
    answered(&mut rt);
    let why = rt.state().question.as_ref().unwrap().error.as_deref();
    assert_eq!(why, Some("Building not found"));
    assert_eq!(communities(rt.state()), [("North".into(), vec![1])]);

    // The person takes the first house, which is in it by now, out again.
    backend.lock().unwrap().barred = None;
    rt.update(|s, _| s.pick_member(1));
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert_eq!(communities(rt.state()), [("North".into(), vec![2])]);
    assert_eq!(backend.lock().unwrap().communities.len(), 1);
}

#[test]
fn a_building_that_was_taken_out_of_a_half_saved_community_can_be_put_back() {
    let (backend, mut rt) = opened();
    rt.update(|s, _| {
        s.ask_about_community(None);
        s.type_name("North");
        s.pick_member(1);
        s.pick_member(2);
    });
    answered(&mut rt);
    backend.lock().unwrap().barred = Some(2);
    rt.update(|s, _| {
        s.ask_about_community(Some(1));
        s.pick_member(1);
        s.pick_member(2);
    });
    answered(&mut rt);
    assert_eq!(communities(rt.state()), [("North".into(), vec![2])]);

    backend.lock().unwrap().barred = None;
    rt.update(|s, _| s.pick_member(1));
    answered(&mut rt);
    assert_eq!(communities(rt.state()), [("North".into(), vec![1])]);
}

#[test]
fn a_number_above_a_thousand_is_kept_as_it_is_shown_and_typed() {
    let (_backend, mut rt) = opened();
    rt.set_system_locales(vec!["en-US".into()]);
    rt.update(|s, _| {
        s.ask_about_community(None);
        let Some(Task::Community { capacity, .. }) = s.question.as_mut().map(|q| &mut q.task)
        else {
            panic!("no community is asked about");
        };
        capacity.set(1500.0);
    });
    let capacity = |s: &App| match &s.question.as_ref().unwrap().task {
        Task::Community { capacity, .. } => capacity.clone(),
        _ => panic!("no community is asked about"),
    };
    let enter = |rt: &mut Runtime<App>| {
        rt.frame();
        rt.update(|_, a| a.focus("community-capacity:field"));
        rt.frame();
        rt.key_down(&KeyEvent::new("Enter"));
        rt.frame();
    };
    enter(&mut rt);
    assert_eq!(capacity(rt.state()).value(), 1500.0);
    rt.update(|s, _| {
        if let Some(Task::Community { capacity, .. }) = s.question.as_mut().map(|q| &mut q.task) {
            capacity.apply(NumberEvent::Edit("1,600".into()));
        }
    });
    enter(&mut rt);
    let now = capacity(rt.state());
    assert_eq!((now.value(), now.draft()), (1600.0, None));

    type_in(&mut rt, Field::Area, "1.200,5");
    assert_eq!(editor(rt.state()).building(1).unwrap().floor_area_m2, Some(1200.5));
}

#[test]
fn a_community_whose_answer_is_lost_is_shown_when_it_was_made() {
    let (backend, mut rt) = opened();
    rt.update(|s, _| {
        s.ask_about_community(None);
        s.type_name("North");
        s.pick_member(1);
    });
    backend.lock().unwrap().silent = true;
    answered(&mut rt);
    let why = rt.state().question.as_ref().unwrap().error.clone().unwrap();
    assert!(why.contains("may have been made"), "{why}");
    until(&mut rt, |s| communities(s) == [("North".into(), vec![])]);
}

fn change(kind: &str, of: i64) -> Value {
    json!({ "id": format!("{kind}-{of}"), "category": kind, "action": "ran", "object_type": kind,
        "object_id": of, "object_name": "Run", "environment_id": 7,
        "occurred_at": "2026-12-05T10:00:00Z" })
}

fn log_read(rt: &mut Runtime<App>) {
    until(rt, |s| matches!(s.activity.log, Loaded::Ready(_)) && !s.activity.reading);
}

#[test]
fn the_log_is_read_by_page_and_by_what_is_chosen() {
    let (backend, mut rt) = opened();
    let asked = || backend.lock().unwrap().asked.last().cloned().unwrap();
    backend.lock().unwrap().changes = (0..60).map(|i| change("dataset", i)).collect();
    rt.update(|s, a| s.leave_when_saved(a, Leave::Activity));
    log_read(&mut rt);
    assert_eq!(asked(), "skip=0&limit=25");
    rt.update(|s, _| s.turn_to(1));
    log_read(&mut rt);
    assert_eq!(asked(), "skip=25&limit=25");

    // The page that is asked for is gone with what was on it.
    backend.lock().unwrap().changes.truncate(20);
    rt.update(|s, _| s.turn_to(2));
    log_read(&mut rt);
    assert_eq!(rt.state().activity.page, 0);

    rt.update(|s, a| {
        s.turn_to(1);
        s.narrow(|x| (x.kind, x.environment) = (Some(1), Some(7)));
        s.look_for(a, " Café & co ".into());
    });
    until(&mut rt, |_| asked().contains("&q="));
    log_read(&mut rt);
    assert_eq!(
        asked(),
        "skip=0&limit=25&category=simulation&environment_id=7&q=Caf%C3%A9%20%26%20co"
    );
}

#[test]
fn the_log_opens_an_experiment_in_its_environment_once_the_diagram_is_saved() {
    let (backend, mut rt) = opened();
    {
        let mut b = backend.lock().unwrap();
        b.changes = vec![change("simulation", 2), change("dataset", 1)];
        b.experiments = vec![done(1, "One"), done(2, "Two")];
    }
    move_house(&mut rt, 40.0);
    press(&mut rt, "activity");
    log_read(&mut rt);
    assert_eq!(backend.lock().unwrap().writes, 1, "the diagram is saved first");
    press(&mut rt, "change-simulation-2");
    until(&mut rt, |s| {
        s.editor.as_ref().is_some_and(|e| e.experiments.chosen().is_some_and(|one| one.id == 2))
    });
}

#[test]
fn a_late_answer_to_the_log_is_dropped() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().changes = (0..30).map(|i| change("dataset", i)).collect();
    rt.update(|s, a| s.leave_when_saved(a, Leave::Activity));
    log_read(&mut rt);
    backend.lock().unwrap().holds = Some("skip=25&");
    rt.update(|s, _| s.turn_to(1));
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    rt.update(|s, _| s.turn_to(0));
    log_read(&mut rt);
    backend.lock().unwrap().holds = None;
    let sent = Instant::now();
    until(&mut rt, |_| sent.elapsed() > Duration::from_millis(100));
    let Loaded::Ready(log) = &rt.state().activity.log else { panic!("the log is read") };
    assert_eq!(log.days[0].changes.len(), 25, "this is the first page");
}

#[test]
fn a_log_that_could_not_be_read_is_read_again_and_ends_with_the_session() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(500);
    rt.update(|s, a| {
        s.load();
        s.leave(a, Leave::Activity);
    });
    until(&mut rt, |s| {
        matches!(s.activity.log, Loaded::Failed(_)) && matches!(s.list, Listing::Failed(_))
    });
    backend.lock().unwrap().refuses = None;
    rt.update(|s, _| s.refresh_activity());
    log_read(&mut rt);
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));

    backend.lock().unwrap().refuses = Some(401);
    rt.update(|s, _| s.read_activity());
    until(&mut rt, |s| s.screen == Screen::SignIn);
}

#[test]
fn changes_are_chosen_by_the_environments_there_are_now() {
    let (backend, mut rt) = opened();
    rt.update(|s, a| s.leave_when_saved(a, Leave::Activity));
    log_read(&mut rt);
    until(&mut rt, |s| !s.listing);
    {
        let mut b = backend.lock().unwrap();
        b.about = Some(json!({ "name": "Avenue", "status": "DRAFT" }));
        b.holds = Some("/environments?");
    }
    rt.update(|s, _| {
        s.narrow(|x| x.environment = Some(7));
        s.refresh_activity();
    });
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    assert_eq!(listed(rt.state()), [(7, "Street")], "the old list stays until then");
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| !s.listing);
    assert_eq!(listed(rt.state()), [(7, "Avenue")]);
    assert_eq!(rt.state().activity.environment, Some(7));

    backend.lock().unwrap().about = None;
    rt.update(|s, _| s.refresh_activity());
    until(&mut rt, |s| !s.listing);
    assert_eq!(rt.state().activity.environment, None, "it was deleted");
    log_read(&mut rt);
    assert_eq!(backend.lock().unwrap().asked.last().unwrap(), "skip=0&limit=25");
}

fn file(id: i64, name: &str) -> Value {
    json!({ "id": id, "name": name, "description": null, "category": "DEMAND",
        "file_type": "CSV", "file_size_bytes": 2048, "row_count": 8760,
        "metadata_": { "first_date": "2024-01-01 00:00", "last_date": "2024-12-31 23:00" },
        "created_at": format!("2026-12-0{id}T10:00:00") })
}

fn datasets_read(rt: &mut Runtime<App>) {
    until(rt, |s| matches!(s.datasets.all, Loaded::Ready(_)) && !s.datasets.reading);
}

fn names(s: &App) -> Vec<&str> {
    s.datasets.found().iter().map(|d| d.name.as_str()).collect()
}

fn first_rows(s: &App) -> Option<&Vec<Vec<String>>> {
    match &s.datasets.preview {
        Loaded::Ready(preview) => Some(&preview.rows),
        _ => None,
    }
}

#[test]
fn a_dataset_is_looked_at_and_is_deleted_when_nothing_uses_it() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv"), file(2, "new.csv")];
    press(&mut rt, "datasets");
    datasets_read(&mut rt);
    assert_eq!(names(rt.state()), ["new.csv", "old.csv"], "the newest is first");
    press(&mut rt, "dataset-1");
    until(&mut rt, |s| first_rows(s).is_some());
    assert_eq!(first_rows(rt.state()).unwrap(), &[["00:00", "1.5"]], "in the order of the columns");
    let dates = rt.state().datasets.chosen().unwrap().dates();
    assert_eq!(dates, Some(("2024-01-01 00:00", "2024-12-31 23:00")));

    let uses = |names: &[Option<&str>]| {
        let all = names.iter().enumerate();
        let all = all.map(
            |(i, name)| json!({ "entity_type": "forecast_task", "entity_id": i, "name": name }),
        );
        backend.lock().unwrap().uses = all.collect();
    };
    for (used, said) in [
        (vec![Some("Roof")], "It is used by Roof."),
        (vec![Some("Roof"), None], "It is used by Roof and forecast task 1."),
        (vec![Some("Roof"); 5], "It is used by Roof, Roof, Roof and 2 more."),
    ] {
        uses(&used);
        rt.update(|s, _| s.ask_to_delete_dataset());
        answered(&mut rt);
        let why = rt.state().question.as_ref().unwrap().error.as_deref();
        assert_eq!(why, Some(said));
    }
    assert_eq!(names(rt.state()).len(), 2);

    uses(&[]);
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert_eq!(rt.state().datasets.chosen, None, "the list is shown again");
    assert_eq!(names(rt.state()), ["new.csv"]);
}

#[test]
fn a_dataset_whose_deletion_was_not_answered_can_be_deleted_again() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv")];
    rt.update(|s, a| s.open_dataset(a, 1));
    datasets_read(&mut rt);
    until(&mut rt, |s| first_rows(s).is_some());
    rt.update(|s, _| s.ask_to_delete_dataset());
    backend.lock().unwrap().silent = true;
    answered(&mut rt);
    assert!(rt.state().question.as_ref().unwrap().error.is_some());
    // The backend has it no more by now.
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert!(names(rt.state()).is_empty());
}

#[test]
fn a_deleted_dataset_does_not_come_back_with_a_list_read_before() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv"), file(2, "new.csv")];
    rt.update(|s, a| s.open_dataset(a, 1));
    datasets_read(&mut rt);
    backend.lock().unwrap().holds = Some("GET /api/v1/datasets");
    rt.update(|s, _| s.read_datasets());
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    rt.update(|s, _| s.ask_to_delete_dataset());
    answered(&mut rt);
    backend.lock().unwrap().holds = None;
    datasets_read(&mut rt);
    assert_eq!(names(rt.state()), ["new.csv"]);
}

/// An empty place for the files of one test.
fn folder(name: &str) -> PathBuf {
    let folder = std::env::temp_dir().join(format!("ezcross-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&folder);
    fs::create_dir(&folder).unwrap();
    folder
}

#[test]
fn a_file_is_uploaded_with_what_is_said_of_it_and_is_looked_at() {
    let folder = folder("upload");
    let csv = folder.join("Roof \"PV\" 2025.csv");
    fs::write(&csv, "time,kW\n00:00,2.5\n").unwrap();
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv")];
    rt.update(|s, a| s.leave(a, Leave::Datasets));
    datasets_read(&mut rt);
    rt.update(|s, _| s.ask_to_upload());
    assert!(!rt.state().can_do(), "there is no file yet");
    rt.update(|s, a| {
        s.take_files(a, std::slice::from_ref(&csv));
        let upload = s.upload().expect("the person is asked for a file");
        assert_eq!((&*upload.name, upload.kind), ("Roof \"PV\" 2025", 1));
        s.type_name("Roof");
        s.type_about("  From the meter ");
    });
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert_eq!(rt.state().datasets.chosen, Some(9));
    assert_eq!(names(rt.state()), ["made.csv", "old.csv"]);

    let form = std::mem::take(&mut backend.lock().unwrap().form);
    let mark = form.lines().next().unwrap();
    let part = |about: &str, what: &str| {
        format!("{mark}\r\ncontent-disposition: form-data; {about}\r\n\r\n{what}\r\n")
    };
    let wanted = [
        part("name=\"name\"", "Roof"),
        part("name=\"category\"", "PV"),
        part("name=\"description\"", "From the meter"),
        part("name=\"file\"; filename=\"Roof %22PV%22 2025.csv\"", "time,kW\n00:00,2.5\n"),
        format!("{mark}--\r\n"),
    ];
    assert_eq!(form, wanted.concat());
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn a_file_that_the_backend_does_not_take_is_refused_before_it_is_sent() {
    let folder = folder("refused");
    let (csv, text, large) =
        (folder.join("a.CSV"), folder.join("notes.txt"), folder.join("large.csv"));
    fs::write(&csv, "a").unwrap();
    fs::write(&text, "a").unwrap();
    fs::File::create(&large).unwrap().set_len(50 * 1024 * 1024 + 1).unwrap();
    fs::create_dir(folder.join("folder.csv")).unwrap();
    let (_backend, mut rt) = opened();
    rt.update(|s, _| s.ask_to_upload());
    for (files, said) in [
        (vec![text], "Choose a CSV or a JSON file."),
        (vec![large], "The file is larger than 50 MB."),
        (vec![folder.join("folder.csv")], "Choose a file, not a folder."),
        (vec![csv.clone(), csv.clone()], "Choose one file at a time."),
    ] {
        rt.update(|s, a| s.take_files(a, &files));
        assert_eq!(rt.state().question.as_ref().unwrap().error.as_deref(), Some(said));
        assert!(!rt.state().can_do());
    }
    rt.update(|s, a| s.take_files(a, &[csv]));
    assert_eq!(rt.state().question.as_ref().unwrap().error, None);
    assert!(rt.state().can_do());
    rt.update(|s, a| s.drop_file(a));
    assert!(!rt.state().can_do());
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn an_upload_without_an_answer_is_looked_for_in_the_list() {
    let folder = folder("silent");
    let csv = folder.join("load.csv");
    fs::write(&csv, "a").unwrap();
    let (backend, mut rt) = opened();
    rt.update(|s, a| s.leave(a, Leave::Datasets));
    datasets_read(&mut rt);
    rt.update(|s, a| {
        s.ask_to_upload();
        s.take_files(a, &[csv]);
    });
    backend.lock().unwrap().silent = true;
    answered(&mut rt);
    datasets_read(&mut rt);
    assert!(rt.state().question.as_ref().unwrap().error.is_some());
    assert_eq!(names(rt.state()), ["made.csv"]);
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn the_file_of_a_dataset_is_saved_and_a_refusal_leaves_what_was_there() {
    let folder = folder("download");
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv")];
    rt.update(|s, a| s.open_dataset(a, 1));
    datasets_read(&mut rt);
    until(&mut rt, |s| first_rows(s).is_some());
    let to = folder.join("mine.csv");
    fs::write(&to, "what was there").unwrap();
    let save = |rt: &mut Runtime<App>| {
        let paths = vec![to.clone()];
        let choice = FileChoice { tag: "1".into(), kind: PanelKind::Save, paths };
        rt.update(|s, a| s.file_chosen(a, &choice));
        assert_eq!(rt.state().datasets.saving, Some(1));
        until(rt, |s| s.datasets.saving.is_none());
        fs::read_to_string(&to).unwrap()
    };
    backend.lock().unwrap().refuses = Some(500);
    assert_eq!(save(&mut rt), "what was there");
    backend.lock().unwrap().refuses = None;
    assert_eq!(save(&mut rt), "time,kW\n00:00,2.5\n");
    assert_eq!(fs::read_dir(&folder).unwrap().count(), 1, "nothing else is left there");

    fs::write(&to, "what was there").unwrap();
    rt.update(|s, _| s.toasts.clear());
    backend.lock().unwrap().breaks = true;
    assert_eq!(save(&mut rt), "what was there");
    rt.frame();
    let shown = rt.tree().to_string();
    assert!(shown.contains("The connection was lost"), "the disk is not to blame");
    assert_eq!(fs::read_dir(&folder).unwrap().count(), 1);
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn an_upload_goes_on_without_its_dialog_and_the_app_asks_before_it_ends() {
    let folder = folder("goes-on");
    let csv = folder.join("load.csv");
    fs::write(&csv, "a").unwrap();
    let (backend, mut rt) = opened();
    rt.update(|s, a| s.leave(a, Leave::Datasets));
    datasets_read(&mut rt);
    backend.lock().unwrap().holds = Some("POST /api/v1/datasets");
    let send = |rt: &mut Runtime<App>| {
        let held = backend.lock().unwrap().held;
        rt.update(|s, a| {
            s.ask_to_upload();
            s.take_files(a, std::slice::from_ref(&csv));
            s.do_it(a);
        });
        until(rt, |_| backend.lock().unwrap().held > held);
    };
    let asks = |s: &App| matches!(s.question.as_ref().map(|q| &q.task), Some(Task::Stop { .. }));
    send(&mut rt);
    rt.update(|s, a| {
        s.close_question();
        assert!(s.question.is_none(), "the person does not have to wait");
        assert!(s.may_leave(a, Leave::Activity));
        assert!(!s.may_leave(a, Leave::Quit), "quitting would lose the file");
        assert!(asks(s));
    });
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| !s.toasts.is_empty());
    assert!(rt.state().question.is_none(), "there is nothing to lose any more");
    assert_eq!(names(rt.state()), ["made.csv"]);
    assert_eq!(rt.state().datasets.chosen, None, "the person stays where they are");
    assert!(rt.update(|s, a| s.may_leave(a, Leave::Quit)));

    backend.lock().unwrap().holds = Some("POST /api/v1/datasets");
    send(&mut rt);
    rt.update(|s, a| {
        assert!(!s.may_leave(a, Leave::Close));
        s.do_it(a);
        assert!(s.may_leave(a, Leave::Close), "the person said so");
    });
    backend.lock().unwrap().holds = None;
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn the_app_asks_before_it_ends_while_a_file_is_saved() {
    let folder = folder("quits");
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv")];
    rt.update(|s, a| s.open_dataset(a, 1));
    datasets_read(&mut rt);
    until(&mut rt, |s| first_rows(s).is_some());
    backend.lock().unwrap().holds = Some("/datasets/1/download");
    let paths = vec![folder.join("mine.csv")];
    let choice = FileChoice { tag: "1".into(), kind: PanelKind::Save, paths };
    rt.update(|s, a| {
        s.file_chosen(a, &choice);
        assert!(!s.may_leave(a, Leave::Quit), "quitting would lose the file");
        s.close_question();
    });
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| s.datasets.saving.is_none());
    assert!(rt.update(|s, a| s.may_leave(a, Leave::Quit)));
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn a_building_gets_a_profile_from_a_file_or_a_dataset() {
    let folder = folder("profile");
    let [good, short, wrong] = [("good.csv", "a year"), ("short.csv", "short"), ("plan.pdf", "")]
        .map(|(name, what)| {
            let file = folder.join(name);
            fs::write(&file, what).unwrap();
            file
        });
    let (backend, mut rt) = opened();
    {
        let mut b = backend.lock().unwrap();
        b.profiles = vec![json!({ "kind": "demand", "year": 2024, "row_count": 8760 })];
        let mut sun = file(2, "sun.csv");
        sun["category"] = "PV".into();
        let mut plan = file(3, "plan.json");
        plan["file_type"] = "JSON".into();
        b.datasets = vec![file(1, "load.csv"), sun, plan];
    }
    let years = |s: &App, kind| s.editor.as_ref().unwrap().years(1, kind);
    rt.update(|s, _| s.choose(Some(1)));
    until(&mut rt, |s| years(s, ProfileKind::Demand).is_some());
    assert_eq!(years(rt.state(), ProfileKind::Demand), Some(vec![2024]));
    assert_eq!(years(rt.state(), ProfileKind::Pv), Some(vec![]));

    let choose = |rt: &mut Runtime<App>, file: &Path| {
        let paths = vec![file.to_path_buf()];
        let choice = FileChoice { tag: PANEL.into(), kind: PanelKind::Open, paths };
        rt.update(|s, a| {
            s.toasts.clear();
            s.browse_profile(a, 1, ProfileKind::Demand);
            s.file_chosen(a, &choice);
        });
        until(rt, |s| !s.toasts.is_empty());
        rt.tree().to_string()
    };
    assert!(choose(&mut rt, &wrong).contains("Choose a CSV file."));
    assert!(choose(&mut rt, &short).contains("Expected 8,760 hours, found 2."));
    assert_eq!(years(rt.state(), ProfileKind::Demand), Some(vec![2024]), "it stays as it was");
    assert!(choose(&mut rt, &good).contains("for 2025"));
    assert!(backend.lock().unwrap().form.contains("filename=\"good.csv\"\r\n\r\na year\r\n"));
    choose(&mut rt, &good);
    until(&mut rt, |s| years(s, ProfileKind::Demand) == Some(vec![2025, 2024]));

    rt.update(|s, _| s.pick_profile(Some(ProfileKind::Pv)));
    let from = |s: &App| -> Vec<i64> {
        let e = s.editor.as_ref().unwrap();
        e.profile_datasets(ProfileKind::Pv).map(|d| d.id).collect()
    };
    until(&mut rt, |s| !from(s).is_empty());
    assert_eq!(from(rt.state()), [2], "only the CSV files of PV");
    rt.update(|s, _| s.set_profile(1, ProfileKind::Pv, Source::Dataset(2)));
    until(&mut rt, |s| years(s, ProfileKind::Pv) == Some(vec![2025]));
    assert!(backend.lock().unwrap().form.contains("time,kW\n00:00,2.5\n"));
    fs::remove_dir_all(folder).unwrap();
}

#[test]
fn a_profile_is_saved_when_the_person_opens_something_else_meanwhile() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "load.csv")];
    backend.lock().unwrap().holds = Some("POST /api/v1/buildings/1/profiles/demand");
    rt.update(|s, a| {
        s.set_profile(1, ProfileKind::Demand, Source::Dataset(1));
        assert!(!s.may_leave(a, Leave::Quit), "quitting would lose the file");
        s.close_question();
        s.leave(a, Leave::Datasets);
    });
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| !s.toasts.is_empty());
    assert!(rt.tree().to_string().contains("Profile saved"));
}

#[test]
fn a_profile_that_was_saved_is_shown_when_the_person_came_back_or_heard_nothing() {
    let (backend, mut rt) = opened();
    let years = |s: &App| s.editor.as_ref()?.years(1, ProfileKind::Demand);
    let file = folder("lost").join("load.csv");
    std::fs::write(&file, "demand_kw\n1\n").unwrap();
    let save = |rt: &mut Runtime<App>| {
        rt.update(|s, _| s.set_profile(1, ProfileKind::Demand, Source::File(file.clone())));
    };
    backend.lock().unwrap().holds = Some("POST /api/v1/buildings/1/profiles/demand");
    save(&mut rt);
    rt.update(|s, a| s.leave(a, Leave::Environments));
    until(&mut rt, |s| matches!(s.list, Listing::Ready(_)));
    rt.update(|s, _| s.open(7));
    until(&mut rt, |s| s.editor.as_ref().is_some_and(|e| !e.fit));
    rt.update(|s, _| s.choose(Some(1)));
    until(&mut rt, |s| years(s).is_some());
    assert!(rt.state().filling.is_some(), "it can not be saved a second time");
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| s.filling.is_none() && years(s) == Some(vec![2025]));

    backend.lock().unwrap().profiles.clear();
    rt.update(|s, _| {
        s.toasts.clear();
        s.ask_profiles(1);
    });
    until(&mut rt, |s| years(s) == Some(vec![]));
    backend.lock().unwrap().silent = true;
    save(&mut rt);
    until(&mut rt, |s| years(s) == Some(vec![2025]));
    assert!(rt.tree().to_string().contains("The change was not confirmed"));
}

#[test]
fn signing_out_asks_first_while_a_file_is_sent() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "load.csv")];
    backend.lock().unwrap().holds = Some("POST /api/v1/buildings/1/profiles/demand");
    rt.update(|s, a| {
        s.set_profile(1, ProfileKind::Demand, Source::Dataset(1));
        s.leave_when_saved(a, Leave::SignIn);
    });
    rt.frame();
    assert_eq!(rt.state().screen, Screen::Diagram);
    assert!(rt.tree().to_string().contains("Sign out now?"));
    rt.update(|s, a| s.do_it(a));
    assert_eq!(rt.state().screen, Screen::SignIn);
    assert!(rt.update(|s, a| s.may_leave(a, Leave::Quit)), "the person said so");
    backend.lock().unwrap().holds = None;
}

#[test]
fn the_question_goes_when_the_file_is_there_after_the_session_ended() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "load.csv")];
    backend.lock().unwrap().holds = Some("POST /api/v1/buildings/1/profiles/demand");
    rt.update(|s, a| {
        s.set_profile(1, ProfileKind::Demand, Source::Dataset(1));
        s.session_ended(a);
        assert!(!s.may_leave(a, Leave::Quit));
        assert!(s.question.is_some());
    });
    backend.lock().unwrap().holds = None;
    until(&mut rt, |s| s.question.is_none());
    assert!(rt.update(|s, a| s.may_leave(a, Leave::Quit)));
}

#[test]
fn a_file_without_column_names_has_no_rows_to_show() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "no-header.csv")];
    rt.update(|s, a| s.open_dataset(a, 1));
    datasets_read(&mut rt);
    until(&mut rt, |s| first_rows(s).is_some());
    rt.frame();
    assert!(rt.rect_of("preview-empty").is_some());
}

#[test]
fn the_rows_of_the_dataset_that_was_left_are_dropped() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().datasets = vec![file(1, "old.csv"), file(2, "new.csv")];
    rt.update(|s, a| s.leave_when_saved(a, Leave::Datasets));
    datasets_read(&mut rt);
    backend.lock().unwrap().holds = Some("/datasets/1/");
    rt.update(|s, _| s.look_at_dataset(1));
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    rt.update(|s, _| s.look_at_dataset(2));
    until(&mut rt, |s| first_rows(s).is_some());
    backend.lock().unwrap().holds = None;
    let sent = Instant::now();
    until(&mut rt, |_| sent.elapsed() > Duration::from_millis(100));
    assert_eq!(first_rows(rt.state()).unwrap(), &[["00:00", "2.5"]]);
}

#[test]
fn datasets_that_could_not_be_read_are_read_again_and_end_with_the_session() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(500);
    rt.update(|s, a| s.leave_when_saved(a, Leave::Datasets));
    until(&mut rt, |s| matches!(s.datasets.all, Loaded::Failed(_)));
    backend.lock().unwrap().refuses = None;
    rt.update(|s, _| s.read_datasets());
    datasets_read(&mut rt);
    backend.lock().unwrap().refuses = Some(401);
    rt.update(|s, _| s.read_datasets());
    until(&mut rt, |s| s.screen == Screen::SignIn);
}

#[test]
fn the_log_opens_a_dataset_and_says_when_it_is_gone() {
    let (backend, mut rt) = opened();
    {
        let mut b = backend.lock().unwrap();
        b.changes = vec![change("dataset", 1), change("dataset", 9)];
        b.datasets = vec![file(1, "old.csv")];
    }
    let mut open = |key: &str| {
        rt.update(|s, a| s.leave_when_saved(a, Leave::Activity));
        log_read(&mut rt);
        press(&mut rt, key);
        datasets_read(&mut rt);
        rt.frame();
        let gone = rt.rect_of("dataset-gone").is_some();
        (rt.state().datasets.chosen().map(|d| d.id), gone)
    };
    assert_eq!(open("change-dataset-1"), (Some(1), false));
    assert_eq!(open("change-dataset-9"), (None, true));
}

fn plan(id: i64, name: &str) -> Value {
    json!({ "id": id, "owner_id": 1, "name": name, "template_config": { "service": "forecasting" },
        "cron_expression": "0 6 * * *", "interval_seconds": null, "enabled": true,
        "next_run_at": "2026-12-06T06:00:00Z", "created_at": "2026-12-01T10:00:00Z",
        "recent_runs": [{ "id": 40 + id, "status": "completed", "created_at": "",
            "duration_sec": 3.5, "metrics": { "rmse": 0.5, "r2": null }, "error_message": null }] })
}

fn schedules_read(rt: &mut Runtime<App>) {
    until(rt, |s| matches!(s.schedules.all, Loaded::Ready(_)) && !s.schedules.reading);
}

/// The name of each schedule, whether it is active, and how many runs are known of it.
fn plans(s: &App) -> Vec<(&str, bool, usize)> {
    s.schedules.found().iter().map(|d| (d.name.as_str(), d.enabled, d.runs.len())).collect()
}

#[test]
fn a_schedule_is_paused_and_resumed_and_keeps_its_runs() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().schedules = vec![plan(2, "New"), plan(1, "Old")];
    press(&mut rt, "schedules");
    schedules_read(&mut rt);
    press(&mut rt, "schedule-1");
    for active in [false, true] {
        press(&mut rt, "pause-schedule");
        until(&mut rt, |s| s.schedules.changing.is_none());
        assert_eq!(plans(rt.state()), [("New", true, 1), ("Old", active, 1)]);
        assert_eq!(backend.lock().unwrap().schedules[1]["enabled"], active);
    }
}

/// How the runs of the schedule that is looked at go, the newest first.
fn states_of_runs(s: &App) -> Vec<&str> {
    s.schedules.chosen().unwrap().runs.iter().map(|run| run.status.as_str()).collect()
}

#[test]
fn a_schedule_runs_now_once_and_is_followed_until_that_run_is_over() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().schedules = vec![plan(1, "Old")];
    rt.update(|s, a| s.open_schedule(a, 1));
    schedules_read(&mut rt);
    backend.lock().unwrap().holds = Some("GET /api/v1/schedules");
    for _ in 0..2 {
        rt.update(|s, _| s.run_schedule_now());
    }
    until(&mut rt, |s| s.schedules.starting.is_none());
    assert_eq!(states_of_runs(rt.state()), ["queued", "completed"], "before the list is read");
    rt.update(|s, _| s.run_schedule_now());
    assert_eq!(rt.state().schedules.starting, None, "the run before is under way");
    backend.lock().unwrap().holds = None;
    schedules_read(&mut rt);
    assert_eq!(states_of_runs(rt.state()), ["queued", "completed"]);

    // The backend can be away for a moment.
    backend.lock().unwrap().refuses = Some(500);
    until(&mut rt, |s| s.schedules.following);
    until(&mut rt, |s| !s.schedules.reading);
    assert_eq!(states_of_runs(rt.state()), ["queued", "completed"]);
    {
        let mut b = backend.lock().unwrap();
        b.refuses = None;
        b.schedules[0]["recent_runs"][0]["status"] = "completed".into();
    }
    until(&mut rt, |s| states_of_runs(s) == ["completed", "completed"]);
}

#[test]
fn a_run_that_was_made_elsewhere_is_said_and_shown() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().schedules = vec![plan(1, "Old")];
    rt.update(|s, a| s.open_schedule(a, 1));
    schedules_read(&mut rt);
    backend.lock().unwrap().schedules[0]["recent_runs"][0]["status"] = "queued".into();
    rt.update(|s, _| s.run_schedule_now());
    until(&mut rt, |s| s.schedules.starting.is_none());
    schedules_read(&mut rt);
    assert_eq!((states_of_runs(rt.state()), rt.state().toasts.len()), (vec!["queued"], 1));
}

#[test]
fn a_schedule_is_shown_as_the_backend_has_it_when_its_change_was_not_answered() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().schedules = vec![plan(1, "Old")];
    rt.update(|s, a| s.open_schedule(a, 1));
    schedules_read(&mut rt);
    backend.lock().unwrap().silent = true;
    rt.update(|s, _| s.pause_or_resume());
    until(&mut rt, |s| s.schedules.changing.is_none());
    schedules_read(&mut rt);
    assert_eq!(plans(rt.state()), [("Old", false, 1)]);
}

#[test]
fn a_paused_schedule_is_not_active_again_with_a_list_read_before() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().schedules = vec![plan(1, "Old")];
    rt.update(|s, a| s.open_schedule(a, 1));
    schedules_read(&mut rt);
    backend.lock().unwrap().holds = Some("GET /api/v1/schedules");
    rt.update(|s, _| s.read_schedules());
    until(&mut rt, |_| backend.lock().unwrap().held == 1);
    rt.update(|s, _| s.pause_or_resume());
    until(&mut rt, |s| s.schedules.changing.is_none());
    backend.lock().unwrap().holds = None;
    schedules_read(&mut rt);
    assert_eq!(plans(rt.state()), [("Old", false, 1)]);
}

#[test]
fn a_schedule_is_deleted_also_when_it_is_gone_already() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().schedules = vec![plan(2, "New"), plan(1, "Old")];
    rt.update(|s, a| s.open_schedule(a, 1));
    schedules_read(&mut rt);
    press(&mut rt, "delete-schedule");
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert_eq!(rt.state().schedules.chosen, None, "the list is shown again");
    assert_eq!(plans(rt.state()), [("New", true, 1)]);

    backend.lock().unwrap().schedules.clear();
    press(&mut rt, "schedule-2");
    press(&mut rt, "delete-schedule");
    answered(&mut rt);
    assert!(rt.state().question.is_none());
    assert!(plans(rt.state()).is_empty());
}

#[test]
fn schedules_that_could_not_be_read_are_read_again_and_end_with_the_session() {
    let (backend, mut rt) = opened();
    backend.lock().unwrap().refuses = Some(500);
    rt.update(|s, a| s.leave_when_saved(a, Leave::Schedules));
    until(&mut rt, |s| matches!(s.schedules.all, Loaded::Failed(_)));
    backend.lock().unwrap().refuses = None;
    rt.update(|s, _| s.read_schedules());
    schedules_read(&mut rt);
    backend.lock().unwrap().refuses = Some(401);
    rt.update(|s, _| s.read_schedules());
    until(&mut rt, |s| s.screen == Screen::SignIn);
}

#[test]
fn the_log_opens_a_schedule_and_says_when_it_is_gone() {
    let (backend, mut rt) = opened();
    {
        let mut b = backend.lock().unwrap();
        b.changes = vec![change("schedule", 1), change("schedule", 9)];
        b.schedules = vec![plan(1, "Old")];
    }
    let mut open = |key: &str| {
        rt.update(|s, a| s.leave_when_saved(a, Leave::Activity));
        log_read(&mut rt);
        press(&mut rt, key);
        schedules_read(&mut rt);
        rt.frame();
        let gone = rt.rect_of("schedule-gone").is_some();
        (rt.state().schedules.chosen().map(|d| d.id), gone)
    };
    assert_eq!(open("change-schedule-1"), (Some(1), false));
    assert_eq!(open("change-schedule-9"), (None, true));
}
