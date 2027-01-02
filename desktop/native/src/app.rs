//! What the app knows, and what happens when the person or the backend does something.

use std::cell::RefCell;
use std::collections::VecDeque;
use std::rc::Rc;
use std::sync::Arc;

use serde_json::{Value, json};
use weft::prelude::*;
use weft::{CredentialAnswer, CredentialKind, Proxy};
use weft_kit::{ContextMenuModel, Toast, Toasts, Tone};

use crate::activity::Activity;
use crate::api::{
    Api, ApiError, Asset, Building, Environment, KNOWN_EMAIL, NewAccount, Opened, SaveError,
};
use crate::datasets::Datasets;
use crate::details::{Address, Edit, Panel};
use crate::diagram::{Diagram, Refusal, building_of};
use crate::experiments::Experiments;
use crate::manage::{Question, Target, Task};
use crate::map::{Hit, Site, SiteMap, Stage};
use crate::places::{Geocoder, NOMINATIM, Place};
use crate::profiles::Filling;
use crate::schedules::Schedules;
use crate::shapes::{LonLat, point};

const SERVICE: &str = "ezcross-ems";
pub const DEMO: (&str, &str) = ("demo@digires.eu", "demo1234");
/// How long the diagram rests before it is saved, as in the web editor.
const SAVE_AFTER: f32 = 0.45;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Screen {
    /// The credential store is asked for a session.
    Starting,
    SignIn,
    Environments,
    Activity,
    Datasets,
    Schedules,
    Diagram,
}

/// Something the backend is asked for.
#[derive(Default)]
pub enum Loaded<T> {
    #[default]
    Loading,
    Failed(String),
    Ready(T),
}

/// The environments that are shown.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kinds {
    All,
    Communities,
    Buildings,
}

pub type Listing = Loaded<Vec<Environment>>;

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
    Activity,
    Datasets,
    Schedules,
    SignIn,
    Close,
    Quit,
}

/// The ways to look at an environment.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tab {
    Diagram,
    Map,
    Experiments,
}

/// The map of an environment. It is made when the person first asks for it, and kept.
pub enum MapSlot {
    Closed,
    Open(Rc<RefCell<SiteMap>>),
    Failed(String),
}

/// The search for a place on the map.
#[derive(Default)]
pub struct Find {
    pub words: String,
    /// It is under way.
    pub asking: bool,
    /// What the last one came to, while it is looked at.
    pub found: Option<Found>,
}

pub struct Found {
    /// What was asked.
    pub words: String,
    /// The site's buildings of that name, then the places of the geocoder.
    pub places: Vec<Place>,
    /// The geocoder could not be asked.
    pub failed: bool,
}

pub struct Editor {
    pub id: i64,
    pub name: String,
    /// `DRAFT` or `PUBLISHED`.
    pub status: String,
    pub diagram: Diagram,
    pub assets: Vec<Asset>,
    pub tab: Tab,
    /// The map was looked at last, and not the diagram.
    pub on_the_map: bool,
    pub map: MapSlot,
    /// What the map is made from.
    pub site: Site,
    pub find: Find,
    /// The building whose place the person is about to point at.
    pub placing: Option<i64>,
    /// A building is being given its place or added, or the status is being changed.
    pub writing: bool,
    pub panel: Panel,
    pub experiments: Experiments,
    /// What was changed in the panel and is not kept yet. The first is on its way when `sending`.
    pub edits: VecDeque<Edit>,
    pub sending: bool,
    /// The diagram does not show the buildings and the assets as they are now.
    pub outdated: bool,
    pub menu: ContextMenuModel,
    /// The menu of what can be done with the environment is open.
    pub more: bool,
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
        let no_buildings = opened.buildings.is_empty();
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
            status: environment.status,
            kept: diagram.write(),
            diagram,
            assets: opened.assets,
            tab: Tab::Diagram,
            on_the_map: false,
            map: MapSlot::Closed,
            site,
            find: Find::default(),
            placing: None,
            writing: false,
            // It says where the first building is added.
            panel: Panel::new(no_buildings),
            experiments: Experiments::default(),
            edits: VecDeque::new(),
            sending: false,
            outdated: false,
            menu: ContextMenuModel::new(),
            more: false,
            save: Save::Saved,
            fit: true,
            known,
            leaving: None,
        }
    }

    /// The building that is chosen, on the diagram and on the map: it is one choice.
    pub fn chosen_building(&self) -> Option<i64> {
        match self.diagram.board.selection.as_slice() {
            [one] => building_of(one),
            _ => None,
        }
    }

    /// Something other than the diagram is not kept yet.
    pub fn busy(&self) -> bool {
        self.writing || !self.edits.is_empty()
    }

    /// The person does not go where they were going.
    pub fn stay(&mut self) {
        self.leaving = None;
    }

    pub fn edited(&self) -> bool {
        self.diagram.write() != self.kept || !self.diagram.connections().is_empty()
    }

    /// The diagram shows the buildings as they are now, once it is saved: it is read anew for it.
    /// What it had of one that is gone is out of it then, which is an edit to be saved.
    pub fn admit(&mut self) {
        if !self.outdated || self.save != Save::Saved || self.edited() {
            return;
        }
        self.outdated = false;
        self.diagram = self.diagram.with(self.site.buildings.clone(), &self.assets);
    }

    /// The buildings of the site are other ones, or elsewhere: the map is told.
    pub fn show_site(&self) {
        if let MapSlot::Open(map) = &self.map {
            map.borrow_mut().take_in(self.site.clone());
        }
    }
}

