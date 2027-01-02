//! An open environment: its diagram, its map or its experiments, over the whole of the window,
//! with the tools floating on it.

use weft::prelude::*;
use weft::{Cross, Side, Size};
use weft_kit::{Banner, Board, BoardModel, BoardTool, Button, Dropdown, MenuOption, Tone};

use crate::app::{App, Editor, Save, Tab};
use crate::experiments_screen;
use crate::export;
use crate::icons::art;
use crate::manage::Target;
use crate::map::SiteMap;
use crate::map_screen;
use crate::panel;
use crate::profiles::Filling;
use crate::screens::state_badge;
use crate::shell::{self, RAIL};
use crate::symbols::symbol;
use crate::ui::{self, CONTROL, GAP, Mark, Tint};

/// Where what floats begins: past the rail.
const LEFT: f32 = GAP + RAIL + GAP;
/// A [`ui::strip`], across.
const STRIP: f32 = CONTROL + 4.0;
/// Under the first line of what floats.
pub const SECOND: f32 = GAP + CONTROL + GAP;
/// Between the things of the diagram and what floats round them.
const AIR: f32 = 24.0;
/// A small diagram is not drawn larger than this.
const LARGEST: f32 = 1.4;
const ZOOM: f32 = 1.4;

/// The part of a canvas of this size that nothing floats on.
pub fn free(e: &Editor, canvas: Size) -> Rect {
    let left = LEFT + if e.tab == Tab::Diagram { STRIP + GAP } else { 0.0 };
    let beside = if panel::shown(e) { panel::width(canvas) + GAP } else { 0.0 };
    let right = canvas.w - GAP - beside - STRIP - GAP;
    Rect::new(left, SECOND, (right - left).max(80.0), canvas.h - 2.0 * SECOND)
}

/// Brings all of the diagram into `room`, a part of a canvas of this size.
pub fn frame_in(board: &mut BoardModel, canvas: Size, room: Rect) {
    let Some(all) = weft_kit::bounds_of(board.items.iter().map(|i| i.frame)) else { return };
    // One that is on its way goes on from where it was going.
    while board.moving() {
        board.step(f32::MAX);
    }
    let zoom = ((room.w - 2.0 * AIR) / all.w.max(1.0))
        .min((room.h - 2.0 * AIR) / all.h.max(1.0))
        .clamp(board.view.min_zoom, board.view.max_zoom.min(LARGEST));
    let now = board.view.zoom;
    // Where the corner of the world is, and where it goes.
    let from = board.to_screen(Point::new(0.0, 0.0), canvas);
    let to = Point::new(
        room.x + room.w / 2.0 - zoom * (all.x + all.w / 2.0),
        room.y + room.h / 2.0 - zoom * (all.y + all.h / 2.0),
    );
    if (zoom / now - 1.0).abs() < 0.01 {
        board.view.pan_x += to.x - from.x;
        board.view.pan_y += to.y - from.y;
        return;
    }
    // The one point that stays where it is while the board zooms from there to here.
    let still = |from: f32, to: f32| from + now * (from - to) / (zoom - now);
    board.glide_zoom(zoom / now, Point::new(still(from.x, to.x), still(from.y, to.y)), canvas);
}

pub fn editor(e: &Editor, filling: Filling, cx: &Cx) -> El<App> {
    let canvas = shell::room(cx);
    let stage = match e.tab {
        Tab::Diagram => diagram(e, canvas, cx),
        Tab::Map => map_screen::map(e, canvas, free(e, canvas), cx),
        Tab::Experiments => experiments_screen::page(e, canvas, LEFT - GAP, cx),
    };
    let stage = el().size(canvas.w, canvas.h).shrink(0.0).child(stage);
    let stage =
        if e.tab == Tab::Experiments { stage } else { floats(e, filling, canvas, stage, cx) };
    stage
        .child(shell::rail(e, canvas.h, cx))
        .children(trouble(e, canvas, cx))
        .children(experiments_screen::dialog(e, cx).into_iter().flatten())
        .children(export::dialog(e, cx).into_iter().flatten())
}

