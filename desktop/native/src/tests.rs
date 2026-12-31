//! The app as a person uses it, against a backend that is a few lines of this file.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use weft::prelude::*;

use crate::app::{App, Leave, Listing, Save, Screen};
use crate::places::Geocoder;

/// The app's backend, and the geocoder.
struct Backend {
    metadata: Value,
    buildings: Vec<Value>,
    /// The street address that each building was given.
    addresses: Vec<(i64, String)>,
    /// The status of every answer, when they are all refusals.
    refuses: Option<u16>,
    writes: usize,
}

type Shared = Arc<Mutex<Backend>>;

fn answer(b: &mut Backend, method: &str, path: &str, body: &Value) -> (u16, Value) {
    let environment = |metadata: &Value| {
        json!({ "id": 7, "name": "Street", "environment_type": "LEC", "status": "DRAFT",
                "country": "NL", "updated_at": "2026-12-05T10:00:00", "metadata": metadata })
    };
    if path == "/api/v1/auth/login" {
        return match body["password"].as_str() {
            Some("demo1234") => (200, json!({ "access_token": "t", "token_type": "bearer" })),
            _ => (401, json!({ "detail": "Invalid" })),
        };
    }
    if let Some(status) = b.refuses {
        return (status, json!({ "detail": "Not now." }));
    }
    let path = path.split('?').next().unwrap();
    let building =
        |rest: &str| path.strip_prefix("/api/v1/buildings/")?.strip_suffix(rest)?.parse().ok();
    if let ("PATCH", Some(id)) = (method, building("")) {
        let id: i64 = id;
        let found = b.buildings.iter_mut().find(|b| b["id"] == id).unwrap();
        found.as_object_mut().unwrap().extend(body.as_object().unwrap().clone());
        return (200, found.clone());
    }
    if let ("PUT", Some(id)) = (method, building("/parameters")) {
        let address = body["parameters"]["identity.address"].as_str().unwrap();
        b.addresses.push((id, address.into()));
        return (200, body.clone());
    }
    match (method, path) {
        ("GET", "/api/v1/environments") => (200, json!([environment(&b.metadata)])),
        ("GET", "/api/v1/environments/7") => (200, environment(&b.metadata)),
        ("PATCH", "/api/v1/environments/7") => {
            b.metadata = body["metadata"].clone();
            b.writes += 1;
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
        ("GET", "/api/v1/environments/7/assets") => (200, json!([])),
        ("GET", "/api/v1/environments/7/lecs") => (200, json!([])),
        _ => (404, json!({ "detail": format!("no {method} {path}") })),
    }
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
    let body = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let (status, value) = answer(&mut backend.lock().unwrap(), &method, &path, &body);
    let text = value.to_string();
    let mut stream = stream;
    write!(
        stream,
        "HTTP/1.1 {status} X\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{text}",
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
        metadata: json!({ "notes": "kept", "grid_canvas_state": {
            "version": 1, "layoutVersion": 3, "annotations": [1] } }),
        buildings: vec![house(1, true), house(2, false)],
        addresses: Vec::new(),
        refuses: None,
        writes: 0,
    }));
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    let shared = backend.clone();
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            serve(stream, &shared);
        }
    });
    let mut app = App::new(&address);
    app.geocoder = Geocoder::new(&address);
    let mut rt = Runtime::new(app, crate::screens::view, (1180.0, 780.0), 1.0, false);
    crate::setup(&mut rt);
    until(&mut rt, |s| s.screen == Screen::SignIn);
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
    rt.update(|s, a| s.sign_in(a));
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
fn a_building_that_is_added_joins_a_diagram_that_is_being_edited() {
    let (backend, mut rt) = opened();
    let on_diagram = |s: &App| {
        s.editor.as_ref().unwrap().diagram.board.items.iter().any(|i| i.id == "building-3")
    };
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
    assert_eq!((&b.buildings[2]["name"], b.writes), (&json!("Building 3"), 1));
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
    backend.lock().unwrap().refuses = None;
    rt.update(|s, a| {
        s.password = "demo1234".into();
        s.sign_in(a);
    });
    until(&mut rt, |s| s.screen == Screen::Diagram && *save_of(s) == Save::Saved);
    assert_eq!(canvas(&backend)["nodePositions"]["building-1"]["x"], 100.0);
}