/// What is typed on the sign-in screen.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Entry {
    Name,
    Email,
    Password,
}

impl Entry {
    /// What has the focus while it is typed in.
    pub fn key(self) -> &'static str {
        match self {
            Entry::Name => "name:input",
            Entry::Email => "email:input",
            Entry::Password => "password:input",
        }
    }
}

pub const NOT_SURE: &str =
    "The server gave no answer. The account may have been made: try to sign in with it.";
pub const TAKEN: &str = "There is an account with this email.";

pub struct App {
    api: Api,
    backend: String,
    pub geocoder: Geocoder,
    link: Option<Proxy<App>>,
    pub screen: Screen,
    /// The sign-in screen makes an account.
    pub joining: bool,
    pub name: String,
    pub email: String,
    pub password: String,
    pub reveal: bool,
    pub signing_in: bool,
    pub sign_in_error: Option<String>,
    /// The error is of what is in the fields.
    pub fields_wrong: bool,
    /// What is wrong with one field of a new account.
    pub fault: Option<(Entry, &'static str)>,
    /// How often signing in failed: a field shakes when it grows.
    pub failures: u64,
    pub list: Listing,
    /// How often the list was asked for. Only the last answer counts.
    loads: u64,
    /// The list is asked for.
    pub listing: bool,
    /// What is looked for among the environments.
    pub query: String,
    pub kinds: Kinds,
    pub activity: Activity,
    pub datasets: Datasets,
    pub schedules: Schedules,
    /// The menu of the person who is signed in is open.
    pub account: bool,
    /// The environment that is being opened.
    pub opening: Option<i64>,
    pub editor: Option<Editor>,
    /// What the person is asked in a dialog.
    pub question: Option<Question>,
    pub toasts: Toasts,
    /// Where weft finds the map that is open.
    pub stage: Stage,
    /// Whose diagram `editor` is.
    pub owner: String,
    /// Grows when the person goes elsewhere. An answer to a question of an earlier visit is
    /// dropped.
    visit: u64,
    /// Grows when a session ends.
    session: u64,
    /// Each thread that sends or saves a file has a copy, for as long as it does.
    files: Arc<()>,
    pub filling: Filling,
}

/// What the backend would refuse of a new account, in the order of the fields.
fn fault(name: &str, email: &str, password: &str) -> Option<(Entry, &'static str)> {
    let an_address = email.trim().split_once('@').is_some_and(|(who, at)| {
        let parts = || at.split('.');
        !who.is_empty() && parts().count() > 1 && parts().all(|part| !part.is_empty())
    });
    if name.trim().is_empty() {
        Some((Entry::Name, "Enter your name."))
    } else if name.trim().chars().count() > 255 {
        Some((Entry::Name, "Use at most 255 characters."))
    } else if !an_address {
        Some((Entry::Email, "Enter an email address, like you@example.com."))
    } else if password.trim().is_empty() || password.chars().count() < 8 {
        Some((Entry::Password, "Use at least 8 characters."))
    } else if password.chars().count() > 128 {
        Some((Entry::Password, "Use at most 128 characters."))
    } else {
        None
    }
}

/// A building of the site as a place to go to.
pub fn place_of(b: &Building) -> Place {
    let at = point(b.latitude, b.longitude);
    let about = if at.is_some() { "In this site" } else { "Not on the map yet" };
    Place { name: b.name.clone(), about: about.into(), building: Some(b.id), at, bounds: None }
}

impl App {
    pub fn new(backend: &str) -> App {
        App {
            api: Api::new(backend),
            backend: backend.into(),
            geocoder: Geocoder::new(NOMINATIM),
            link: None,
            screen: Screen::Starting,
            joining: false,
            name: String::new(),
            email: String::new(),
            password: String::new(),
            reveal: false,
            signing_in: false,
            sign_in_error: None,
            fields_wrong: false,
            fault: None,
            failures: 0,
            list: Listing::Loading,
            loads: 0,
            listing: false,
            query: String::new(),
            kinds: Kinds::All,
            activity: Activity::default(),
            datasets: Datasets::default(),
            schedules: Schedules::default(),
            account: false,
            opening: None,
            editor: None,
            question: None,
            toasts: Toasts::new(3),
            stage: Stage::default(),
            owner: String::new(),
            visit: 0,
            session: 0,
            files: Arc::default(),
            filling: None,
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
    pub fn work<T: Send + 'static>(
        &self,
        ask: impl FnOnce(&Api) -> T + Send + 'static,
        then: impl FnOnce(&mut App, &mut Act, T) + Send + 'static,
    ) {
        let visit = self.visit;
        self.work_anywhere(ask, move |s, a, answer| {
            if s.visit == visit {
                then(s, a, answer);
            }
        });
    }

    /// Like `work`, but the answer also finds a person who has gone elsewhere in this session.
    pub fn work_anywhere<T: Send + 'static>(
        &self,
        ask: impl FnOnce(&Api) -> T + Send + 'static,
        then: impl FnOnce(&mut App, &mut Act, T) + Send + 'static,
    ) {
        self.ask_aside(ask, |s, a, answer| {
            if let Some(answer) = answer {
                then(s, a, answer);
            }
        });
    }