/// What floats on the diagram and on the map alike.
fn floats(e: &Editor, filling: Filling, canvas: Size, stage: El<App>, cx: &Cx) -> El<App> {
    let beside = panel::shown(e);
    let right = GAP + if beside { panel::width(canvas) + GAP } else { 0.0 };
    let listed = e.panel.listed && e.chosen_building().is_none();
    let buildings = Button::new("buildings", "Buildings")
        .icon(Builtin::List)
        .expanded(listed)
        .on_press(move |s: &mut App, _| {
            s.choose(None);
            s.edit(|e| e.panel.listed = !listed);
        });
    let run = Button::new("new-experiment", "New experiment")
        .icon(Builtin::FlaskConical)
        .on_press(|s: &mut App, _| s.new_experiment());
    let does = row()
        .absolute()
        .right(GAP)
        .top(GAP)
        .gap(8.0)
        .child(ui::second_button(run, cx))
        .child(ui::second_button(buildings, cx))
        .child(more(e, cx));
    let way = ui::switch(
        "view",
        "View",
        &[("Diagram", "diagram"), ("Map", "map")],
        usize::from(e.tab == Tab::Map),
        false,
        cx,
        |s, a, i| if i == 1 { s.show_map(a) } else { s.show_diagram() },
    );
    stage
        .child(
            row()
                .absolute()
                .left(LEFT)
                .top(GAP)
                .gap(6.0)
                .child(row().h(CONTROL).align(Align::Center).child(state_badge(&e.status, cx)))
                .child(save_status(e, cx)),
        )
        .child(does)
        .child(way.absolute().left(LEFT).bottom(GAP))
        .child(zoom(e, canvas, cx).absolute().right(right).bottom(GAP))
        .children(beside.then(|| panel::panel(e, filling, canvas, cx)))
}

/// What is done with the environment itself.
fn more(e: &Editor, cx: &Cx) -> El<App> {
    let publish = if e.published() { "Move to draft" } else { "Publish" };
    let items = vec![
        MenuOption::new("Rename")
            .icon(art("pencil"))
            .on_press(|s: &mut App, _| s.rename_environment()),
        MenuOption::new("Make a copy").icon(art("copy")).on_press(|s: &mut App, _| {
            if let Some((id, name)) = s.editor.as_ref().map(|e| (e.id, e.name.clone())) {
                s.copy_environment(id, &name);
            }
        }),
        MenuOption::new(publish)
            .icon(art("send"))
            .disabled(e.writing)
            .on_press(|s: &mut App, _| s.publish()),
        MenuOption::separator(),
        MenuOption::new("Delete")
            .icon(art("trash"))
            .danger(true)
            .on_press(|s: &mut App, _| s.ask_to_delete(Target::Environment)),
    ];
    Dropdown::custom("more", "More", ui::second_picture("dots", cx))
        .placement(Side::Bottom, Cross::End)
        .items(items)
        .open(e.more)
        .on_open(|s: &mut App, open| s.edit(|e| e.more = open))
        .build(cx)
}

fn save_status(e: &Editor, cx: &Cx) -> El<App> {
    let (tint, words) = match e.save {
        Save::Failed(_) | Save::Changed => (Tint::Danger, "Not saved"),
        Save::Saved if !e.busy() => (Tint::Success, "Saved"),
        _ => (Tint::Plain, "Saving…"),
    };
    row()
        .key("save-status")
        .role(Role::Status)
        .label(words)
        .h(CONTROL)
        .align(Align::Center)
        .child(ui::badge(words, tint, Mark::Dot, cx))
}

fn zoom(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let on_map = e.tab == Tab::Map;
    let room = free(e, canvas);
    let by = |key: &str, does: &str, glyph, factor: f32| {
        ui::tool(key, does, glyph, cx, |b| {
            b.on_press(move |s: &mut App, a| match &mut s.editor {
                Some(e) if !on_map => {
                    let middle = Point::new(room.x + room.w / 2.0, room.y + room.h / 2.0);
                    e.diagram.board.glide_zoom(factor, middle, canvas);
                }
                _ => s.on_map(a, |m| m.zoom(f64::from(factor), None, true)),
            })
        })
    };
    let fit = ui::tool("fit", "Show all", Builtin::Expand, cx, |b| {
        b.on_press(move |s: &mut App, a| match &mut s.editor {
            Some(e) if !on_map => frame_in(&mut e.diagram.board, canvas, room),
            _ => s.on_map(a, |m: &mut SiteMap| m.fit(true)),
        })
    });
    let buttons = [
        by("zoom-in", "Zoom in", Builtin::Plus, ZOOM),
        by("zoom-out", "Zoom out", Builtin::Minus, 1.0 / ZOOM),
        fit,
    ];
    ui::strip(true, buttons, cx).key("zoom").role(Role::Group).label("Zoom")
}

fn trouble(e: &Editor, canvas: Size, cx: &Cx) -> Option<El<App>> {
    let banner = match &e.save {
        Save::Failed(why) => Banner::new("save-failed", Tone::Danger, why)
            .title("Your changes aren't saved")
            .action("Try again", |s: &mut App, _| s.save(false))
            .secondary_action("Discard changes", App::discard),
        Save::Changed => Banner::new(
            "save-changed",
            Tone::Warning,
            "Someone changed this diagram after you opened it. Load theirs, or replace it with yours.",
        )
        .title("Your changes aren't saved")
        .action("Load theirs", |s: &mut App, _| s.reopen())
        .secondary_action("Replace with mine", |s: &mut App, _| s.save(true)),
        _ => return None,
    };
    // At the foot: what the person works with is at the top of all three.
    let beside = free(e, canvas);
    let bottom = match e.tab {
        Tab::Diagram => SECOND,
        Tab::Map => map_screen::foot(beside) + GAP,
        Tab::Experiments => GAP,
    };
    // Over the panel where its words and two buttons have no room beside it.
    let room = if e.tab == Tab::Experiments || beside.w < 440.0 {
        Rect::new(LEFT, 0.0, canvas.w - LEFT - GAP, canvas.h)
    } else {
        beside
    };
    let width = room.w.min(560.0);
    Some(
        el().absolute()
            .bottom(bottom)
            .left(room.x + (room.w - width) * 0.5)
            .w(width)
            .radius(cx.theme().radii.medium)
            .fill(cx.theme().colors.raised)
            .child(banner.build(cx)),
    )
}

