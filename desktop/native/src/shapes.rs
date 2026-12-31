//! The outlines of buildings, and which of them are the site's. A port of
//! `frontend/lib/building-shapes.ts`: change both together.

use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use serde_json::Value;

use crate::api::Building;

/// Longitude, latitude: the order maps and GeoJSON use.
pub type LonLat = [f64; 2];
/// West, south, east, north in degrees.
pub type Area = [f64; 4];

/// How far a saved point may be from the middle of a building it is taken for.
const SNAP_M: f64 = 30.0;
const STOREY_M: f64 = 3.0;
const M_PER_DEG_LAT: f64 = 110_540.0;
/// A rough box round the Netherlands: where asking 3DBAG can find anything.
const NETHERLANDS: Area = [3.3, 50.7, 7.25, 53.6];

#[derive(Clone, Debug, PartialEq)]
pub struct Part {
    /// The outline on the ground, then its courtyards.
    pub polygon: Vec<Vec<LonLat>>,
    pub height: f64,
}

/// One registered building.
#[derive(Clone, Debug, PartialEq)]
pub struct Shape {
    pub id: String,
    pub parts: Vec<Part>,
    pub centre: LonLat,
}

impl Shape {
    pub fn height(&self) -> f64 {
        self.parts.iter().map(|p| p.height).fold(0.0, f64::max)
    }
}

/// A building of the site that has a point, with the shape it is drawn as.
#[derive(Clone, Debug, PartialEq)]
pub struct Placed {
    pub building: i64,
    pub shape: Arc<Shape>,
}

fn m_per_deg_lon(lat: f64) -> f64 {
    (111_320.0 * lat.clamp(-89.999, 89.999).to_radians().cos()).max(1e-6)
}

fn metres_between(a: LonLat, b: LonLat) -> f64 {
    ((a[0] - b[0]) * m_per_deg_lon(a[1])).hypot((a[1] - b[1]) * M_PER_DEG_LAT)
}

/// The saved point of a building or an environment.
pub fn point(latitude: Option<f64>, longitude: Option<f64>) -> Option<LonLat> {
    let (lat, lon) = (latitude?, longitude?);
    (lat.abs() <= 90.0 && lon.abs() <= 180.0).then_some([lon, lat])
}

fn inside(at: LonLat, ring: &[LonLat]) -> bool {
    let mut hit = false;
    let mut last = match ring.last() {
        Some(p) => *p,
        None => return false,
    };
    for &p in ring {
        if (p[1] > at[1]) != (last[1] > at[1])
            && at[0] < (last[0] - p[0]) * (at[1] - p[1]) / (last[1] - p[1]) + p[0]
        {
            hit = !hit;
        }
        last = p;
    }
    hit
}

fn centre_of(parts: &[Part]) -> LonLat {
    let points = || parts.iter().flat_map(|p| &p.polygon[0]);
    let n = points().count() as f64;
    [points().map(|p| p[0]).sum::<f64>() / n, points().map(|p| p[1]).sum::<f64>() / n]
}

fn ring(value: &Value) -> Option<Vec<LonLat>> {
    let points: Option<Vec<LonLat>> = value
        .as_array()?
        .iter()
        .map(|p| Some([p.get(0)?.as_f64()?, p.get(1)?.as_f64()?]))
        .collect();
    points.filter(|p| p.len() >= 4)
}

/// A 3DBAG answer as shapes: the parts of one registered building become one shape. Anything
/// that is not a usable outline is left out.
pub fn shapes_from(answer: &Value) -> Vec<Shape> {
    let mut shapes: Vec<Shape> = Vec::new();
    let mut at: HashMap<&str, usize> = HashMap::new();
    for feature in answer["features"].as_array().into_iter().flatten() {
        let (geometry, properties) = (&feature["geometry"], &feature["properties"]);
        let id = properties["identificatie"].as_str().unwrap_or_default().trim();
        if geometry["type"] != "Polygon" || id.is_empty() {
            continue;
        }
        let rings: Option<Vec<_>> =
            geometry["coordinates"].as_array().into_iter().flatten().map(ring).collect();
        let Some(polygon) = rings.filter(|r| !r.is_empty()) else { continue };
        let roof = properties["b3_z_dak_70p"].as_f64().zip(properties["b3_z_maaiveld"].as_f64());
        let height = roof.map_or(2.0 * STOREY_M, |(roof, ground)| STOREY_M.max(roof - ground));
        let i = *at.entry(id).or_insert_with(|| {
            shapes.push(Shape { id: id.into(), parts: Vec::new(), centre: [0.0; 2] });
            shapes.len() - 1
        });
        shapes[i].parts.push(Part { polygon, height });
    }
    for s in &mut shapes {
        s.centre = centre_of(&s.parts);
    }
    shapes
}