    /// Calls `then` once `ask` is over, without the answer when this session is over too.
    fn ask_aside<T: Send + 'static>(
        &self,
        ask: impl FnOnce(&Api) -> T + Send + 'static,
        then: impl FnOnce(&mut App, &mut Act, Option<T>) + Send + 'static,
    ) {
        let link = self.link.clone().expect("`start` runs before anything asks");
        let (api, session) = (self.api.clone(), self.session);
        std::thread::spawn(move || {
            let answer = ask(&api);
            link.send(move |s, a| {
                let answer = (s.session == session).then_some(answer);
                then(s, a, answer);
            });
        });
    }

    /// Like `work_anywhere`, to send or save a file: the app asks before it ends or the person signs
    /// out without it.
    pub fn carry<T: Send + 'static>(
        &self,
        ask: impl FnOnce(&Api) -> T + Send + 'static,
        then: impl FnOnce(&mut App, &mut Act, T) + Send + 'static,
    ) {
        let file = self.files.clone();
        self.ask_aside(
            move |api| {
                let _file = file;
                ask(api)
            },
            |s, a, answer| {
                if !s.has_files() {
                    s.question.take_if(|q| matches!(q.task, Task::Stop { .. }));
                }
                if let Some(answer) = answer {
                    then(s, a, answer);
                }
            },
        );
    }

    /// A file is being sent or saved.
    fn has_files(&self) -> bool {
        Arc::strong_count(&self.files) > 1
    }

    /// The person goes on without the files that are sent or saved now.
    pub fn forget_files(&mut self) {
        self.files = Arc::default();
    }

    fn go(&mut self, to: Screen) {
        self.visit += 1;
        self.opening = None;
        self.question = None;
        self.signing_in = false;
        self.listing = false;
        self.screen = to;
    }

    fn show_sign_in(&mut self, a: &mut Act) {
        self.session += 1;
        self.filling = None;
        self.joining = false;
        self.go(Screen::SignIn);
        a.focus(Entry::Email.key());
    }

    pub fn sign_in(&mut self, a: &mut Act) {
        if self.signing_in {
            return;
        }
        let email = self.email.trim();
        let email_is_empty = email.is_empty();
        if email_is_empty || self.password.is_empty() {
            self.fail_sign_in("Enter your email and password.", true);
            a.focus(if email_is_empty { Entry::Email.key() } else { Entry::Password.key() });
            return;
        }
        // Only the one who made the changes can save them.
        if self.unsaved() && email != self.owner {
            self.ask_to_discard(None);
            return;
        }
        self.send_sign_in();
    }

    /// Asks for a session. The work of somebody else is dropped once there is one.
    pub fn send_sign_in(&mut self) {
        let (email, password) = (self.email.trim().to_string(), self.password.clone());
        self.signing_in = true;
        self.sign_in_error = None;
        self.work(
            move |api| (api.sign_in(&email, &password), email),
            |s, a, (answer, email)| match answer {
                Ok(token) => s.begin(a, email, token),
                Err(ApiError::SignedOut) => {
                    s.fail_sign_in(
                        "That email and password don't match an account. Check both and try again.",
                        true,
                    );
                    a.focus(Entry::Password.key());
                }
                Err(why) => s.fail_sign_in(&why.to_string(), false),
            },
        );
    }

    /// Goes from signing in to making an account, or back. What was typed stays, but everybody
    /// knows the password of the demo account: it is not for an account of one's own.
    pub fn join(&mut self, a: &mut Act, joining: bool) {
        self.joining = joining;
        if joining {
            for (field, demo) in [(&mut self.email, DEMO.0), (&mut self.password, DEMO.1)] {
                if field == demo {
                    field.clear();
                }
            }
        }
        (self.sign_in_error, self.fault) = (None, None);
        a.focus(if joining { Entry::Name.key() } else { Entry::Email.key() });
    }

    pub fn use_demo(&mut self, a: &mut Act) {
        (self.email, self.password) = (DEMO.0.into(), DEMO.1.into());
        self.sign_in_error = None;
        a.focus("submit");
    }

    /// Makes an account of what was typed, and begins its first session.
    pub fn register(&mut self, a: &mut Act) {
        if self.signing_in {
            return;
        }
        self.sign_in_error = None;
        self.fault = None;
        if let Some((field, why)) = fault(&self.name, &self.email, &self.password) {
            self.refuse(a, field, why);
            return;
        }
        self.signing_in = true;
        let who = NewAccount {
            name: self.name.trim().into(),
            email: self.email.trim().into(),
            password: self.password.clone(),
        };
        self.work(
            move |api| api.register(&who),
            |s, a, answer| match answer {
                Ok((email, token)) => s.begin(a, email, token),
                Err(ApiError::Refused(why)) if why == KNOWN_EMAIL => {
                    s.signing_in = false;
                    s.refuse(a, Entry::Email, TAKEN);
                }
                Err(ApiError::NoAnswer) => s.fail_sign_in(NOT_SURE, false),
                Err(why) => s.fail_sign_in(&why.to_string(), false),
            },
        );
    }

    /// Says what is wrong with a field of a new account, and goes to it.
    fn refuse(&mut self, a: &mut Act, field: Entry, why: &'static str) {
        self.failures += 1;
        self.fault = Some((field, why));
        a.focus(field.key());
    }

    /// Keeps the session for the next start, and begins it.
    fn begin(&mut self, a: &mut Act, email: String, token: String) {
        let session = json!({ "email": email, "token": token }).to_string();
        a.credential_set("session", SERVICE, &self.backend, session);
        self.enter(email, token);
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
        self.name.clear();
        self.reveal = false;
        self.sign_in_error = None;
        let unsaved = self.owner == email && self.editor.is_some();
        self.owner = email.clone();
        self.email = email;
        if unsaved {
            self.go(Screen::Diagram);
            self.save(false);
            self.send_edits();
            self.load_experiments();
        } else {
            self.editor = None;
            self.go(Screen::Environments);
            self.load();
        }
    }

    /// The backend does not take the session any more.
    pub fn session_ended(&mut self, a: &mut Act) {
        a.credential_delete("session", SERVICE, &self.backend);
        self.sign_in_error = Some(ApiError::SignedOut.to_string());
        self.fields_wrong = false;
        self.list = Listing::Loading;
        if let Some(e) = &mut self.editor {
            // What was asked is not answered any more, and nothing waits for it.
            (e.writing, e.find.asking, e.sending) = (false, false, false);
            e.panel.ask_again();
            e.experiments.ask_again();
            // The next session saves the diagram. Where the person was going is forgotten: the app
            // would close by itself once they are in again.
            e.stay();
            e.take_draft();
            a.cancel_after("save");
            if e.save == Save::Saving {
                e.save = Save::Waiting;
            }
        }
        self.show_sign_in(a);
    }

    pub fn load(&mut self) {
        self.list = Listing::Loading;
        self.read_list();
    }

    /// Reads the environments. What is known of them stays on the screen until they are read.
    pub fn read_list(&mut self) {
        self.loads += 1;
        self.listing = true;
        let load = self.loads;
        self.work(Api::environments, move |s, a, answer| {
            if let Err(ApiError::SignedOut) = answer {
                return s.session_ended(a);
            }
            if s.loads != load {
                return;
            }
            s.listing = false;
            match answer {
                Ok(list) => {
                    let gone = |id: &i64| list.iter().all(|e| e.id != *id);
                    let lost = s.activity.environment.as_ref().is_some_and(gone);
                    s.list = Listing::Ready(list);
                    if lost {
                        s.narrow(|x| x.environment = None);
                    }
                }
                Err(_) if matches!(s.list, Listing::Ready(_)) => {}
                Err(why) => s.list = Listing::Failed(why.to_string()),
            }
        });
    }

    pub fn open(&mut self, id: i64) {
        self.open_at(id, None);
    }

    /// Opens an environment, and an experiment in it.
    pub fn open_at(&mut self, id: i64, experiment: Option<i64>) {
        if self.opening.is_some() {
            return;
        }
        self.opening = Some(id);
        self.work(
            move |api| api.open(id),
            move |s, a, answer| match answer {
                Ok(opened) => {
                    s.go(Screen::Diagram);
                    s.editor = Some(Editor::new(opened));
                    a.focus("diagram");
                    if let Some(experiment) = experiment {
                        s.show_experiments();
                        s.choose_experiment(experiment);
                    }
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
        match e.diagram.settle() {
            Ok(()) => {}
            // The Delete key, or Redo after it: the backend has the building, and is to be told.
            Err(Refusal::Building(id)) => return self.ask_to_delete(Target::Building(id)),
            Err(Refusal::Said(why)) => {
                self.toasts.push(Toast::new(Tone::Warning, why));
            }
        }
        self.keep_draft();
        let Some(e) = &mut self.editor else { return };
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
            e.admit();
        }
    }

    // ---- The map ----

    pub fn map(&self) -> Option<Rc<RefCell<SiteMap>>> {
        match &self.editor.as_ref()?.map {
            MapSlot::Open(map) => Some(Rc::clone(map)),
            _ => None,
        }
    }

    pub fn show_diagram(&mut self) {
        self.keep_draft();
        if let Some(e) = &mut self.editor {
            (e.tab, e.on_the_map) = (Tab::Diagram, false);
            e.placing = None;
        }
    }

    pub fn show_map(&mut self, a: &mut Act) {
        let link = self.link.clone().expect("`start` runs before anything is shown");
        let Some(e) = &mut self.editor else { return };
        (e.tab, e.on_the_map) = (Tab::Map, true);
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
        self.keep_draft();
        if let Some(map) = self.map() {
            map.borrow_mut().pick(None);
        }
        let Some(e) = &mut self.editor else { return };
        e.placing = None;
        let board = &mut e.diagram.board;
        match building {
            Some(id) => board.select(&format!("building-{id}"), false),
            None => {
                board.selection.clear();
                board.wire = None;
            }
        }
    }

    /// The person pressed the map.
    pub fn press_map(&mut self, a: &mut Act, at: Point) {
        let (Some(map), Some(e)) = (self.map(), &self.editor) else { return };
        let placing = e.placing;
        let (hit, detailed) = {
            let mut m = map.borrow_mut();
            (m.hit(at, placing.is_none()), m.detailed())
        };
        match (placing, hit) {
            (_, None) => {}
            (Some(id), Some(Hit::Building(shape))) => {
                let at = shape.centre;
                map.borrow_mut().pick(Some(shape));
                self.place_building(a, id, at);
            }
            (Some(id), Some(Hit::Ground(at))) if !detailed => self.place_building(a, id, at),
            (Some(_), _) => {}
            (None, Some(Hit::Site(id))) => self.choose(Some(id)),
            (None, Some(Hit::Building(shape))) => {
                self.choose(None);
                map.borrow_mut().pick(Some(shape));
            }
            (None, Some(Hit::Ground(_))) => self.choose(None),
        }
    }

    /// The next press on the map says where this building is.
    pub fn start_placing(&mut self, a: &mut Act, building: i64) {
        self.choose(Some(building));
        if let Some(e) = &mut self.editor {
            e.placing = Some(building);
        }
        a.focus("map");
    }

    /// Gives a building of the site its place.
    pub fn place_building(&mut self, _: &mut Act, id: i64, at: LonLat) {
        let Some(e) = &mut self.editor else { return };
        if e.writing {
            return;
        }
        (e.writing, e.placing) = (true, None);
        self.work(
            move |api| api.place_building(id, at),
            move |s, a, answer| {
                s.placed(a, answer, at, |e, building| {
                    // What else it is may be changed here and not be kept yet.
                    if let Some(b) = e.site.buildings.iter_mut().find(|b| b.id == id) {
                        (b.latitude, b.longitude) = (building.latitude, building.longitude);
                    }
                });
            },
        );
    }

    /// Adds the building the person points at to the site.
    pub fn add_picked(&mut self, a: &mut Act) {
        let at = self.map().and_then(|m| m.borrow().picked().map(|s| s.centre));
        if let Some(at) = at {
            self.add_building(a, at);
        }
    }

    pub fn add_building(&mut self, _: &mut Act, at: LonLat) {
        let Some(e) = &mut self.editor else { return };
        if e.writing {
            return;
        }
        e.writing = true;
        let taken = |name: &str| e.site.buildings.iter().any(|b| b.name == name);
        let mut number = 1;
        while taken(&format!("Building {number}")) {
            number += 1;
        }
        let (environment, name) = (e.id, format!("Building {number}"));
        self.work(
            move |api| api.add_building(environment, &name, at),
            move |s, a, answer| {
                s.placed(a, answer, at, |e, building| {
                    e.diagram.board.select(&format!("building-{}", building.id), false);
                    e.site.buildings.push(building);
                    e.outdated = true;
                    e.admit();
                });
            },
        );
    }

    /// The backend answered about the place of a building.
    fn placed(
        &mut self,
        a: &mut Act,
        answer: Result<Building, ApiError>,
        at: LonLat,
        then: impl FnOnce(&mut Editor, Building),
    ) {
        let map = self.map();
        let Some(e) = &mut self.editor else { return };
        e.writing = false;
        match answer {
            Ok(building) => {
                let id = building.id;
                then(e, building);
                e.show_site();
                self.find_address(id, at);
                self.go_on(a);
            }
            Err(why) => {
                e.leaving = None;
                if let Some(map) = map {
                    map.borrow_mut().pick(None);
                }
                if why == ApiError::SignedOut {
                    self.session_ended(a);
                } else {
                    let said = Toast::new(Tone::Danger, why.to_string());
                    self.toasts.push(said.title(why.title("The place isn't saved")));
                }
            }
        }
    }

    /// Keeps the street address of the place a building got. The place itself is kept already.
    fn find_address(&self, building: i64, at: LonLat) {
        let geocoder = self.geocoder.clone();
        self.work(
            move |api| {
                let address = geocoder.address(at).map_err(drop)?;
                if let Some(address) = &address {
                    api.set_address(building, address).map_err(drop)?;
                }
                Ok(address)
            },
            move |s, _, kept: Result<Option<String>, ()>| match kept {
                Ok(None) => {}
                Ok(Some(address)) => {
                    if let Some(e) = &mut s.editor {
                        e.panel.addresses.insert(building, Address::Known(address));
                    }
                }
                Err(()) => {
                    let words = "The place is saved, but its street address could not be found.";
                    s.toasts.push(Toast::new(Tone::Warning, words));
                }
            },
        );
    }

    /// Looks for what is in the search field: in the site, then everywhere.
    pub fn search(&mut self, _: &mut Act) {
        let Some(e) = &mut self.editor else { return };
        let words = e.find.words.trim().to_string();
        if words.is_empty() || e.find.asking {
            return;
        }
        e.find.asking = true;
        let lower = words.to_lowercase();
        let of_site = |b: &&Building| b.name.to_lowercase().contains(&lower);
        let places: Vec<Place> = e.site.buildings.iter().filter(of_site).map(place_of).collect();
        let geocoder = self.geocoder.clone();
        self.work(
            move |_| (geocoder.search(&words), words, places),
            |s, _, (answer, words, mut places)| {
                let Some(e) = &mut s.editor else { return };
                e.find.asking = false;
                let failed = answer.is_err();
                places.extend(answer.unwrap_or_default());
                // The person went on typing: it is not what they look for.
                if e.find.words.trim() == words {
                    e.find.found = Some(Found { words, places, failed });
                }
            },
        );
    }

    /// Goes to the place at this position of what was found.
    pub fn visit(&mut self, a: &mut Act, at: usize) {
        let found = self.editor.as_mut().and_then(|e| e.find.found.take());
        let Some(place) = found.and_then(|f| f.places.into_iter().nth(at)) else { return };
        self.choose(place.building);
        self.on_map(a, |m| m.visit(place));
        a.focus("map");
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
                        } else {
                            e.admit();
                            s.go_on(a);
                        }
                    }
                    Err(SaveError::Changed) => e.save = Save::Changed,
                    Err(SaveError::Api(ApiError::SignedOut)) => s.session_ended(a),
                    Err(SaveError::Api(why)) => e.save = Save::Failed(why.to_string()),
                }
            },
        );
    }

    /// The session ended before everything was saved. The next one saves it.
    pub fn unsaved(&self) -> bool {
        self.screen == Screen::SignIn
            && self.editor.as_ref().is_some_and(|e| e.save != Save::Saved || e.busy())
    }

    /// Whether the person can go `to` now. When the diagram is not saved it is saved first, and
    /// they go there once it is. What they said in a dialog is answered first too.
    pub fn may_leave(&mut self, a: &mut Act, to: Leave) -> bool {
        if let Some(q) = self.question.as_mut().filter(|q| q.holds()) {
            q.leaving = Some(to);
            return false;
        }
        let form = self.editor.as_mut().and_then(|e| e.experiments.form.as_mut());
        if let Some(form) = form.filter(|form| form.sending) {
            form.leaving = Some(to);
            return false;
        }
        if matches!(to, Leave::Close | Leave::Quit | Leave::SignIn) && self.has_files() {
            self.ask_to_stop(to);
            return false;
        }
        // After a session ended the diagram waits for the next one, and can not be saved now.
        if self.screen != Screen::Diagram {
            let unsaved = self.unsaved();
            if unsaved {
                self.ask_to_discard(Some(to));
            }
            return !unsaved;
        }
        self.keep_draft();
        let Some(e) = &mut self.editor else { return true };
        match e.save {
            Save::Saved if !e.busy() => return true,
            Save::Saved | Save::Saving | Save::Changed => e.leaving = Some(to),
            Save::Waiting | Save::Failed(_) => {
                e.leaving = Some(to);
                a.cancel_after("save");
                self.save(false);
            }
        }
        false
    }

    /// The app ends now. The map has to go before the process does, or it aborts.
    pub fn end(&mut self) -> bool {
        self.editor = None;
        true
    }

    /// Goes where the person was going, once there is nothing left to save.
    pub fn go_on(&mut self, a: &mut Act) {
        let Some(e) = &mut self.editor else { return };
        if e.save == Save::Saved
            && !e.busy()
            && let Some(to) = e.leaving.take()
        {
            self.leave(a, to);
        }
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

    pub fn leave(&mut self, a: &mut Act, to: Leave) {
        a.cancel_after("save");
        self.editor = None;
        match to {
            Leave::Close => a.close(),
            Leave::Quit => a.quit(),
            Leave::Environments => {
                self.go(Screen::Environments);
                self.load();
            }
            Leave::Activity => {
                self.go(Screen::Activity);
                self.show_activity();
            }
            Leave::Datasets => {
                self.go(Screen::Datasets);
                self.show_datasets();
            }
            Leave::Schedules => {
                self.go(Screen::Schedules);
                self.show_schedules();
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
