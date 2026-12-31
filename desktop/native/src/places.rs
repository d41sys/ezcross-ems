//! Addresses and places by name, and the address of a point, from Nominatim, the geocoder of
//! OpenStreetMap. A port of that half of `frontend/lib/api/site-map.ts`: change both together.
//!
//! Its rules allow what a person asked for, not a search with every letter, and at most one
//! request a second from an app that says which it is.

use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::Value;

use crate::shapes::{Area, LonLat, point};

pub const NOMINATIM: &str = "https://nominatim.openstreetmap.org";
const AGENT: &str =
    concat!("ezcross-ems/", env!("CARGO_PKG_VERSION"), " (+https://github.com/d41sys/ezcross-ems)");
const BETWEEN: Duration = Duration::from_secs(1);

/// Something to go to on the map.
#[derive(Clone, Debug, PartialEq)]
pub struct Place {
    pub name: String,
    /// What tells it from others of that name.
    pub about: String,
    /// The building of the site it is, if it is one.
    pub building: Option<i64>,
    /// Where it is. A building of the site may be nowhere yet.
    pub at: Option<LonLat>,
    pub bounds: Option<Area>,
}

/// The geocoder did not answer, or not with what it should.
#[derive(Debug, PartialEq, Eq)]
pub struct NoAnswer;

#[derive(Clone)]
pub struct Geocoder {
    base: String,
    agent: ureq::Agent,
    /// When the last request was made. One that comes too early waits here.
    last: Arc<Mutex<Option<Instant>>>,
}

impl Geocoder {
    pub fn new(base: &str) -> Geocoder {
        let config = ureq::Agent::config_builder()
            .timeout_global(Some(Duration::from_secs(20)))
            .user_agent(AGENT)
            .build();
        Geocoder { base: base.into(), agent: config.into(), last: Arc::default() }
    }

    fn ask(&self, path: &str, query: &[(&str, &str)]) -> Result<Value, NoAnswer> {
        {
            let mut last = self.last.lock().expect("no panic holds it");
            if let Some(early) = last.and_then(|at| BETWEEN.checked_sub(at.elapsed())) {
                std::thread::sleep(early);
            }
            *last = Some(Instant::now());
        }
        let request = self.agent.get(format!("{}{path}", self.base));
        let answer = request.query_pairs(query.iter().copied()).query("format", "jsonv2").call();
        answer.map_err(|_| NoAnswer)?.body_mut().read_json().map_err(|_| NoAnswer)
    }

    /// Addresses and places that match what the person typed, best first.
    pub fn search(&self, words: &str) -> Result<Vec<Place>, NoAnswer> {
        places_from(&self.ask("/search", &[("q", words), ("limit", "6")])?).ok_or(NoAnswer)
    }

    /// The street address at a point, where there is one.
    pub fn address(&self, [lon, lat]: LonLat) -> Result<Option<String>, NoAnswer> {
        let (lat, lon) = (lat.to_string(), lon.to_string());
        let query = [("lat", &*lat), ("lon", &*lon), ("zoom", "18"), ("addressdetails", "1")];
        Ok(address_from(&self.ask("/reverse", &query)?))
    }
}

/// A number, or one in quotes as Nominatim writes them.
fn number(v: &Value) -> Option<f64> {
    v.as_f64().or_else(|| v.as_str()?.trim().parse().ok()).filter(|n| n.is_finite())
}

