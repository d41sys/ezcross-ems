//! The site where it stands: a tilted street map with its buildings raised. MapLibre in Rust
//! (`mln-rs`) draws it, and weft shows what it drew as the frames of a video that never plays
//! for longer than something moves.
//!
//! The view never changes the map while it runs: it says what is to be seen (`SiteMap::show`),
//! and the next frame is drawn so.

use std::cell::RefCell;
use std::rc::{Rc, Weak};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use geojson::{GeoJson, GeometryValue};
use mln_rs::mln_engine::camera::{AnimationOptions, CameraOptions, CameraUpdate, CameraUpdateMode};
use mln_rs::mln_engine::geo::{EdgeInsets, Focus, ScreenCoordinate};
use mln_rs::mln_engine::map::MapEvent;
use mln_rs::mln_style::bitmap::PremultipliedImage;
use mln_rs::mln_style::feature::{Identifier, Value as Property};
use mln_rs::mln_style::geo::{LatLng, WrapMode};
use mln_rs::mln_style::image::StyleImage;
use mln_rs::mln_style::size::Size;
use mln_rs::*;
use serde_json::{Value, json};
use weft::{Point, Rect, Video};
use weft_platform::media::{self, Frame, MediaError, Permission, Pixels, Poll, VideoDecoder};

use crate::api::{Building, Community};
use crate::frames::{Extent, Frames};
use crate::places::Place;
use crate::shapes::{
    Area, LonLat, Placed, Shape, clamp_area, contains, covers, merge, osm_shape,
    overlaps_netherlands, pick_part, place, point, shapes_from, swell,
};

/// Base map styles from OpenFreeMap (OpenStreetMap data, worldwide). Neither takes a key.
const STYLES: [&str; 2] =
    ["https://tiles.openfreemap.org/styles/positron", "https://tiles.openfreemap.org/styles/dark"];
/// Every registered building in the Netherlands with a measured height.
const BAG3D: &str = "https://api.3dbag.nl/latest/wfs";
/// Whom the map is drawn from, and where they say so. The licences ask for these words.
pub const CREDITS: [(&str, &str); 4] = [
    ("OpenFreeMap", "https://openfreemap.org"),
    ("© OpenMapTiles", "https://www.openmaptiles.org"),
    ("© OpenStreetMap", "https://www.openstreetmap.org/copyright"),
    ("© 3DBAG", "https://3dbag.nl"),
];

/// Below this zoom a view is too wide to ask 3DBAG for it.
const BAG3D_MIN_ZOOM: f64 = 15.0;
/// One request never reaches further than this from the centre of the view.
const BAG3D_RADIUS_M: f64 = 600.0;
/// One request returns at most this many building parts: a full answer means more stand there.
const BAG3D_MAX_PARTS: usize = 4000;
const MAX_KNOWN_SHAPES: usize = 8000;
/// A way that would take longer is not flown: the camera is there at once.
const LONGEST_FLIGHT: Duration = Duration::from_secs(4);
/// How long the camera rests before 3DBAG is asked for what it shows.
const SETTLE: Duration = Duration::from_millis(350);

const PITCH: f64 = 52.0;
const BEARING: f64 = -24.0;
const START_ZOOM: f64 = 16.5;
const CLOSEST_FIT: f64 = 17.5;
/// How far the walls of the site's buildings stand out of those the base map has there, in m.
const OUT: f64 = 0.3;
/// Where the camera opens while the site has no location. It says nothing about where it is.
const EINDHOVEN: LonLat = [5.4697, 51.4416];

/// The communities' colours of `LEC_HIGHLIGHT_COLORS`, in light and dark.
const COMMUNITIES: [[u32; 2]; 6] = [
    [0xe11d48, 0xf87171],
    [0xd97706, 0xfbbf24],
    [0x16a34a, 0x34d399],
    [0x0891b2, 0x22d3ee],
    [0x2563eb, 0x60a5fa],
    [0xc026d3, 0xe879f9],
];

/// What the map needs of an environment.
#[derive(Clone)]
pub struct Site {
    pub buildings: Vec<Building>,
    pub communities: Vec<Community>,
    /// The environment's own point, where the map opens while no building has one.
    pub home: Option<LonLat>,
}

/// What the detailed buildings cover where the camera is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Coverage {
    Unknown,
    Far,
    Detailed { count: usize, truncated: bool },
    Outside,
    Empty,
    Failed,
}

/// What a view that came to rest asks of 3DBAG.
#[derive(Debug, PartialEq)]
enum Look {
    Far,
    Outside,
    /// What it shows is there already.
    Known,
    Ask(Area),
}

fn look(zoom: f64, view: Area, centre: LonLat, loaded: Option<Area>) -> Look {
    if zoom < BAG3D_MIN_ZOOM {
        return Look::Far;
    }
    let area = clamp_area(view, centre, BAG3D_RADIUS_M);
    if !overlaps_netherlands(area) {
        Look::Outside
    } else if loaded.is_some_and(|l| covers(l, area)) {
        Look::Known
    } else {
        Look::Ask(area)
    }
}

/// Which request came back, and with what, if it did not fail.
type Heard = (u64, Option<Answer>);

/// What a request to 3DBAG came to, made ready for the map on the thread that asked.
struct Answer {
    known: Vec<Arc<Shape>>,
    placed: Vec<Placed>,
    city: GeoJson,
    count: usize,
    truncated: bool,
}