/// Whether a point is in a building, and not in a courtyard of it.
pub fn contains(shape: &Shape, at: LonLat) -> bool {
    shape.parts.iter().any(|p| {
        let mut rings = p.polygon.iter();
        rings.next().is_some_and(|r| inside(at, r)) && !rings.any(|r| inside(at, r))
    })
}

/// A building of OpenStreetMap, from the outline the base map has of it as GeoJSON.
pub fn osm_shape(geometry: &Value, height: f64, id: Option<String>) -> Option<Shape> {
    let of = |rings: &Value| -> Option<Part> {
        let polygon: Vec<_> = rings.as_array()?.iter().map(ring).collect::<Option<_>>()?;
        (!polygon.is_empty()).then_some(Part { polygon, height })
    };
    let coordinates = &geometry["coordinates"];
    let parts: Vec<Part> = match geometry["type"].as_str()? {
        "Polygon" => vec![of(coordinates)?],
        "MultiPolygon" => coordinates.as_array()?.iter().map(of).collect::<Option<_>>()?,
        _ => return None,
    };
    let [lon, lat] = parts.first()?.polygon[0][0];
    let id = id.unwrap_or_else(|| format!("{lon}:{lat}"));
    Some(Shape { id: format!("osm-{id}"), centre: centre_of(&parts), parts })
}

/// The base map may have buildings that are not one as one shape. This is the part of `shape`
/// that is seen first on the line from the camera to `ground`: it passes over `roof` at the
/// height of the building.
pub fn pick_part(shape: Shape, ground: LonLat, roof: LonLat) -> Shape {
    if shape.parts.len() < 2 {
        return shape;
    }
    let (dx, dy) = (roof[0] - ground[0], roof[1] - ground[1]);
    // How near the camera the line meets a wall: 0 on the ground, 1 at the roof.
    let wall = |a: LonLat, b: LonLat| {
        let (ex, ey) = (b[0] - a[0], b[1] - a[1]);
        let (rx, ry) = (a[0] - ground[0], a[1] - ground[1]);
        let across = dx * ey - dy * ex;
        let (t, u) = ((rx * ey - ry * ex) / across, (rx * dy - ry * dx) / across);
        (across != 0.0 && (0.0..=1.0).contains(&t) && (0.0..=1.0).contains(&u)).then_some(t)
    };
    let nearness = |part: &Part| {
        let mut rings = part.polygon.iter();
        if rings.next().is_some_and(|r| inside(roof, r)) && !rings.any(|r| inside(roof, r)) {
            return 2.0; // the roof itself
        }
        let walls = part.polygon.iter().flat_map(|r| r.windows(2)).filter_map(|w| wall(w[0], w[1]));
        walls.fold(-1.0, f64::max)
    };
    let at = (0..shape.parts.len())
        .max_by(|a, b| nearness(&shape.parts[*a]).total_cmp(&nearness(&shape.parts[*b])))
        .expect("it has parts");
    let parts = vec![shape.parts[at].clone()];
    Shape { id: format!("{}:{at}", shape.id), centre: centre_of(&parts), parts }
}