/// An answer to a search as places. One without a name or a usable position is left out.
fn places_from(answer: &Value) -> Option<Vec<Place>> {
    let place = |row: &Value| {
        let words = row["display_name"].as_str()?.trim();
        let at = point(number(&row["lat"]), number(&row["lon"]))?;
        // Its own order: south, north, west, east.
        let sides: Option<Vec<f64>> =
            row["boundingbox"].as_array().and_then(|b| b.iter().map(number).collect());
        let bounds = match sides.as_deref() {
            Some(&[south, north, west, east]) => {
                let usable = point(Some(south), Some(west)).and(point(Some(north), Some(east)));
                usable
                    .filter(|_| south <= north && west <= east)
                    .map(|_| [west, south, east, north])
            }
            _ => None,
        };
        // A house has its number before its street, and is not known by it.
        let parts: Vec<&str> = words.split(", ").collect();
        let numbered = parts[0].starts_with(|c: char| c.is_ascii_digit()) && parts.len() > 1;
        let (name, rest) = if numbered {
            (format!("{} {}", parts[1], parts[0]), &parts[2..])
        } else {
            (parts[0].to_string(), &parts[1..])
        };
        (!name.is_empty()).then(|| Place {
            name,
            about: rest.join(", "),
            building: None,
            at: Some(at),
            bounds,
        })
    };
    Some(answer.as_array()?.iter().filter_map(place).collect())
}

/// Street and number, postcode and city; or the start of the full name when it has neither.
fn address_from(answer: &Value) -> Option<String> {
    let first = |keys: &[&str]| {
        let of = |key: &&str| answer["address"][*key].as_str().map(str::trim);
        keys.iter().filter_map(of).find(|w| !w.is_empty()).unwrap_or_default()
    };
    let join = |words: [&str; 2], with: &str| {
        words.into_iter().filter(|w| !w.is_empty()).collect::<Vec<_>>().join(with)
    };
    let road = first(&["road", "pedestrian", "footway", "neighbourhood", "suburb"]);
    let city = first(&["city", "town", "village", "municipality", "county"]);
    let street = join([road, first(&["house_number"])], " ");
    let address = join([&street, &join([first(&["postcode"]), city], " ")], ", ");
    if !address.is_empty() {
        return Some(address);
    }
    let name: Vec<&str> =
        answer["display_name"].as_str()?.split(',').take(3).map(str::trim).collect();
    let name = name.into_iter().filter(|w| !w.is_empty()).collect::<Vec<_>>().join(", ");
    (!name.is_empty()).then_some(name)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_search_gives_the_places_that_can_be_gone_to() {
        let answer = json!([
            { "display_name": "17, Stationsplein, Centrum, Eindhoven", "lat": "51.4432", "lon": "5.4797",
              "boundingbox": ["51.443", "51.444", "5.479", "5.480"] },
            { "display_name": "Eindhoven", "lat": 51.4, "lon": 5.4, "boundingbox": ["2", "1", "3", "4"] },
            { "display_name": "Nowhere", "lat": "", "lon": "5" },
            { "display_name": "Too far", "lat": "91", "lon": "5" },
            { "lat": "51", "lon": "5" },
        ]);
        let places = places_from(&answer).unwrap();
        let told: Vec<_> = places.iter().map(|p| (&*p.name, &*p.about, p.at, p.bounds)).collect();
        assert_eq!(
            told,
            [
                (
                    "Stationsplein 17",
                    "Centrum, Eindhoven",
                    Some([5.4797, 51.4432]),
                    Some([5.479, 51.443, 5.48, 51.444])
                ),
                ("Eindhoven", "", Some([5.4, 51.4]), None),
            ]
        );
        assert_eq!(places_from(&json!({ "error": "busy" })), None);
    }

    #[test]
    fn an_address_is_the_street_and_the_city_or_what_there_is() {
        let of = |v: Value| address_from(&v);
        let full = json!({ "address": { "road": "Dommelstraat", "house_number": "12",
            "postcode": "5611 CK", "city": "Eindhoven" }, "display_name": "long" });
        assert_eq!(of(full).as_deref(), Some("Dommelstraat 12, 5611 CK Eindhoven"));
        let village = json!({ "address": { "road": " ", "suburb": "Noord", "village": "Son" } });
        assert_eq!(of(village).as_deref(), Some("Noord, Son"));
        let sea = json!({ "address": {}, "display_name": "North Sea, , Europe, Earth" });
        assert_eq!(of(sea).as_deref(), Some("North Sea, Europe"));
        assert_eq!(of(json!({ "error": "Unable to geocode" })), None);
    }
}