fn ask(area: Area, known: Vec<Arc<Shape>>, buildings: &[Building]) -> Option<Answer> {
    let bbox = area.map(|n| format!("{n:.5}")).join(",");
    let url = format!(
        "{BAG3D}?service=WFS&version=2.0.0&request=GetFeature&typeNames=BAG3D:lod12\
         &srsName=EPSG:4326&outputFormat=application/json&count={BAG3D_MAX_PARTS}\
         &bbox={bbox},EPSG:4326"
    );
    let agent: ureq::Agent =
        ureq::Agent::config_builder().timeout_global(Some(Duration::from_secs(30))).build().into();
    let mut answer = agent.get(&url).call().ok()?;
    let answer: Value = answer.body_mut().with_config().limit(64 << 20).read_json().ok()?;
    let parts = answer["features"].as_array()?.len();
    let found = shapes_from(&answer);
    let count = found.len();
    let known = merge(known, found, MAX_KNOWN_SHAPES);
    let (placed, city) = arrange(buildings, &known);
    Some(Answer { known, placed, city, count, truncated: parts >= BAG3D_MAX_PARTS })
}

/// Which shapes the site's buildings are, and the rest as the city round them.
fn arrange(buildings: &[Building], known: &[Arc<Shape>]) -> (Vec<Placed>, GeoJson) {
    let placed = place(buildings, known);
    let city = |s: &&Arc<Shape>| !placed.iter().any(|p| Arc::ptr_eq(&p.shape, s));
    let city = geojson(known.iter().filter(city).map(|s| (&**s, json!({ "id": s.id }))));
    (placed, city)
}

/// The parts of `shapes`, each with its height and with what goes with its shape.
fn geojson<'a>(shapes: impl Iterator<Item = (&'a Shape, Value)>) -> GeoJson {
    let features: Vec<Value> = shapes
        .flat_map(|(shape, about)| {
            shape.parts.iter().map(move |part| {
                let mut properties = about.clone();
                properties["height"] = part.height.into();
                json!({ "type": "Feature", "properties": properties,
                    "geometry": { "type": "Polygon", "coordinates": part.polygon } })
            })
        })
        .collect();
    let all = json!({ "type": "FeatureCollection", "features": features });
    serde_json::from_value(all).expect("rings of points are GeoJSON")
}

/// `ink` at this strength on `ground`.
fn wash(ink: u32, ground: u32, strength: f64) -> u32 {
    [16, 8, 0].iter().fold(0, |out, shift| {
        let of = |c: u32| f64::from(c >> shift & 0xff);
        out | ((of(ground) + (of(ink) - of(ground)) * strength).round() as u32) << shift
    })
}

fn css(colour: u32) -> String {
    format!("#{colour:06x}")
}

fn city_colour(dark: bool) -> u32 {
    if dark { 0x3a3a3d } else { 0xe4e5e9 }
}

/// A building the person points at that is not of the site: lighter than one that is chosen.
fn picked_colour(dark: bool) -> u32 {
    wash(site_colour(true, None, dark), city_colour(dark), 0.5)
}

/// The colour of community number `index` of an environment.
pub fn community_colour(index: usize, dark: bool) -> u32 {
    COMMUNITIES[index % COMMUNITIES.len()][usize::from(dark)]
}

fn site_colour(chosen: bool, community: Option<usize>, dark: bool) -> u32 {
    let ground = if dark { 0xd2d2d6 } else { 0xf5f5f7 };
    match community {
        _ if chosen => [0x0d7a42, 0x30bf74][usize::from(dark)],
        Some(i) => wash(community_colour(i, dark), ground, 0.45),
        None => wash(0x141416, ground, if dark { 0.1 } else { 0.28 }),
    }
}

/// What the view last asked to see.
#[derive(Clone, Copy, PartialEq)]
struct Wanted {
    extent: Extent,
    dark: bool,
    chosen: Option<i64>,
}

/// Where the name of a building goes: the middle of its foot is on this point.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Spot {
    pub building: i64,
    pub at: Point,
}

/// What is under the pointer.
#[derive(Clone, Debug, PartialEq)]
pub enum Hit {
    /// A building of the site.
    Site(i64),
    /// Another one.
    Building(Arc<Shape>),
    Ground(LonLat),
}

pub struct SiteMap {
    map: Map,
    _context: Context,
    frames: Frames,
    pub film: Video,
    site: Arc<Site>,

    wanted: Option<Wanted>,
    /// What the map is drawn as.
    extent: Extent,
    dark: Option<bool>,
    chosen: Option<i64>,
    /// The layers of this app are on the style.
    dressed: bool,
    /// What the layers of the city and of the site show is not what they should.
    city_changed: bool,
    site_changed: bool,
    /// The camera is to frame the site as soon as the map has its size.
    frame_site: bool,

    known: Vec<Arc<Shape>>,
    placed: Vec<Placed>,
    city: GeoJson,
    /// The building the person points at that is not of the site.
    picked: Option<Arc<Shape>>,
    coverage: Coverage,
    /// What the last complete answer of 3DBAG covered.
    loaded: Option<Area>,
    /// The request under way, and what it covers.
    asking: Option<(u64, Area)>,
    asked: u64,
    answer: Arc<Mutex<Option<Heard>>>,
    look_at: Option<Instant>,
    camera: Option<CameraOptions>,

    spots: Vec<Spot>,
    /// The base map could not be loaded, or the map could not be drawn.
    trouble: Option<String>,
    /// Grows when something a view reads here changed.
    version: u64,
    /// The last frame said that the next one differs.
    more: bool,
    /// Nothing moves and nothing is waited for: no frame is asked for until something stirs.
    asleep: Arc<AtomicBool>,
    stir: Arc<dyn Fn() + Send + Sync>,
    /// Where a drag was last, and whether it turns the map.
    grip: Option<(Point, bool)>,
    /// The person wants no motion: the camera is where it goes at once.
    still: bool,
    free: Rect,
    /// Where to go as soon as it is drawn.
    goal: Option<Place>,
}

