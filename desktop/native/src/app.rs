//! What the app knows, and what happens when the person or the backend does something.

use std::cell::RefCell;
use std::rc::Rc;

use serde_json::{Value, json};
use weft::prelude::*;
use weft::{CredentialAnswer, CredentialKind, Proxy, SortOrder};
use weft_kit::{Column, ContextMenuModel, TableModel, Toast, Toasts, Tone};

use crate::api::{Api, ApiError, Asset, Environment, Opened, SaveError};
use crate::diagram::Diagram;
use crate::map::{Site, SiteMap, Stage};
use crate::shapes::point;

const SERVICE: &str = "ezcross-ems";
const DEMO: (&str, &str) = ("demo@digires.eu", "demo1234");
/// How long the diagram rests before it is saved, as in the web editor.
const SAVE_AFTER: f32 = 0.45;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Screen {
    /// The credential store is asked for a session.
    Starting,
    SignIn,
    Environments,
    Diagram,
}

pub enum Listing {
    Loading,
    Failed(String),
    Ready(Vec<Environment>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Save {
    Saved,
    Waiting,
    Saving,
    Failed(String),
    /// The backend has another diagram than the one that was edited here.
    Changed,
}

/// Where the person goes once the diagram is saved.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Leave {
    Environments,
    SignIn,
    Close,
    Quit,
}

/// The two ways to look at an environment.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tab {
    Diagram,
    Map,
}

/// The map of an environment. It is made when the person first asks for it, and kept.
pub enum MapSlot {
    Closed,
    Open(Rc<RefCell<SiteMap>>),
    Failed(String),
}

pub struct Editor {
    pub id: i64,
    pub name: String,
    pub country: String,
    pub diagram: Diagram,
    pub assets: Vec<Asset>,
    pub tab: Tab,
    pub map: MapSlot,
    /// What the map is made from.
    site: Site,
    pub menu: ContextMenuModel,
    pub save: Save,
    /// The diagram is to be framed by the canvas: it was just opened.
    pub fit: bool,
    /// `grid_canvas_state` as the backend last gave it.
    known: Value,
    /// What `Diagram::write` gave when that was so.
    kept: Value,
    leaving: Option<Leave>,
}

impl Editor {
    fn new(opened: Opened) -> Editor {
        let environment = opened.environment;
        let known = environment.canvas().cloned().unwrap_or(Value::Null);
        let site = Site {
            buildings: opened.buildings.clone(),
            communities: opened.communities,
            home: point(environment.latitude, environment.longitude),
        };
        let diagram = Diagram::read(environment.canvas(), opened.buildings, &opened.assets);
        Editor {
            id: environment.id,
            name: environment.name,
            country: environment.country,
            kept: diagram.write(),
            diagram,
            assets: opened.assets,
            tab: Tab::Diagram,
            map: MapSlot::Closed,
            site,
            menu: ContextMenuModel::new(),
            save: Save::Saved,
            fit: true,
            known,
            leaving: None,
        }
    }

    /// The building that is chosen, on the diagram and on the map: it is one choice.
    pub fn chosen_building(&self) -> Option<i64> {
        match self.diagram.board.selection.as_slice() {
            [one] => one.strip_prefix("building-")?.parse().ok(),
            _ => None,
        }
    }

    fn edited(&self) -> bool {
        self.diagram.write() != self.kept || !self.diagram.connections().is_empty()
    }
}

pub struct App {
    api: Api,
    backend: String,
    link: Option<Proxy<App>>,
    pub screen: Screen,
    pub email: String,
    pub password: String,
    pub reveal: bool,
    pub signing_in: bool,
    pub sign_in_error: Option<String>,
    /// The error is of what is in the fields.
    pub fields_wrong: bool,
    /// How often signing in failed: a field shakes when it grows.
    pub failures: u64,
    pub list: Listing,
    pub table: TableModel,
    /// The environment that is being opened.
    pub opening: Option<i64>,
    pub editor: Option<Editor>,
    pub toasts: Toasts,
    /// Where weft finds the map that is open.
    pub stage: Stage,
    /// Whose diagram `editor` is.
    owner: String,
    /// Grows when the person goes elsewhere. An answer to a question of an earlier visit is
    /// dropped.
    visit: u64,
}

