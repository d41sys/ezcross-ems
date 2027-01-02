//! The ezcross-ems desktop app in Rust: sign in, the environments, and the network diagram, the
//! map and the experiments of one.
//! It talks to the backend over HTTP and keeps nothing of its own but the session, in the
//! system's credential store.

mod activity;
mod activity_screen;
mod api;
mod app;
mod compare;
mod datasets;
mod datasets_screen;
mod details;
mod diagram;
mod editor_screen;
mod experiments;
mod experiments_screen;
mod export;
mod frames;
mod icons;
mod manage;
mod manage_screen;
mod map;
mod map_screen;
mod panel;
mod places;
mod profiles;
mod schedules;
mod schedules_screen;
mod screens;
mod shapes;
mod shell;
mod symbols;
#[cfg(test)]
mod tests;
mod ui;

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

/// What the runtime of the app needs before its first frame.
fn setup(rt: &mut Runtime<App>) {
    for font in FONTS {
        rt.register_font(font.to_vec()).expect("the fonts of this repo are fonts");
    }
    rt.set_app_id(APP_ID);
    icons::provide();
    rt.set_themes(ui::theme(Scheme::Light), ui::theme(Scheme::Dark));
    // The bar of the app is that of the window, as in the Electron app.
    let window = rt.window_options().clone().full_size_content();
    // weft counts the second from where macOS puts the buttons: this is 13 px from the top, the
    // middle of the bar.
    rt.set_window_options(window.traffic_lights(14.0, 22.0).min_size(760.0, 520.0));
    rt.on_credential(App::credential);
    rt.on_file_choice(App::file_chosen);
    rt.on_close_request(|s, a| s.may_leave(a, app::Leave::Close) && s.end());
    rt.on_quit(|s, a, why| {
        (why != weft::QuitReason::User || s.may_leave(a, app::Leave::Quit)) && s.end()
    });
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