impl SiteMap {
    /// A map of `site`. `wake` is called, on any thread, when it has something to draw and is
    /// not being asked for frames.
    pub fn new(site: Site, wake: impl Fn() + Send + Sync + 'static) -> Result<SiteMap, String> {
        SiteMap::make(site, Arc::new(wake)).map_err(|e| e.message.to_string())
    }

    fn make(site: Site, wake: Arc<dyn Fn() + Send + Sync>) -> Result<SiteMap, Error> {
        let extent = Extent { width: 640, height: 480, scale: 1.0 };
        let context = context(&ContextOptions {
            user_agent: Some("ezcross-ems".into()),
            ..Default::default()
        })?;
        let mut map = context.create_map(MapOptions {
            size: Size::new(extent.width, extent.height),
            scale_factor: extent.scale,
            ..Default::default()
        })?;
        let frames = Frames::attach(&mut map, extent)?;
        let asleep = Arc::new(AtomicBool::new(false));
        let sleeping = Arc::clone(&asleep);
        let stir: Arc<dyn Fn() + Send + Sync> = Arc::new(move || {
            if sleeping.swap(false, Ordering::AcqRel) {
                wake();
            }
        });
        map.set_waker(Some(Arc::clone(&stir)));
        let placed = place(&site.buildings, &[]);
        let [lon, lat] = placed.first().map(|p| p.shape.centre).or(site.home).unwrap_or(EINDHOVEN);
        map.jump_to(&CameraOptions {
            center: Some(LatLng::new(lat, lon)?),
            zoom: Some(START_ZOOM),
            pitch: Some(PITCH),
            bearing: Some(BEARING),
            ..Default::default()
        });
        Ok(SiteMap {
            map,
            _context: context,
            frames,
            film: Video::from_url("map:").muted(true),
            site: Arc::new(site),
            wanted: None,
            extent,
            dark: None,
            chosen: None,
            dressed: false,
            city_changed: false,
            site_changed: false,
            frame_site: !placed.is_empty(),
            known: Vec::new(),
            placed,
            city: geojson(std::iter::empty()),
            picked: None,
            coverage: Coverage::Unknown,
            loaded: None,
            asking: None,
            asked: 0,
            answer: Arc::default(),
            look_at: None,
            camera: None,
            spots: Vec::new(),
            trouble: None,
            version: 0,
            more: false,
            asleep,
            stir,
            grip: None,
            still: false,
            free: Rect::default(),
            goal: None,
        })
    }

    // ---- What the view says and reads ----

    /// What is to be seen from the next frame on.
    pub fn show(&mut self, size: (f32, f32), scale: f32, dark: bool, chosen: Option<i64>) {
        let whole = |v: f32| (v.round() as u32).max(1);
        let extent =
            Extent { width: whole(size.0), height: whole(size.1), scale: f64::from(scale) };
        let wanted = Some(Wanted { extent, dark, chosen });
        if self.wanted != wanted {
            self.wanted = wanted;
            (self.stir)();
        }
    }

    /// Nothing floats on this part of the map. What is gone to comes into it.
    pub fn leave_free(&mut self, free: Rect) {
        self.free = free;
    }

    /// The camera over the middle of the free part, from which all of `points` is in it.
    fn framing(&self, points: &[LatLng]) -> Option<CameraOptions> {
        let (w, h) = (f64::from(self.extent.width), f64::from(self.extent.height));
        let [x, y] = [self.free.x, self.free.y].map(f64::from);
        let [right, bottom] = [self.free.right(), self.free.bottom()].map(f64::from);
        // The names stand above the roofs, so the sides get as much room as the web gives.
        let air = |length: f64| 140.0_f64.min(length / 4.0);
        let (across, down) = (air(right - x), air(bottom - y));
        let options = CameraFitOptions {
            margin: EdgeInsets {
                top: y + down,
                left: x + across,
                bottom: h - bottom + down,
                right: w - right + across,
            },
            // The margin alone would not move the middle.
            focus: Some(Focus::new((x + right) / 2.0 / w, (y + bottom) / 2.0 / h)),
            pitch: Some(PITCH),
            bearing: Some(BEARING),
            max_zoom: Some(CLOSEST_FIT),
            ..Default::default()
        };
        self.map.camera_for_lat_lngs(points, &options).ok()
    }

    pub fn stand_still(&mut self, still: bool) {
        self.still = still;
    }

    /// The buildings of the site are these now. The one that is picked became one of them, or
    /// took one in: its shape is kept.
    pub fn take_in(&mut self, site: Site) {
        let known = std::mem::take(&mut self.known);
        let picked = self.picked.take().map(|s| Shape::clone(&s));
        self.known = merge(known, picked.into_iter().collect(), MAX_KNOWN_SHAPES);
        (self.placed, self.city) = arrange(&site.buildings, &self.known);
        self.site = Arc::new(site);
        (self.city_changed, self.site_changed) = (true, true);
        if self.asking.take().is_some() {
            // Its answer is of the buildings there were. The same is asked again.
            self.look_at = Some(Instant::now());
        }
        self.version += 1;
        (self.stir)();
    }

    /// Points at a building that is not of the site, or at none.
    pub fn pick(&mut self, building: Option<Arc<Shape>>) {
        if self.picked != building {
            self.picked = building;
            self.site_changed = true;
            self.version += 1;
            (self.stir)();
        }
    }

    pub fn picked(&self) -> Option<&Shape> {
        self.picked.as_deref()
    }

    /// Every building there is can be seen here, so a place without one is a miss.
    pub fn detailed(&self) -> bool {
        matches!(self.coverage, Coverage::Detailed { .. })
    }

    /// Nobody asks for frames: `video_play` on the film does.
    pub fn asleep(&self) -> bool {
        self.asleep.load(Ordering::Acquire)
    }

    pub fn site(&self) -> &Site {
        &self.site
    }

    /// The buildings on the map, where the frame that is shown has them.
    pub fn spots(&self) -> &[Spot] {
        &self.spots
    }