/// `shape` with its walls and its roof this many metres further out, so that it hides the same
/// building when another layer draws that too.
pub fn swell(shape: &Shape, by: f64) -> Shape {
    let grow = |(hole, points): (usize, &Vec<LonLat>)| {
        let (mx, my) = (m_per_deg_lon(points[0][1]), M_PER_DEG_LAT);
        let n = points.len() - 1; // the last point is the first
        let cross = |a: LonLat, b: LonLat| a[0] * b[1] - b[0] * a[1];
        let from = |p: LonLat| [p[0] - points[0][0], p[1] - points[0][1]];
        let area: f64 = points.windows(2).map(|w| cross(from(w[0]), from(w[1]))).sum();
        // A courtyard gets smaller.
        let out = if (area > 0.0) == (hole == 0) { by } else { -by };
        let normal = |a: LonLat, b: LonLat| {
            let (x, y) = ((b[0] - a[0]) * mx, (b[1] - a[1]) * my);
            let length = x.hypot(y).max(1e-9);
            (y / length, -x / length)
        };
        let mut grown: Vec<LonLat> = (0..n)
            .map(|i| {
                let a = normal(points[(i + n - 1) % n], points[i]);
                let b = normal(points[i], points[(i + 1) % n]);
                // Where the two walls meet once both are moved. A sharp corner is not drawn out.
                let k = out / (1.0 + a.0 * b.0 + a.1 * b.1).max(0.5);
                [points[i][0] + (a.0 + b.0) * k / mx, points[i][1] + (a.1 + b.1) * k / my]
            })
            .collect();
        grown.push(grown[0]);
        grown
    };
    let parts = shape.parts.iter().map(|p| Part {
        polygon: p.polygon.iter().enumerate().map(grow).collect(),
        height: p.height + by,
    });
    Shape { id: shape.id.clone(), parts: parts.collect(), centre: shape.centre }
}

/// `area` cut down to at most `half` metres either side of `centre`: a tilted camera sees far
/// further than a request should cover.
pub fn clamp_area(area: Area, centre: LonLat, half: f64) -> Area {
    let (dx, dy) = (half / m_per_deg_lon(centre[1]), half / M_PER_DEG_LAT);
    [
        area[0].max(centre[0] - dx),
        area[1].max(centre[1] - dy),
        area[2].min(centre[0] + dx),
        area[3].min(centre[1] + dy),
    ]
}

pub fn covers(outer: Area, inner: Area) -> bool {
    outer[0] <= inner[0] && outer[1] <= inner[1] && outer[2] >= inner[2] && outer[3] >= inner[3]
}

pub fn overlaps_netherlands(area: Area) -> bool {
    let nl = NETHERLANDS;
    area[0] <= nl[2] && area[2] >= nl[0] && area[1] <= nl[3] && area[3] >= nl[1]
}

/// `known` with what was found, the least recently seen first and dropped past `limit`. A shape
/// that was known stays the one it was.
pub fn merge(known: Vec<Arc<Shape>>, found: Vec<Shape>, limit: usize) -> Vec<Arc<Shape>> {
    let seen: HashSet<&str> = found.iter().map(|s| s.id.as_str()).collect();
    let (mut again, mut all): (HashMap<String, Arc<Shape>>, Vec<_>) = (HashMap::new(), Vec::new());
    for shape in known {
        if seen.contains(shape.id.as_str()) {
            again.insert(shape.id.clone(), shape);
        } else {
            all.push(shape);
        }
    }
    all.extend(found.into_iter().map(|s| again.remove(&s.id).unwrap_or_else(|| Arc::new(s))));
    all.drain(..all.len().saturating_sub(limit));
    all
}

/// A box as large as the floor area of a building says, at its point.
fn box_of(building: &Building, at: LonLat) -> Shape {
    let floors = building.num_floors.filter(|n| *n >= 1.0).unwrap_or(1.0);
    let area = building.floor_area_m2.filter(|a| *a > 0.0).unwrap_or(0.0);
    let half = (area / floors).max(25.0).sqrt() / 2.0;
    let (dx, dy) = (half / m_per_deg_lon(at[1]), half / M_PER_DEG_LAT);
    let corner = |x: f64, y: f64| [at[0] + x * dx, at[1] + y * dy];
    let ring = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0), (-1.0, -1.0)];
    let height = building.height_m.filter(|h| *h > 0.0).unwrap_or(floors * STOREY_M);
    Shape {
        id: format!("box-{}", building.id),
        parts: vec![Part {
            polygon: vec![ring.into_iter().map(|(x, y)| corner(x, y)).collect()],
            height,
        }],
        centre: at,
    }
}

