# ezcross-native

A trial of the desktop app in Rust, on the [weft](https://github.com/d41sys/weft) UI engine. The
Electron app in `../electron` stays the one people use
([ADR 0012](../../docs/adr/0012-desktop-window-electron.md)); this one shows how far the same screens get without a browser.

It signs in, lists the environments, and opens, edits and saves the network diagram of one. The
rest (map, simulation, archive, agent) is in the web app only.

```bash
cd desktop/native && cargo run --release     # a backend has to be running
EZC_API=http://127.0.0.1:8000 cargo run      # another backend than the desktop app's, on port 8010
cargo test                                   # no backend needed
```

- `src/diagram.rs` reads and writes `metadata.grid_canvas_state`. Its layout is a port of
  `frontend/components/energy-system/flow-builders.ts`: change both together.
- What the app does not know in that object, and the rest of the metadata, it writes back as it
  was. It writes nothing when the diagram was changed elsewhere since it was opened, and asks.
- The session is kept in the system's credential store.