pub fn columns() -> [Column; 5] {
    [
        Column::new("name", "Name").width(320.0).sortable(true),
        Column::new("type", "Type").width(130.0).sortable(true),
        Column::new("country", "Country").width(110.0).sortable(true),
        Column::new("status", "Status").width(130.0).sortable(true),
        Column::new("updated", "Updated").width(140.0).sortable(true),
    ]
}

impl App {
    pub fn new(backend: &str) -> App {
        let mut table = TableModel::new(&columns(), false);
        table.set_sort(Some((4, SortOrder::Descending)));
        App {
            api: Api::new(backend),
            backend: backend.into(),
            link: None,
            screen: Screen::Starting,
            email: DEMO.0.into(),
            password: DEMO.1.into(),
            reveal: false,
            signing_in: false,
            sign_in_error: None,
            fields_wrong: false,
            failures: 0,
            list: Listing::Loading,
            table,
            opening: None,
            editor: None,
            toasts: Toasts::new(3),
            stage: Stage::default(),
            owner: String::new(),
            visit: 0,
        }
    }

    pub fn start(&mut self, a: &mut Act, link: Proxy<App>) {
        self.link = Some(link);
        a.credential_get("session", SERVICE, &self.backend);
    }

    pub fn credential(&mut self, a: &mut Act, answer: &CredentialAnswer) {
        // A session that could not be kept or removed is a sign-in more, not an error to show.
        if answer.kind != CredentialKind::Get || self.screen != Screen::Starting {
            return;
        }
        let session: Option<Value> =
            answer.secret().and_then(|s| serde_json::from_str(s.expose()).ok());
        let word = |key| session.as_ref().and_then(|s| s[key].as_str());
        match (word("email"), word("token")) {
            (Some(email), Some(token)) => {
                let (email, token) = (email.to_string(), token.to_string());
                self.enter(email, token);
            }
            _ => self.show_sign_in(a),
        }
    }