    pub fn trouble(&self) -> Option<&str> {
        self.trouble.as_deref()
    }

    /// What there is to say about where the buildings are from.
    pub fn note(&self) -> Option<String> {
        if self.asking.is_some() {
            return Some("Loading detailed buildings (3DBAG)…".into());
        }
        note(self.coverage)
    }

    // ---- What the person does ----

    /// Takes hold of the map, to turn and tilt it or to move it.
    pub fn grab(&mut self, at: Point, turn: bool) {
        self.map.cancel_transitions();
        self.grip = Some((at, turn));
    }

    pub fn drag(&mut self, to: Point) {
        let Some((from, turn)) = self.grip.replace((to, self.grip.is_some_and(|g| g.1))) else {
            return;
        };
        if turn {
            self.turn(f64::from(to.x - from.x) * 0.4, f64::from(from.y - to.y) * 0.3);
        } else {
            self.slide(from, to);
        }
    }

    pub fn let_go(&mut self) {
        self.grip = None;
    }

    /// Moves the ground under `from` to `to`.
    fn slide(&mut self, from: Point, to: Point) {
        let view = self.map.view_converter();
        let ground = |p: Point| view.lat_lng_for_pixel(&pixel(p), WrapMode::Unwrapped).ok();
        let Some(((a, b), c)) = ground(from).zip(ground(to)).zip(self.camera_now().center) else {
            return;
        };
        let lat = c.latitude() + a.latitude() - b.latitude();
        let lon = c.longitude() + a.longitude() - b.longitude();
        if let Ok(center) = LatLng::new(lat.clamp(-85.0, 85.0), lon) {
            self.map.jump_to(&CameraOptions { center: Some(center), ..Default::default() });
        }
    }

    /// Moves the view by this many px, as an arrow key does.
    pub fn pan(&mut self, dx: f32, dy: f32) {
        let middle = Point::new(self.extent.width as f32 / 2.0, self.extent.height as f32 / 2.0);
        self.slide(Point::new(middle.x + dx, middle.y + dy), middle);
    }

    /// Turns the camera clockwise and tilts it to the horizon, in degrees.
    pub fn turn(&mut self, clockwise: f64, tilt: f64) {
        let now = self.camera_now();
        self.map.jump_to(&CameraOptions {
            bearing: now.bearing.map(|b| b + clockwise),
            pitch: now.pitch.map(|p| (p + tilt).clamp(0.0, 60.0)),
            ..Default::default()
        });
    }

    /// Multiplies the zoom by `factor`, about a point that stays where it is.
    pub fn zoom(&mut self, factor: f64, about: Option<Point>, ease: bool) {
        let Some(zoom) = self.camera_now().zoom else { return };
        let camera = CameraOptions {
            zoom: Some(zoom + factor.log2()),
            anchor: about.map(pixel),
            ..Default::default()
        };
        self.go(camera, ease);
    }

    /// Frames the site, or goes back to where the map opened when nothing is on it.
    pub fn fit(&mut self, ease: bool) {
        let points: Vec<LatLng> = self
            .placed
            .iter()
            .flat_map(|p| &p.shape.parts)
            .flat_map(|part| &part.polygon[0])
            .filter_map(|[lon, lat]| LatLng::new(*lat, *lon).ok())
            .collect();
        let camera = if points.is_empty() {
            let [lon, lat] = self.site.home.unwrap_or(EINDHOVEN);
            CameraOptions {
                center: LatLng::new(lat, lon).ok(),
                zoom: Some(START_ZOOM),
                pitch: Some(PITCH),
                bearing: Some(BEARING),
                ..Default::default()
            }
        } else {
            let Some(camera) = self.framing(&points) else { return };
            camera
        };
        self.go(camera, ease);
    }

    /// What is seen at a point. Without `site` its buildings are looked through: one drawn as a
    /// box may stand before the building it is.
    pub fn hit(&mut self, at: Point, site: bool) -> Option<Hit> {
        let layers = ["city-3d", "osm-3d", "site-3d"].map(String::from);
        let layers = layers[..if site { 3 } else { 2 }].to_vec();
        let options = RenderedQueryOptions::new(Some(layers), None);
        let hits = self
            .map
            .query_rendered_features(&RenderedQueryGeometry::Point(pixel(at)), &options)
            .ok()?;
        let ground =
            self.map.view_converter().lat_lng_for_pixel(&pixel(at), WrapMode::Wrapped).ok()?;
        let ground = [ground.longitude(), ground.latitude()];
        let Some(first) = hits.first() else { return Some(Hit::Ground(ground)) };
        let id = first.properties.get("id");
        if first.layer == "site-3d" {
            return match *id? {
                Property::Int(id) => Some(Hit::Site(id)),
                Property::Uint(id) => i64::try_from(id).ok().map(Hit::Site),
                Property::Double(id) => Some(Hit::Site(id as i64)),
                _ => None,
            };
        }
        let shape = if first.layer == "city-3d" {
            let Property::String(id) = id? else { return None };
            Arc::clone(self.known.iter().find(|s| &s.id == id)?)
        } else {
            let height = match first.properties.get("render_height") {
                Some(&Property::Double(h)) => h,
                Some(&Property::Uint(h)) => h as f64,
                Some(&Property::Int(h)) => h as f64,
                _ => 0.0,
            };
            let geometry = GeometryValue::from(first.geometry.as_ref()?);
            let geometry = serde_json::to_value(geojson::Geometry::new(geometry)).ok()?;
            let id = match &first.id {
                Identifier::Uint(id) => Some(id.to_string()),
                Identifier::Int(id) => Some(id.to_string()),
                _ => None,
            };
            let shape = osm_shape(&geometry, height.max(0.0), id)?;
            let roof = roof_over(ground, height, &self.camera_now(), self.extent.height)?;
            Arc::new(pick_part(shape, ground, roof))
        };
        // The site has it, though it is not drawn as this one.
        let of_site =
            |b: &&Building| point(b.latitude, b.longitude).is_some_and(|at| contains(&shape, at));
        Some(match self.site.buildings.iter().find(of_site).filter(|_| site) {
            Some(b) => Hit::Site(b.id),
            None => Hit::Building(shape),
        })
    }

