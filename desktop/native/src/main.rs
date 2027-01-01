//! The ezcross-ems desktop app in Rust: sign in, the environments, and the network diagram, the
//! map and the experiments of one.
//! It talks to the backend over HTTP and keeps nothing of its own but the session, in the
//! system's credential store.

mod api;
mod app;
mod details;
mod diagram;
mod experiments;
mod experiments_screen;
mod frames;
mod map;
mod map_screen;
mod panel;
mod places;
mod screens;
mod shapes;
mod symbols;
#[cfg(test)]
mod tests;

use weft::prelude::*;

use app::App;

/// The backend the desktop app runs. `EZC_API` names another.
const BACKEND: &str = "http://127.0.0.1:8010";
const APP_ID: &str = "eu.ezcross.ems.native";

const FONTS: [&[u8]; 4] = [
    include_bytes!("../../../frontend/public/fonts/BeVietnamPro-Regular.ttf"),
    include_bytes!("../../../frontend/public/fonts/BeVietnamPro-Medium.ttf"),
    include_bytes!("../../../frontend/public/fonts/BeVietnamPro-SemiBold.ttf"),
    include_bytes!("../../../frontend/public/fonts/BeVietnamPro-Bold.ttf"),
];

/// The colours, corners and font of `frontend/app/globals.css`.
fn theme(scheme: Scheme) -> Theme {
    let dark = scheme.is_dark();
    let pick = |light, night| Color::hex(if dark { night } else { light });
    let mut t = if dark { Theme::dark() } else { Theme::light() };
    // One name: weft does not split a list. What the font lacks the system's font draws.
    t.text.family_text = "Be Vietnam Pro";
    t.radii.small = 6.0;
    t.colors.page = pick(0xffffff, 0x171717);
    t.colors.raised = pick(0xffffff, 0x1c1c1c);
    t.colors.sunken = pick(0xf7f7f8, 0x111111);
    t.colors.text_strong = pick(0x141416, 0xfafafa);
    t.with_accent(pick(0x0d7a42, 0x118348))
}

/// What the runtime of the app needs before its first frame.
fn setup(rt: &mut Runtime<App>) {
    for font in FONTS {
        rt.register_font(font.to_vec()).expect("the fonts of this repo are fonts");
    }
    rt.set_app_id(APP_ID);
    rt.set_themes(theme(Scheme::Light), theme(Scheme::Dark));
    rt.on_credential(App::credential);
    rt.on_close_request(|s, a| s.may_leave(a, app::Leave::Close));
    rt.on_quit(|s, a, why| why != weft::QuitReason::User || s.may_leave(a, app::Leave::Quit));
    let stage = rt.state().stage.clone();
    rt.use_media_backend(Box::new(stage));
    let link = rt.proxy();
    rt.update(|s, a| s.start(a, link));
}

fn main() -> Result<(), String> {
    let backend = std::env::var("EZC_API").unwrap_or_else(|_| BACKEND.into());
    Args::from_env()?.launch_with(
        "ezcross",
        (1180.0, 780.0),
        App::new(&backend),
        screens::view,
        setup,
    )
}