fn diagram(e: &Editor, canvas: Size, cx: &Cx) -> El<App> {
    let board = &e.diagram.board;
    let mut menu = Vec::new();
    if e.diagram.chose_drawn() {
        let bent =
            board.wires.iter().any(|w| Some(&w.id) == board.wire.as_ref() && !w.bends.is_empty());
        menu.push(MenuOption::new("Straighten").disabled(!bent).on_press(|s: &mut App, a| {
            if let Some(e) = &mut s.editor {
                e.diagram.board.straighten();
            }
            s.touched(a);
        }));
    }
    let building = e.chosen_building();
    let can = building.is_some() || e.diagram.can_delete();
    menu.push(MenuOption::new("Delete").danger(true).disabled(!can).on_press(
        move |s: &mut App, a| {
            if let Some(id) = building {
                return s.ask_to_delete(Target::Building(id));
            }
            if let Some(e) = &mut s.editor {
                e.diagram.board.delete_selection();
            }
            s.touched(a);
        },
    ));
    let stage = ui::on_canvas(cx, |on| {
        Board::new("diagram", "Network diagram", board, editor_board)
            .size(canvas.w, canvas.h)
            .outlines(false)
            .context_menu(&e.menu, editor_menu, menu)
            .item_view(move |it, chosen| match e.diagram.parts.get(&it.id) {
                Some(part) => symbol(part, chosen, cx),
                None => el(),
            })
            .on_change(App::touched)
            .build(on)
    });
    let tools = ui::switch(
        "tools",
        "Tool",
        &[("Select", "cursor"), ("Pan", "hand")],
        usize::from(board.tool == BoardTool::Hand),
        true,
        cx,
        |s, _, i| editor_board(s).tool = [BoardTool::Select, BoardTool::Hand][i],
    );
    let steps = [
        ui::tool("undo", "Undo", Builtin::Undo, cx, |b| b.on_press(App::undo)),
        ui::tool("redo", "Redo", Builtin::Redo, cx, |b| b.on_press(App::redo)),
    ];
    let room = free(e, canvas);
    let fit = e.fit.then(|| {
        el().absolute().size(0.0, 0.0).on_interval(0.001, move |s: &mut App| {
            if let Some(e) = &mut s.editor {
                e.fit = false;
                let board = &mut e.diagram.board;
                frame_in(board, canvas, room);
                while board.moving() {
                    board.step(f32::MAX);
                }
            }
        })
    });
    el().size(canvas.w, canvas.h)
        .child(stage)
        .child(tools.absolute().left(LEFT).top(SECOND))
        // Beside the buttons that zoom, which are where the free part ends.
        .child(ui::strip(false, steps, cx).absolute().left(room.right() - 2.0 * STRIP).bottom(GAP))
        .children(fit)
}

fn editor_board(s: &mut App) -> &mut BoardModel {
    &mut s.editor.as_mut().expect("the board is of an editor").diagram.board
}

fn editor_menu(s: &mut App) -> &mut weft_kit::ContextMenuModel {
    &mut s.editor.as_mut().expect("the menu is of an editor").menu
}

#[cfg(test)]
mod tests {
    use super::*;
    use weft_kit::{BoardItem, CanvasBox};

    #[test]
    fn the_diagram_comes_to_the_middle_of_the_room_it_has() {
        let canvas = Size::new(1000.0, 700.0);
        let frame = CanvasBox { x: 200.0, y: -50.0, w: 900.0, h: 300.0, rotation_deg: 0.0 };
        for room in [Rect::new(100.0, 50.0, 800.0, 600.0), Rect::new(100.0, 50.0, 400.0, 600.0)] {
            let mut board = BoardModel::new(vec![BoardItem::new("a", "A", frame)]);
            // The second time it is there already.
            for _ in 0..2 {
                frame_in(&mut board, canvas, room);
                while board.moving() {
                    board.step(f32::MAX);
                }
                let at = |x, y| board.to_screen(Point::new(x, y), canvas);
                let (a, b) = (at(200.0, -50.0), at(1100.0, 250.0));
                let near = |a: f32, b: f32| (a - b).abs() < 0.5;
                assert!(near(a.x - room.x, AIR) && near(room.right() - b.x, AIR), "{a:?} {b:?}");
                assert!(near(a.y - room.y, room.bottom() - b.y), "{a:?} {b:?}");
            }
        }
    }
}