    /// Goes to a place that was found.
    pub fn visit(&mut self, place: Place) {
        // When it is drawn: a panel that opens with this is not there yet.
        self.goal = Some(place);
        (self.stir)();
    }

    fn fly(&mut self, place: &Place) {
        let Some([lon, lat]) = place.at else { return };
        let [west, south, east, north] = place.bounds.unwrap_or([lon, lat, lon, lat]);
        let corners = [LatLng::new(south, west), LatLng::new(north, east)];
        let [Ok(from), Ok(to)] = corners else { return };
        let Some(camera) = self.framing(&[from, to]) else { return };
        if self.still {
            self.map.jump_to(&camera);
        } else {
            self.map.update_camera(&CameraUpdate {
                mode: CameraUpdateMode::Fly,
                camera,
                animation: AnimationOptions {
                    max_duration: Some(LONGEST_FLIGHT),
                    ..Default::default()
                },
                ..Default::default()
            });
        }
    }

    /// Loads again what could not be.
    pub fn retry(&mut self) {
        self.trouble = None;
        self.dark = None;
        self.loaded = None;
        self.camera = None;
        self.version += 1;
        (self.stir)();
    }

    fn camera_now(&self) -> CameraOptions {
        CameraOptions::from(self.map.camera())
    }

    fn go(&mut self, camera: CameraOptions, ease: bool) {
        if !ease || self.still {
            self.map.jump_to(&camera);
            return;
        }
        self.map.update_camera(&CameraUpdate {
            mode: CameraUpdateMode::Ease,
            camera,
            animation: AnimationOptions {
                duration: Some(Duration::from_millis(300)),
                ..Default::default()
            },
            ..Default::default()
        });
    }

    // ---- A frame ----

    fn next(&mut self) -> Option<Frame> {
        let wanted = self.wanted?;
        let drawn = self.draw(wanted);
        let frame = drawn.unwrap_or_else(|e| {
            self.fail(e.message.to_string());
            None
        });
        self.rest();
        frame
    }

    fn draw(&mut self, wanted: Wanted) -> Result<Option<Frame>, Error> {
        self.more = false;
        self.frames.give_back(&mut self.map)?;
        if self.extent != wanted.extent {
            self.frames.resize(&mut self.map, wanted.extent)?;
            self.extent = wanted.extent;
        }
        if std::mem::take(&mut self.frame_site) {
            self.fit(false);
        }
        if let Some(place) = self.goal.take() {
            self.fly(&place);
        }
        if self.dark != Some(wanted.dark) {
            self.dark = Some(wanted.dark);
            self.dressed = false;
            self.map.load_style_url(STYLES[usize::from(wanted.dark)]);
        }
        self.site_changed |= std::mem::replace(&mut self.chosen, wanted.chosen) != wanted.chosen;
        self.hear();
        self.dress()?;
        self.look();
        let dressed = self.dressed;
        let result = self.map.render(DemandMode::IfChanged)?;
        self.events()?;
        match result.disposition {
            FrameDisposition::Rendered => {}
            FrameDisposition::TargetNotReady => {
                self.more = true;
                return Ok(None);
            }
            _ => return Ok(None),
        }
        self.more = result.needs_repaint;
        let Some(texture) = self.frames.take(&mut self.map)? else { return Ok(None) };
        if !dressed {
            // Black, without a style. What was shown before stays until there is one.
            return Ok(None);
        }
        self.find_spots();
        let (width, height) = self.extent.pixels();
        Ok(Some(Frame { width, height, pixels: Pixels::Native(texture) }))
    }

    /// Whether nothing is left to draw or to wait for.
    fn rest(&mut self) {
        let soon = Instant::now() + Duration::from_secs(1);
        let due = self.map.repaint_at().is_some_and(|at| at <= soon);
        if self.more || due || self.look_at.is_some() || self.pending() {
            return;
        }
        self.asleep.store(true, Ordering::Release);
        // What came while it was going to sleep found it awake, and did not wake it.
        if self.pending() {
            self.asleep.store(false, Ordering::Release);
        }
    }

    fn pending(&self) -> bool {
        self.map.has_pending_update() || self.answer.lock().expect("no panic holds it").is_some()
    }

    fn fail(&mut self, why: String) {
        self.trouble = Some(why);
        self.version += 1;
    }

    fn events(&mut self) -> Result<(), Error> {
        for event in self.map.drain_events() {
            match event {
                MapEvent::StyleLoaded => self.raise()?,
                // The style names an image that its sprite has not: nothing is drawn for it, as
                // in the web's map, and not the magenta that stands for a missing one here.
                MapEvent::StyleImageMissing { id } => self.map.set_style_image(StyleImage {
                    id,
                    source: PremultipliedImage::from_vec(Size::new(1, 1), vec![0; 4]).into(),
                    pixel_ratio: 1.0,
                    sdf: false,
                    stretch_x: Default::default(),
                    stretch_y: Default::default(),
                    content: None,
                    text_fit_width: None,
                    text_fit_height: None,
                    keep_unused: false,
                })?,
                MapEvent::LoadingFailed(_) => self.fail("The base map can't be loaded.".into()),
                MapEvent::RenderError(e) => self.fail(e.message.to_string()),
                _ => {}
            }
        }
        Ok(())
    }