    /// Runs `ask` on a thread and hands the app its answer, unless the person has gone elsewhere.
    fn work<T: Send + 'static>(
        &self,
        ask: impl FnOnce(&Api) -> T + Send + 'static,
        then: impl FnOnce(&mut App, &mut Act, T) + Send + 'static,
    ) {
        let link = self.link.clone().expect("`start` runs before anything asks");
        let (api, visit) = (self.api.clone(), self.visit);
        std::thread::spawn(move || {
            let answer = ask(&api);
            link.send(move |s, a| {
                if s.visit == visit {
                    then(s, a, answer);
                }
            });
        });
    }

    fn go(&mut self, to: Screen) {
        self.visit += 1;
        self.opening = None;
        self.signing_in = false;
        self.screen = to;
    }

    fn show_sign_in(&mut self, a: &mut Act) {
        self.go(Screen::SignIn);
        a.focus("email:input");
    }

    pub fn sign_in(&mut self, _: &mut Act) {
        if self.signing_in {
            return;
        }
        let (email, password) = (self.email.trim().to_string(), self.password.clone());
        if email.is_empty() || password.is_empty() {
            self.fail_sign_in("Enter your email and password.", true);
            return;
        }
        self.signing_in = true;
        self.sign_in_error = None;
        self.work(
            move |api| (api.sign_in(&email, &password), email),
            |s, a, (answer, email)| match answer {
                Ok(token) => {
                    let session = json!({ "email": email, "token": token }).to_string();
                    a.credential_set("session", SERVICE, &s.backend, session);
                    s.enter(email, token);
                }
                Err(ApiError::SignedOut) => s.fail_sign_in(
                    "That email and password don't match an account. Check both and try again.",
                    true,
                ),
                Err(why) => s.fail_sign_in(&why.to_string(), false),
            },
        );
    }

    fn fail_sign_in(&mut self, why: &str, fields_wrong: bool) {
        self.signing_in = false;
        self.fields_wrong = fields_wrong;
        self.failures += 1;
        self.sign_in_error = Some(why.into());
    }

    /// The session begins. A diagram that was not saved when the last one ended is saved now.
    fn enter(&mut self, email: String, token: String) {
        self.api = Api::new(&self.backend).with_token(token);
        self.password.clear();
        self.reveal = false;
        self.sign_in_error = None;
        let unsaved = self.owner == email && self.editor.is_some();
        self.owner = email.clone();
        self.email = email;
        if unsaved {
            self.go(Screen::Diagram);
            self.save(false);
        } else {
            self.editor = None;
            self.go(Screen::Environments);
            self.load();
        }
    }

    /// The backend does not take the session any more.
    fn session_ended(&mut self, a: &mut Act) {
        a.credential_delete("session", SERVICE, &self.backend);
        self.sign_in_error = Some(ApiError::SignedOut.to_string());
        self.fields_wrong = false;
        self.list = Listing::Loading;
        self.show_sign_in(a);
    }

    pub fn load(&mut self) {
        self.list = Listing::Loading;
        self.work(Api::environments, |s, a, answer| match answer {
            Ok(list) => s.list = Listing::Ready(list),
            Err(ApiError::SignedOut) => s.session_ended(a),
            Err(why) => s.list = Listing::Failed(why.to_string()),
        });
    }

    pub fn open(&mut self, id: i64) {
        if self.opening.is_some() {
            return;
        }
        self.opening = Some(id);
        self.work(
            move |api| api.open(id),
            |s, a, answer| match answer {
                Ok(opened) => {
                    s.go(Screen::Diagram);
                    s.editor = Some(Editor::new(opened));
                    a.focus("diagram");
                }
                Err(ApiError::SignedOut) => s.session_ended(a),
                Err(why) => {
                    s.opening = None;
                    s.toasts.push(Toast::new(Tone::Danger, why.to_string()));
                }
            },
        );
    }

    /// Reads the diagram that is open again, and drops what was changed here.
    pub fn reopen(&mut self) {
        if let Some(e) = &self.editor {
            self.open(e.id);
        }
    }

    /// The person changed the board, or chose something on it.
    pub fn touched(&mut self, a: &mut Act) {
        let Some(e) = &mut self.editor else { return };
        if let Err(why) = e.diagram.settle() {
            self.toasts.push(Toast::new(Tone::Warning, why.words()));
        }
        // While a save is under way the answer to it looks for what came after. One that waits
        // for the person's word on another diagram is not to write over it.
        if matches!(e.save, Save::Saving | Save::Changed) {
            return;
        }
        if e.edited() {
            e.save = Save::Waiting;
            e.leaving = None;
            a.after("save", SAVE_AFTER, |s: &mut App, _| s.save(false));
        } else {
            e.save = Save::Saved;
            a.cancel_after("save");
        }
    }

    // ---- The map ----

    pub fn map(&self) -> Option<Rc<RefCell<SiteMap>>> {
        match &self.editor.as_ref()?.map {
            MapSlot::Open(map) => Some(Rc::clone(map)),
            _ => None,
        }
    }

    pub fn show_map(&mut self, a: &mut Act) {
        let link = self.link.clone().expect("`start` runs before anything is shown");
        let Some(e) = &mut self.editor else { return };
        e.tab = Tab::Map;
        if !matches!(e.map, MapSlot::Open(_)) {
            let wake = move || link.send(|s: &mut App, a| s.draw_map(a));
            e.map = match SiteMap::new(e.site.clone(), wake) {
                Ok(map) => MapSlot::Open(Rc::new(RefCell::new(map))),
                Err(why) => MapSlot::Failed(why),
            };
        }
        if let MapSlot::Open(map) = &e.map {
            self.stage.set(map);
        }
        self.draw_map(a);
    }

    /// Has weft ask the map for frames, until it sleeps again.
    fn draw_map(&mut self, a: &mut Act) {
        // While the diagram is shown the map is not drawn: `show_map` comes back to it.
        if let Some(e) = &self.editor
            && let (Tab::Map, MapSlot::Open(map)) = (e.tab, &e.map)
        {
            a.video_play(&map.borrow().film);
        }
    }

    /// Does something to the map. One that sleeps is drawn at once.
    pub fn on_map(&mut self, a: &mut Act, what: impl FnOnce(&mut SiteMap)) {
        let Some(map) = self.map() else { return };
        what(&mut map.borrow_mut());
        if map.borrow().asleep() {
            self.draw_map(a);
        }
    }

    /// Chooses a building of the site, or none.
    pub fn choose(&mut self, building: Option<i64>) {
        let Some(e) = &mut self.editor else { return };
        let board = &mut e.diagram.board;
        match building {
            Some(id) => board.select(&format!("building-{id}"), false),
            None => {
                board.selection.clear();
                board.wire = None;
            }
        }
    }

    pub fn undo(&mut self, a: &mut Act) {
        if self.editor.as_mut().is_some_and(|e| e.diagram.board.undo()) {
            self.touched(a);
        }
    }

    pub fn redo(&mut self, a: &mut Act) {
        if self.editor.as_mut().is_some_and(|e| e.diagram.board.redo()) {
            self.touched(a);
        }
    }

    /// Saves the diagram; with `over`, over one that was changed elsewhere.
    pub fn save(&mut self, over: bool) {
        let Some(e) = &mut self.editor else { return };
        if e.save == Save::Saving {
            return;
        }
        e.save = Save::Saving;
        let (id, next, connections) = (e.id, e.diagram.write(), e.diagram.connections());
        let known = (!over).then(|| e.known.clone());
        self.work(
            move |api| {
                let answer = api.save(id, known.as_ref(), &next, &connections);
                (answer, next, connections)
            },
            |s, a, (answer, next, connections)| {
                let Some(e) = &mut s.editor else { return };
                match answer {
                    Ok(known) => {
                        e.known = known;
                        e.kept = next;
                        e.diagram.told(&connections);
                        e.save = Save::Saved;
                        if e.edited() {
                            s.save(false);
                        } else if let Some(to) = e.leaving.take() {
                            s.leave(a, to);
                        }
                    }
                    Err(SaveError::Changed) => e.save = Save::Changed,
                    Err(SaveError::Api(ApiError::SignedOut)) => {
                        e.save = Save::Waiting;
                        s.session_ended(a);
                    }
                    Err(SaveError::Api(why)) => e.save = Save::Failed(why.to_string()),
                }
            },
        );
    }

    /// Whether the person can go `to` now. When the diagram is not saved it is saved first, and
    /// they go there once it is.
    pub fn may_leave(&mut self, a: &mut Act, to: Leave) -> bool {
        // After a session ended the diagram waits for the next one, and can not be saved now.
        if self.screen != Screen::Diagram {
            return true;
        }
        let Some(e) = &mut self.editor else { return true };
        match e.save {
            Save::Saved => return true,
            Save::Saving | Save::Changed => e.leaving = Some(to),
            Save::Waiting | Save::Failed(_) => {
                e.leaving = Some(to);
                a.cancel_after("save");
                self.save(false);
            }
        }
        false
    }

    pub fn leave_when_saved(&mut self, a: &mut Act, to: Leave) {
        if self.may_leave(a, to) {
            self.leave(a, to);
        }
    }

    /// Drops what could not be saved, and goes where the person was going.
    pub fn discard(&mut self, a: &mut Act) {
        let to = self.editor.as_ref().and_then(|e| e.leaving).unwrap_or(Leave::Environments);
        self.leave(a, to);
    }

    fn leave(&mut self, a: &mut Act, to: Leave) {
        a.cancel_after("save");
        self.editor = None;
        match to {
            Leave::Close => a.close(),
            Leave::Quit => a.quit(),
            Leave::Environments => {
                self.go(Screen::Environments);
                self.load();
            }
            Leave::SignIn => {
                a.credential_delete("session", SERVICE, &self.backend);
                self.api = Api::new(&self.backend);
                self.list = Listing::Loading;
                self.show_sign_in(a);
            }
        }
    }
}