/// Gives every building with a saved point its shape. A point saved by placing the building on
/// the map is a shape's centre; a typed-in one lies inside the building or just beside it. One
/// that matches nothing gets a box. No two buildings share a shape.
pub fn place(buildings: &[Building], shapes: &[Arc<Shape>]) -> Vec<Placed> {
    let mut taken: HashSet<&str> = HashSet::new();
    let mut out = Vec::new();
    for building in buildings {
        let Some(at) = point(building.latitude, building.longitude) else { continue };
        let free = || shapes.iter().filter(|s| !taken.contains(s.id.as_str()));
        let nearest =
            free().map(|s| (metres_between(s.centre, at), s)).min_by(|a, b| a.0.total_cmp(&b.0));
        let within = |m: f64| nearest.filter(|(gap, _)| *gap < m).map(|(_, s)| s);
        let found = within(1.0)
            .or_else(|| free().find(|s| s.parts.iter().any(|p| inside(at, &p.polygon[0]))))
            .or_else(|| within(SNAP_M));
        let shape = match found {
            Some(s) => {
                taken.insert(&s.id);
                Arc::clone(s)
            }
            None => Arc::new(box_of(building, at)),
        };
        out.push(Placed { building: building.id, shape });
    }
    out
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    const AT: LonLat = [5.49, 51.448];

    fn house(id: i64, at: Option<LonLat>) -> Building {
        serde_json::from_value(json!({
            "id": id, "name": format!("House {id}"), "building_type": "RESIDENTIAL",
            "connected_to_network": true, "floor_area_m2": 800.0, "num_floors": 2, "height_m": null,
            "latitude": at.map(|p| p[1]), "longitude": at.map(|p| p[0]) }))
        .unwrap()
    }

    /// A square of `half` metres either side of a point `east` metres from `AT`.
    fn square(id: &str, east: f64, half: f64) -> Arc<Shape> {
        let c = [AT[0] + east / m_per_deg_lon(AT[1]), AT[1]];
        let (dx, dy) = (half / m_per_deg_lon(c[1]), half / M_PER_DEG_LAT);
        let polygon = vec![vec![
            [c[0] - dx, c[1] - dy],
            [c[0] + dx, c[1] - dy],
            [c[0] + dx, c[1] + dy],
            [c[0] - dx, c[1] + dy],
        ]];
        Arc::new(Shape { id: id.into(), parts: vec![Part { polygon, height: 9.0 }], centre: c })
    }

    #[test]
    fn a_building_is_the_one_its_point_lies_in_though_another_is_nearer() {
        // The point is 18 m from the middle of the wide one, inside it, and 15 m from the small.
        let shapes = [square("wide", -18.0, 20.0), square("small", 15.0, 2.0)];
        assert_eq!(place(&[house(1, Some(AT))], &shapes)[0].shape.id, "wide");
    }

    #[test]
    fn two_buildings_never_share_a_shape_and_the_second_gets_a_box() {
        let placed = place(
            &[house(1, Some(AT)), house(2, Some(AT)), house(3, None)],
            &[square("a", 0.0, 8.0)],
        );
        let ids: Vec<&str> = placed.iter().map(|p| p.shape.id.as_str()).collect();
        assert_eq!(ids, ["a", "box-2"]);
        // 800 m² on two floors: 20 m a side, and 6 m high.
        let ring = &placed[1].shape.parts[0].polygon[0];
        assert!((metres_between(ring[0], ring[1]) - 20.0).abs() < 0.01);
        assert_eq!(placed[1].shape.height(), 6.0);
    }

    #[test]
    fn an_answer_joins_the_parts_of_a_building_and_leaves_out_what_is_no_outline() {
        let ring = json!([[0, 0], [2, 0], [2, 2], [0, 0]]);
        let of = |id: &str, roof: Value, ground: Value, rings: Value| {
            json!({ "geometry": { "type": "Polygon", "coordinates": rings },
                "properties": { "identificatie": id, "b3_z_dak_70p": roof, "b3_z_maaiveld": ground } })
        };
        let shapes = shapes_from(&json!({ "features": [
            of("a", json!(12.5), json!(2.5), json!([ring])),
            of("b", json!(3.0), json!(2.0), json!([ring])),
            of("a", json!(null), json!(2.5), json!([ring])),
            of("", json!(9), json!(0), json!([ring])),
            of("c", json!(9), json!(0), json!([])),
            of("d", json!(9), json!(0), json!([[[0, 0], [1, "x"], [2, 2], [0, 0]]])),
            { "geometry": null },
        ] }));
        let told: Vec<(&str, Vec<f64>)> = shapes
            .iter()
            .map(|s| (s.id.as_str(), s.parts.iter().map(|p| p.height).collect()))
            .collect();
        assert_eq!(told, [("a", vec![10.0, 6.0]), ("b", vec![3.0])]);
        assert!(shapes_from(&json!("busy")).is_empty());
    }

    #[test]
    fn a_courtyard_is_not_in_the_building_round_it() {
        let mut yard = Shape::clone(&square("a", 0.0, 10.0));
        yard.parts[0].polygon.push(square("hole", 0.0, 4.0).parts[0].polygon[0].clone());
        let east = |m: f64| [AT[0] + m / m_per_deg_lon(AT[1]), AT[1]];
        assert!(contains(&yard, east(7.0)));
        assert!(!contains(&yard, AT) && !contains(&yard, east(11.0)));
    }

    #[test]
    fn of_buildings_that_are_one_shape_the_one_that_is_seen_is_picked() {
        let outline = |east: f64| {
            json!(
                square("", east, 5.0).parts[0]
                    .polygon
                    .iter()
                    .map(|r| {
                        let mut r = r.clone();
                        r.push(r[0]);
                        r
                    })
                    .collect::<Vec<_>>()
            )
        };
        let both = json!({ "type": "MultiPolygon", "coordinates": [outline(0.0), outline(30.0)] });
        let shape = osm_shape(&both, 9.0, Some("7".into())).unwrap();
        let east = |m: f64| [AT[0] + m / m_per_deg_lon(AT[1]), AT[1]];
        // The camera is in the east. The line ends on the ground behind the eastern one.
        let of = |ground, roof| pick_part(shape.clone(), east(ground), east(roof)).id;
        assert_eq!(of(24.0, 28.0), "osm-7:1", "its roof");
        assert_eq!(of(2.0, 10.0), "osm-7:0", "a wall, as the line passes over no roof");
        assert_eq!(of(2.0, 31.0), "osm-7:1", "the one in front hides the other");
        assert_eq!(osm_shape(&json!({ "type": "Point", "coordinates": [1, 2] }), 1.0, None), None);
        let one = osm_shape(&json!({ "type": "Polygon", "coordinates": outline(0.0) }), 9.0, None);
        assert_eq!(pick_part(one.clone().unwrap(), AT, AT), one.unwrap());
    }

    #[test]
    fn a_swollen_building_is_as_much_larger_on_every_side() {
        let closed = |id: &str, half: f64| {
            let mut ring = square(id, 0.0, half).parts[0].polygon[0].clone();
            ring.push(ring[0]);
            ring
        };
        let mut hole = closed("hole", 4.0);
        hole.reverse(); // whichever way round it is written
        let polygon = vec![closed("a", 10.0), hole];
        let of = Shape { id: "a".into(), parts: vec![Part { polygon, height: 9.0 }], centre: AT };
        let grown = swell(&of, 0.5);
        assert_eq!(grown.height(), 9.5);
        for (ring, half) in grown.parts[0].polygon.iter().zip([10.5, 3.5]) {
            assert_eq!(ring.first(), ring.last());
            for p in ring {
                let away = metres_between([p[0], AT[1]], AT);
                assert!((away - half).abs() < 0.01, "{away} m, not {half}");
            }
        }
    }

    #[test]
    fn a_shape_that_is_seen_again_is_kept_and_the_oldest_is_dropped() {
        let known = vec![square("a", 0.0, 8.0), square("b", 50.0, 8.0), square("c", 90.0, 8.0)];
        let first = Arc::clone(&known[0]);
        let again = Shape::clone(&square("a", 1.0, 8.0));
        let all = merge(known, vec![again, Shape::clone(&square("d", 9.0, 8.0))], 3);
        let ids: Vec<&str> = all.iter().map(|s| s.id.as_str()).collect();
        assert_eq!(ids, ["c", "a", "d"]);
        assert!(Arc::ptr_eq(&all[1], &first));
    }

    #[test]
    fn a_wide_view_is_cut_to_the_radius_and_a_small_one_is_not() {
        let cut = clamp_area([5.0, 51.0, 6.0, 52.0], AT, 600.0);
        assert!((metres_between([cut[0], AT[1]], [cut[2], AT[1]]) - 1200.0).abs() < 0.1);
        let small = [AT[0] - 0.001, AT[1] - 0.001, AT[0] + 0.001, AT[1] + 0.001];
        assert_eq!(clamp_area(small, AT, 600.0), small);
        assert!(covers(cut, small) && !covers(small, cut));
        assert!(overlaps_netherlands(small) && !overlaps_netherlands([18.0, 59.3, 18.1, 59.4]));
    }
}
