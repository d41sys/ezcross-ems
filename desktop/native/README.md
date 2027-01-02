# ezcross-native

A trial of the desktop app in Rust, on the [weft](https://github.com/d41sys/weft) UI engine. The
Electron app in `../electron` stays the one people use
([ADR 0012](../../docs/adr/0012-desktop-window-electron.md)); this one shows how far the same screens get without a browser.

It looks like the web app: the same colours, sizes, pictures and places of things.

It signs in or makes an account, lists the environments, and makes, copies, renames, publishes and
deletes them. It opens, edits and saves the network diagram of one. It shows the same site on a map
with its buildings raised, where buildings are found, placed, moved and added. A panel over both
says what a building is and which energy assets it has, changes them, and deletes the building. It
gives the building a year of hourly demand or PV from a CSV file or a dataset. The panel also makes,
changes and deletes energy communities. Its activity log says what changed, by day. It lists the
datasets, uploads and downloads them, shows the first rows of one, and deletes one that nothing
uses. It lists the schedules with their latest runs, runs one at once, and pauses, resumes and
deletes them. It runs the rule-based simulation of a building or of a community, shows what came of
it, puts up to three of them side by side, saves their hours or totals as a CSV file, runs one again
and deletes them. The rest (forecasts as profiles, making schedules, a community's own parameters,
the editor's own runs, archive, agent) is in the web app only.

It runs on macOS only: the map is drawn with Metal.

```bash
cd desktop/native && cargo run --release     # a backend has to be running
EZC_API=http://127.0.0.1:8000 cargo run      # another backend than the desktop app's, on port 8010
cargo test                                   # no backend needed
```

- `src/ui.rs` has the looks that all screens share. Its colours and sizes are those of
  `frontend/app/globals.css` and `DESIGN.md`: change both together. A screen takes its cards, buttons
  and fields from there, not from weft.
- `src/icons.rs` has the pictures of the web app, [Solar Icons](https://solar-icons.dev), in place of
  weft's own.
- `src/shell.rs` is what stays round the screens: the top bar and the rail. `src/editor_screen.rs` says
  what floats on the diagram and the map, and which part of them nothing covers.
- `src/diagram.rs` reads and writes `metadata.grid_canvas_state`. Its layout is a port of
  `frontend/components/energy-system/flow-builders.ts`: change both together.
- What the app does not know in that object, and the rest of the metadata, it writes back as it
  was. It writes nothing when the diagram was changed elsewhere since it was opened, and asks.
- `src/details.rs` keeps what is changed in the panel: at once on the screen, then one request at a
  time in the order it was made. What the backend refuses is taken back, with what came after it.
  The sizes an asset starts with are those of `building-detail-dialog.tsx`: change both together.
- `src/manage.rs` asks before it makes, copies, renames or deletes something, and says how
  many experiments go with what is deleted. A new community is made first and then given its
  buildings one by one; when one is refused, the dialog goes on with the community that is there.
  A building can only be deleted once the diagram is saved: the diagram is
  read anew without it, and what it kept of the building is written out of it.
- `src/experiments.rs` runs an experiment and asks about it every two seconds until it is done,
  while it is looked at. That needs the backend's worker, not only its API. The simulation begins
  on 1 January, a Monday, of no year in particular. A community is simulated as one connection: its
  buildings share their solar power and batteries, and the grid limit is at most its transformer's.
  The community optimiser of the web app is another calculation.
- `src/activity.rs` reads the activity log, 25 changes at a time. Its days are those of the computer's
  clock. Only what has a screen here can be opened from it: an environment, or an experiment in one.
- `src/profiles.rs` gives a building its hourly profiles. Only the web app's runs use them so far: the
  simulation that experiments here run estimates demand and solar.
- `src/compare.rs` puts experiments side by side. It calls none the best when they are of other
  buildings or periods, or when a grid limit held energy back or may have: the backend's shares are
  too high then (#570).
- The session is kept in the system's credential store.
- `src/map.rs` is the map: [MapLibre in Rust](https://crates.io/crates/mln-rs), without a browser.
  weft shows it as a video whose frames the map draws. The video ends when nothing moves and
  nothing is waited for, so a map that stands still costs nothing; whatever changes the map has to
  start it again (`App::on_map`).
- `src/shapes.rs` finds the building on the map that is one of the site's. It is a port of
  `frontend/lib/building-shapes.ts`: change both together.
- `src/places.rs` finds places and addresses with OpenStreetMap's Nominatim. It is a port of
  `frontend/lib/api/site-map.ts`: change both together. Nominatim's rules are that it is asked
  once a second at most, by an app that says its name, and never while the person types.
- `src/frames.rs` hands the map's Metal textures to weft without a copy. It is the only file with
  `unsafe` in it.
- The map needs the internet: streets from OpenFreeMap, and the shapes and heights of Dutch
  buildings from 3DBAG. Elsewhere the buildings are OpenStreetMap's.

On the map: drag to move, drag with Option or Shift held to turn and tilt, scroll or pinch to
zoom. With the keyboard: arrows, Shift and arrows, `+`, `-`, `0` to see the whole site, Escape to
stop placing a building or to choose nothing. Click a building that is not the site's to add it.