    /// Puts the raised buildings on a style that has just been loaded.
    fn raise(&mut self) -> Result<(), Error> {
        let dark = self.dark == Some(true);
        let layers = self.map.layer_infos();
        // The flat outlines would show through what is raised from them.
        for flat in layers.iter().filter(|l| l.source_layer.as_deref() == Some("building")) {
            self.map.set_style_layer_property(&flat.id, "visibility", r#""none""#)?;
        }
        // The dark style draws woods with a pattern that its sprite has not. Tiles that stay from
        // the light style draw magenta for it, and never tell that it is missing.
        for layer in layers.iter().filter(|l| l.layer_type == "fill") {
            if self.map.style().layer_property_json(&layer.id, "fill-pattern")?.is_some() {
                self.map.set_style_layer_property(&layer.id, "visibility", r#""none""#)?;
            }
        }
        let kinds: Vec<_> =
            layers.iter().map(|l| (&*l.layer_type, l.source_layer.as_deref())).collect();
        let names = street_names(&kinds).map(|at| layers[at].id.clone());
        // Its own light leaves the walls half as bright as the roofs, or less.
        self.map.set_style_root_property("light", r#"{"intensity":0.28}"#)?;
        let raised = |id: &str, source: &str, colour: Value| {
            json!({ "id": id, "type": "fill-extrusion", "source": source, "paint": {
                "fill-extrusion-color": colour, "fill-extrusion-height": ["get", "height"] } })
        };
        let options = GeoJsonSourceOptions::default();
        self.map.add_geojson_source("city", self.city.clone(), &options)?;
        self.map.add_geojson_source("site", self.site_shapes(), &options)?;
        self.map.add_geojson_source("picked", self.picked_shape(), &options)?;
        let mut osm = raised("osm-3d", "openmaptiles", css(city_colour(dark)).into());
        osm["source-layer"] = "building".into();
        osm["minzoom"] = 14.into();
        osm["paint"]["fill-extrusion-height"] = json!(["coalesce", ["get", "render_height"], 0]);
        osm["paint"]["fill-extrusion-base"] = json!(["coalesce", ["get", "render_min_height"], 0]);
        for layer in [
            osm,
            raised("city-3d", "city", css(city_colour(dark)).into()),
            raised("site-3d", "site", json!(["get", "colour"])),
            raised("picked-3d", "picked", css(picked_colour(dark)).into()),
        ] {
            self.map.add_style_layer_json(&layer.to_string(), names.as_deref())?;
        }
        self.dressed = true;
        (self.city_changed, self.site_changed) = (false, false);
        self.dress_coverage()
    }

    /// Shows what changed about the buildings.
    fn dress(&mut self) -> Result<(), Error> {
        if !self.dressed {
            return Ok(()); // `raise` does it once the style is there
        }
        if std::mem::take(&mut self.city_changed) {
            self.map.set_geojson_source_data("city", self.city.clone())?;
            self.dress_coverage()?;
        }
        if std::mem::take(&mut self.site_changed) {
            self.map.set_geojson_source_data("site", self.site_shapes())?;
            self.map.set_geojson_source_data("picked", self.picked_shape())?;
        }
        Ok(())
    }

    fn picked_shape(&self) -> GeoJson {
        let shape = self.picked.as_deref().map(|s| swell(s, OUT));
        geojson(shape.iter().map(|s| (s, json!({}))))
    }

    /// Where 3DBAG has the buildings its shapes are drawn, and the base map's are not.
    fn dress_coverage(&mut self) -> Result<(), Error> {
        let detailed = matches!(self.coverage, Coverage::Detailed { .. });
        for (layer, on) in [("city-3d", detailed), ("osm-3d", !detailed)] {
            let seen = if on { r#""visible""# } else { r#""none""# };
            self.map.set_style_layer_property(layer, "visibility", seen)?;
        }
        Ok(())
    }

    fn site_shapes(&self) -> GeoJson {
        let dark = self.dark == Some(true);
        let shapes: Vec<Shape> = self.placed.iter().map(|p| swell(&p.shape, OUT)).collect();
        geojson(self.placed.iter().zip(&shapes).map(|(p, shape)| {
            let id = p.building;
            let community = self.site.communities.iter().position(|c| c.building_ids.contains(&id));
            let colour = site_colour(self.chosen == Some(id), community, dark);
            (shape, json!({ "id": id, "colour": css(colour) }))
        }))
    }

    /// Takes the answer of 3DBAG, when it came.
    fn hear(&mut self) {
        let answer = self.answer.lock().expect("no panic holds it").take();
        let Some((id, answer)) = answer else { return };
        let Some((_, area)) = self.asking.take_if(|a| a.0 == id) else { return };
        self.version += 1;
        (self.city_changed, self.site_changed) = (true, true);
        match answer {
            Some(a) => {
                self.loaded = (!a.truncated).then_some(area);
                self.coverage = if a.count == 0 {
                    Coverage::Empty
                } else {
                    Coverage::Detailed { count: a.count, truncated: a.truncated }
                };
                (self.known, self.placed, self.city) = (a.known, a.placed, a.city);
            }
            None => {
                self.loaded = None;
                self.coverage = Coverage::Failed;
            }
        }
    }

    /// Asks 3DBAG for what the camera shows, once it has settled.
    fn look(&mut self) {
        let camera = self.camera_now();
        if self.camera.as_ref() != Some(&camera) {
            // The first look is at once: nothing moved yet.
            let wait = if self.camera.is_some() { SETTLE } else { Duration::ZERO };
            self.look_at = Some(Instant::now() + wait);
            self.camera = Some(camera);
        }
        if self.look_at.is_none_or(|at| Instant::now() < at) {
            return;
        }
        self.look_at = None;
        let (Some(zoom), Some(centre)) = (camera.zoom, camera.center) else { return };
        let Ok(b) = self.map.lat_lng_bounds_for_camera(&camera) else { return };
        let view = [b.west(), b.south(), b.east(), b.north()];
        let centre = [centre.longitude(), centre.latitude()];
        let before = (self.coverage, self.asking.is_some());
        match look(zoom, view, centre, self.loaded) {
            Look::Known => self.asking = None,
            away @ (Look::Far | Look::Outside) => {
                (self.loaded, self.asking) = (None, None);
                self.coverage = if away == Look::Far { Coverage::Far } else { Coverage::Outside };
            }
            Look::Ask(area) => {
                self.asked += 1;
                let id = self.asked;
                self.asking = Some((id, area));
                let (known, site) = (self.known.clone(), Arc::clone(&self.site));
                let (answer, stir) = (Arc::clone(&self.answer), Arc::clone(&self.stir));
                std::thread::spawn(move || {
                    let found = ask(area, known, &site.buildings);
                    let mut slot = answer.lock().expect("no panic holds it");
                    // A slow answer to an earlier question does not replace a later one.
                    if slot.as_ref().is_none_or(|(other, _)| *other < id) {
                        *slot = Some((id, found));
                    }
                    drop(slot);
                    stir();
                });
            }
        }
        if before != (self.coverage, self.asking.is_some()) {
            self.version += 1;
            // Without the layers there is nothing to switch: `raise` looks at the coverage.
            if self.dressed
                && let Err(e) = self.dress_coverage()
            {
                self.fail(e.message.to_string());
            }
        }
    }

    /// Where the buildings are in the frame that was just drawn: their names go with it.
    fn find_spots(&mut self) {
        let now = self.camera_now();
        let (Some(zoom), Some(centre)) = (now.zoom, now.center) else { return };
        let round = 40_075_016.686 * centre.latitude().to_radians().cos();
        let px_per_m = 512.0 * zoom.exp2() / round * now.pitch.unwrap_or(0.0).to_radians().sin();
        let spots: Vec<Spot> = self
            .placed
            .iter()
            .filter_map(|p| {
                let [lon, lat] = p.shape.centre;
                let ground = self.map.pixel_for_lat_lng(&LatLng::new(lat, lon).ok()?).point;
                let top = ground.y - p.shape.height() * px_per_m - 8.0;
                Some(Spot { building: p.building, at: Point::new(ground.x as f32, top as f32) })
            })
            .collect();
        if self.spots != spots {
            self.spots = spots;
            self.version += 1;
        }
    }
}

/// The first of a style's layers, each with its type and what it draws, that belongs above the
/// raised buildings: the names that follow the streets. Not the first name of all, as in the dark
/// style that of the water comes before the streets, and they would run over the roofs.
fn street_names(layers: &[(&str, Option<&str>)]) -> Option<usize> {
    let street = layers.iter().rposition(|l| l.0 == "line" && l.1 != Some("boundary"));
    let above = street.map_or(0, |at| at + 1);
    layers[above..].iter().position(|l| l.0 == "symbol").map(|at| above + at)
}

/// The point that lies under the line from the camera to `ground` where that line is `height`
/// metres high. `tall` is how high the view is, in px.
fn roof_over(ground: LonLat, height: f64, camera: &CameraOptions, tall: u32) -> Option<LonLat> {
    let centre = camera.center?;
    // The world as a square of 1: Mercator's.
    let flat = |[lon, lat]: LonLat| {
        let north = (std::f64::consts::FRAC_PI_4 + lat.to_radians() / 2.0).tan().ln();
        [(lon + 180.0) / 360.0, 0.5 - north / std::f64::consts::TAU]
    };
    let round = 40_075_016.686 * centre.latitude().to_radians().cos();
    // Its camera is one and a half views away from what it looks at.
    let away = 1.5 * f64::from(tall) / (512.0 * camera.zoom?.exp2());
    let (tilt, turn) = (camera.pitch?.to_radians(), camera.bearing?.to_radians());
    let c = flat([centre.longitude(), centre.latitude()]);
    let eye = [c[0] - turn.sin() * away * tilt.sin(), c[1] + turn.cos() * away * tilt.sin()];
    let t = (height / round / (away * tilt.cos())).clamp(0.0, 1.0);
    let g = flat(ground);
    let (x, y) = (g[0] + (eye[0] - g[0]) * t, g[1] + (eye[1] - g[1]) * t);
    let north = (0.5 - y) * std::f64::consts::TAU;
    let lat = 2.0 * north.exp().atan() - std::f64::consts::FRAC_PI_2;
    Some([x * 360.0 - 180.0, lat.to_degrees()])
}

fn pixel(p: Point) -> ScreenCoordinate {
    ScreenCoordinate { x: f64::from(p.x), y: f64::from(p.y) }
}

fn note(coverage: Coverage) -> Option<String> {
    let osm = "OpenStreetMap buildings are shown where they are mapped.";
    Some(match coverage {
        Coverage::Unknown => return None,
        Coverage::Far => {
            "Zoom in to load detailed buildings in the Netherlands (3DBAG).".to_string()
        }
        Coverage::Detailed { count, truncated: true } => {
            format!("3DBAG: the first {count} buildings are shown. Zoom in for the rest.")
        }
        Coverage::Detailed { count: 1, .. } => "3DBAG: 1 detailed building.".into(),
        Coverage::Detailed { count, .. } => format!("3DBAG: {count} detailed buildings."),
        Coverage::Outside => format!("Outside the Netherlands, where 3DBAG has no data. {osm}"),
        Coverage::Empty => format!("No 3DBAG buildings here. {osm}"),
        Coverage::Failed => "Detailed buildings could not be loaded. OpenStreetMap buildings are \
                             shown, and yours without a loaded outline are drawn as boxes."
            .into(),
    })
}

/// How many buildings of `site` have no point, by name.
pub fn unplaced(site: &Site) -> impl Iterator<Item = &Building> {
    site.buildings.iter().filter(|b| point(b.latitude, b.longitude).is_none())
}

// ---- The map as a video of weft ----

/// The map that is open, for weft to find when it opens the film.
#[derive(Clone, Default)]
pub struct Stage(Rc<RefCell<Weak<RefCell<SiteMap>>>>);

impl Stage {
    pub fn set(&self, map: &Rc<RefCell<SiteMap>>) {
        *self.0.borrow_mut() = Rc::downgrade(map);
    }
}

/// Films are maps here: the app has no other video and no sound.
impl media::Backend for Stage {
    fn open_video(&self, _: &media::Source) -> Result<Box<dyn VideoDecoder>, MediaError> {
        let map = self.0.borrow().upgrade().ok_or(MediaError::Unsupported)?;
        // A frame that was drawn for an earlier showing is gone with it.
        map.borrow_mut().map.trigger_repaint();
        Ok(Box::new(Film(Rc::downgrade(&map))))
    }

    fn open_audio(&self, _: &media::Source) -> Result<Box<dyn media::AudioPlayer>, MediaError> {
        Err(MediaError::Unsupported)
    }

    fn microphone_permission(&self) -> Permission {
        Permission::Unsupported
    }

    fn request_microphone(&self, done: Box<dyn FnOnce(Permission) + Send>) {
        done(Permission::Unsupported);
    }

    fn start_recording(&self, _: f64) -> Result<Box<dyn media::Recorder>, MediaError> {
        Err(MediaError::Unsupported)
    }
}

/// The film has ended while the map sleeps, so weft asks for nothing until it is played again.
/// Its position is the version of what a view reads, so a view that asked for the state of the
/// film is run again when that changed. weft keeps a film until after the app has ended, when a map
/// can no longer be let go of, so the map is the editor's alone.
struct Film(Weak<RefCell<SiteMap>>);

impl VideoDecoder for Film {
    fn play(&mut self, _: f64) {
        if let Some(map) = self.0.upgrade() {
            map.borrow().asleep.store(false, Ordering::Release);
        }
    }

    fn pause(&mut self, _: f64) {}

    fn seek(&mut self, _: f64, _: f64) {}

    fn set_volume(&mut self, _: f32) {}

    fn set_muted(&mut self, _: bool) {}

    fn poll(&mut self, _: f64) -> Poll {
        let Some(map) = self.0.upgrade() else {
            return Poll { ended: true, ..Default::default() };
        };
        let map = map.borrow();
        Poll {
            position: map.version as f64,
            size: Some(map.extent.pixels()),
            ready: true,
            ended: map.asleep(),
            ..Default::default()
        }
    }

    fn frame(&mut self) -> Option<Frame> {
        let map = self.0.upgrade()?;
        let mut map = map.borrow_mut();
        if map.asleep() { None } else { map.next() }
    }

    fn captions(&self) -> Vec<media::CaptionTrack> {
        Vec::new()
    }

    fn select_caption(&mut self, _: Option<usize>) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    const DOMMEL: LonLat = [5.49, 51.448];
    const NEAR: Area = [5.489, 51.447, 5.491, 51.449];

    #[test]
    fn a_view_asks_only_for_what_it_can_get_and_has_not() {
        assert_eq!(look(14.9, NEAR, DOMMEL, None), Look::Far);
        let stockholm = [18.06, 59.32, 18.08, 59.34];
        assert_eq!(look(16.0, stockholm, [18.07, 59.33], None), Look::Outside);
        assert_eq!(look(16.0, NEAR, DOMMEL, None), Look::Ask(NEAR));
        assert_eq!(look(16.0, NEAR, DOMMEL, Some(NEAR)), Look::Known);
        let moved = [5.4895, 51.447, 5.4915, 51.449];
        assert_eq!(look(16.0, moved, [5.4905, 51.448], Some(NEAR)), Look::Ask(moved));
    }

    #[test]
    fn buildings_stand_over_the_streets_and_under_their_names() {
        let water = ("symbol", Some("water_name"));
        let street = ("line", Some("transportation"));
        let name = ("symbol", Some("transportation_name"));
        let border = ("line", Some("boundary"));
        assert_eq!(street_names(&[("fill", None), water, street, name, border, name]), Some(3));
        assert_eq!(street_names(&[street, border, name]), Some(2));
        assert_eq!(street_names(&[water]), Some(0));
        assert_eq!(street_names(&[name, street]), None);
    }

    #[test]
    fn a_line_of_sight_passes_over_what_is_nearer_the_camera() {
        // Looking north from 45 degrees, at a point in the middle of the view.
        let camera = CameraOptions {
            center: LatLng::new(DOMMEL[1], DOMMEL[0]).ok(),
            zoom: Some(17.0),
            pitch: Some(45.0),
            bearing: Some(0.0),
            ..Default::default()
        };
        let [lon, lat] = roof_over(DOMMEL, 10.0, &camera, 800).unwrap();
        // At that tilt it is as far south as it is high.
        assert!((lon - DOMMEL[0]).abs() < 1e-9);
        let south = (DOMMEL[1] - lat) * 111_320.0;
        assert!((south - 10.0).abs() < 0.1, "{south} m");
        let ground = roof_over(DOMMEL, 0.0, &camera, 800).unwrap();
        assert!((ground[1] - DOMMEL[1]).abs() < 1e-9);
    }

    #[test]
    fn a_wash_is_between_its_ground_and_its_ink() {
        assert_eq!(wash(0x000000, 0xffffff, 0.0), 0xffffff);
        assert_eq!(wash(0x102030, 0xffffff, 1.0), 0x102030);
        assert_eq!(css(wash(0xff0000, 0x0000ff, 0.5)), "#800080");
    }
}
