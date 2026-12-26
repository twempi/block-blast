//! Block Blast helper window. blockblast.py does the screen reading and solving and streams the state
//! here as JSON lines on stdin; this window writes the user's choices back as JSON lines on stdout.
use eframe::egui::{self, Align2, Color32, FontId, Key, Pos2, Rect, Sense, Stroke, StrokeKind, Vec2};
use serde::Deserialize;
use serde_json::json;
use std::io::{BufRead, Write};
use std::sync::{Arc, Mutex};

const CELL: f32 = 30.0;
const GAP: f32 = 28.0;
const TOP: f32 = 78.0;
const BG: Color32 = Color32::from_rgb(0x14, 0x1a, 0x33);
const EMPTY: Color32 = Color32::from_rgb(0x26, 0x2e, 0x52);
const FILLED: Color32 = Color32::from_rgb(0x4f, 0x57, 0x79);
const FG: Color32 = Color32::from_rgb(0xee, 0xf0, 0xfa);
const MUTED: Color32 = Color32::from_rgb(0x9a, 0xa1, 0xc4);
const CLEAR: Color32 = Color32::from_rgb(0xff, 0xd5, 0x4a);
const PLAY: Color32 = Color32::from_rgb(0x3d, 0xdc, 0x84);
const PAUSE: Color32 = Color32::from_rgb(0xff, 0x9f, 0x43);

#[derive(Deserialize, Clone)]
struct Step {
    colour: String,
    cells: Vec<(u8, u8)>,
    mask: u64,
    before: u64,
    lines: u32,
    clears: Vec<u8>, // 0-7 rows, 8-15 columns
}

#[derive(Deserialize, Default)]
struct Msg {
    mode: Option<String>,
    plan: Option<Vec<Step>>,
    k: Option<usize>,
    board: Option<u64>,
    status: Option<(String, String)>,
    paused: Option<bool>,
    mirror: Option<(bool, String)>,
}

#[derive(Default)]
struct State {
    mode: Option<String>,
    plan: Vec<Step>,
    k: usize,
    board: u64,
    status: (String, String),
    paused: Option<bool>, // None: manual mode, no autoplay bar
    mirror: (bool, String), // starting, message
    closed: bool,
}

fn hex(s: &str) -> Color32 {
    let v = u32::from_str_radix(s.trim_start_matches('#'), 16).unwrap_or(0x4f5779);
    Color32::from_rgb((v >> 16) as u8, (v >> 8) as u8, v as u8)
}

fn send(v: serde_json::Value) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{v}").and_then(|_| out.flush());
}

struct App {
    state: Arc<Mutex<State>>,
    continuous: bool,
}

impl App {
    fn menu(&mut self, ui: &mut egui::Ui, st: &mut State) {
        let pick = |st: &mut State, mode: &str| {
            st.mode = Some(mode.into());
            send(json!({ "mode": mode }));
        };
        ui.vertical_centered(|ui| {
            ui.add_space(ui.available_height() / 2.0 - 175.0);
            ui.label(egui::RichText::new("Block Blast helper").size(30.0).strong().color(FG));
            ui.add_space(6.0);
            ui.label(egui::RichText::new("How do you want to play?").size(15.0).color(MUTED));
            ui.add_space(24.0);
            let big = |ui: &mut egui::Ui, title: &str, sub: &str, key: &str| {
                let text = egui::RichText::new(format!("{title}\n{sub}")).size(16.0).color(FG);
                ui.add_sized([340.0, 64.0], egui::Button::new(text).fill(EMPTY).corner_radius(12.0))
                    .on_hover_text(format!("Shortcut: {key}"))
                    .clicked()
            };
            if big(ui, "Manual  (M)", "Show the plan, you place the pieces", "M") {
                pick(st, "manual");
            }
            ui.add_space(10.0);
            if big(ui, "Autoplay  (A)", "Play the plan on the iPad over USB", "A") {
                pick(st, "auto");
            }
            ui.add_space(10.0);
            if big(ui, "Open iPad mirror  (I)", "Show the iPad's screen over USB first", "I") {
                send(json!({ "mirror": true }));
            }
            ui.add_space(12.0);
            ui.label(egui::RichText::new(&st.status.0).size(14.0).color(hex(&st.status.1)));
        });
        if ui.input(|i| i.key_pressed(Key::M)) {
            pick(st, "manual");
        } else if ui.input(|i| i.key_pressed(Key::A)) {
            pick(st, "auto");
        } else if ui.input(|i| i.key_pressed(Key::I)) {
            send(json!({ "mirror": true }));
        }
    }

    fn bar(&mut self, ui: &mut egui::Ui, paused: bool) {
        ui.horizontal(|ui| {
            let (colour, text) = if paused { (PAUSE, "PAUSED") } else { (PLAY, "PLAYING") };
            let label = egui::RichText::new(format!("     {text}   (Space)")).size(15.0).strong().color(BG);
            let button = ui.add(egui::Button::new(label).fill(colour).corner_radius(16.0).min_size(Vec2::new(190.0, 32.0)))
                .on_hover_text("Pause or resume autoplay");
            // painted icon: the default fonts have no play/pause glyphs
            let (c, p) = (button.rect.left_center() + Vec2::new(22.0, 0.0), ui.painter());
            if paused {
                for dx in [-3.5, 3.5] {
                    p.rect_filled(Rect::from_center_size(c + Vec2::new(dx, 0.0), Vec2::new(4.0, 14.0)), 1.0, BG);
                }
            } else {
                let pts = [Vec2::new(-5.0, -7.0), Vec2::new(-5.0, 7.0), Vec2::new(7.0, 0.0)].map(|v| c + v);
                p.add(egui::Shape::convex_polygon(pts.to_vec(), BG, Stroke::NONE));
            }
            if button.clicked() {
                send(json!({ "pause": true }));
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let label = format!("Continuous play: {}", if self.continuous { "On" } else { "Off" });
                let fill = if self.continuous { Color32::from_rgb(0x2e, 0x7d, 0x5b) } else { EMPTY };
                let text = egui::RichText::new(label).size(14.0).color(FG);
                if ui.add(egui::Button::new(text).fill(fill).corner_radius(16.0).min_size(Vec2::new(170.0, 32.0)))
                    .clicked()
                {
                    self.continuous = !self.continuous;
                    send(json!({ "continuous": self.continuous }));
                }
            });
        });
    }

    fn plan(&self, ui: &mut egui::Ui, st: &State) {
        let (resp, p) = ui.allocate_painter(Vec2::new(3.0 * 8.0 * CELL + 2.0 * GAP + 16.0, TOP + 8.0 * CELL + 8.0), Sense::hover());
        let o = resp.rect.min.to_vec2() + Vec2::new(8.0, 0.0); // room for the "Place now" outline
        let at = |x: f32, y: f32| Pos2::new(x, y) + o;
        let rect = |x0: f32, y0: f32, x1: f32, y1: f32| Rect::from_min_max(at(x0, y0), at(x1, y1));
        let empty = [Step { colour: "#4f5779".into(), cells: vec![], mask: 0, before: st.board, lines: 0, clears: vec![] }];
        let steps: &[Step] = if st.plan.is_empty() { &empty } else { &st.plan };
        for (i, s) in steps.iter().enumerate() {
            let ox = i as f32 * (8.0 * CELL + GAP);
            let (done, now, colour) = (i < st.k, i == st.k, hex(&s.colour));
            if !st.plan.is_empty() {
                p.circle_filled(at(ox + 20.0, 30.0), 20.0, if done { MUTED } else { colour });
                p.text(at(ox + 20.0, 30.0), Align2::CENTER_CENTER, (i + 1).to_string(), FontId::proportional(20.0), Color32::WHITE);
                let (word, c) = if done { ("Done", MUTED) } else if now { ("Place now", CLEAR) } else { ("Then", FG) };
                let r = p.text(at(ox + 52.0, 20.0), Align2::LEFT_CENTER, word, FontId::proportional(16.0), c);
                if done { // painted tick: the default fonts have no check-mark glyph
                    let t = r.right_center() + Vec2::new(8.0, 0.0);
                    p.line(vec![t + Vec2::new(0.0, 0.0), t + Vec2::new(4.0, 4.0), t + Vec2::new(11.0, -5.0)], Stroke::new(2.0, MUTED));
                }
                let clears = match s.lines { 0 => "no clear".into(), 1 => "clears 1 line".into(), n => format!("clears {n} lines") };
                p.text(at(ox + 52.0, 42.0), Align2::LEFT_CENTER, clears, FontId::proportional(12.0),
                       if s.lines > 0 && !done { CLEAR } else { MUTED });
                let mini = 12.0; // the piece itself, in its colour, right-aligned in the header
                let w = (s.cells.iter().map(|c| c.1).max().unwrap_or(0) + 1) as f32 * mini;
                for &(r, c) in &s.cells {
                    let (x, y) = (ox + 8.0 * CELL - w + c as f32 * mini, 6.0 + r as f32 * mini);
                    p.rect_filled(rect(x, y, x + mini - 2.0, y + mini - 2.0), 2.0, if done { FILLED } else { colour });
                }
            }
            if now && !st.plan.is_empty() {
                p.rect_stroke(rect(ox - 7.0, TOP - 7.0, ox + 8.0 * CELL + 6.0, TOP + 8.0 * CELL + 6.0), 6.0,
                              Stroke::new(3.0, CLEAR), StrokeKind::Middle);
            }
            for j in 0..64 {
                let (x, y) = (ox + (j % 8) as f32 * CELL, TOP + (j / 8) as f32 * CELL);
                let cell = rect(x + 1.0, y + 1.0, x + CELL - 1.0, y + CELL - 1.0);
                if s.mask >> j & 1 == 1 {
                    p.rect_filled(cell, 4.0, if done { FILLED } else { colour });
                    p.rect_stroke(cell, 4.0, Stroke::new(2.0, if done { MUTED } else { Color32::WHITE }), StrokeKind::Inside);
                } else {
                    p.rect_filled(cell, 4.0, if s.before >> j & 1 == 1 { FILLED } else { EMPTY });
                }
            }
            if !done {
                for &j in &s.clears {
                    let (j, side) = (j as f32, 8.0 * CELL);
                    let r = if j < 8.0 { rect(ox, TOP + j * CELL, ox + side, TOP + (j + 1.0) * CELL) }
                            else { rect(ox + (j - 8.0) * CELL, TOP, ox + (j - 7.0) * CELL, TOP + side) };
                    p.rect_stroke(r, 0.0, Stroke::new(3.0, CLEAR), StrokeKind::Middle);
                }
            }
        }
    }
}

impl eframe::App for App {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let ctx = ui.ctx().clone();
        let state = self.state.clone();
        let mut st = state.lock().unwrap();
        if st.closed {
            return ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        }
        let frame = egui::Frame::new().fill(BG).inner_margin(egui::Margin::symmetric(GAP as i8, 12));
        if st.mode.is_none() {
            egui::CentralPanel::default().frame(frame).show(ui, |ui| self.menu(ui, &mut st));
            return;
        }
        if let Some(paused) = st.paused {
            if ctx.input(|i| i.key_pressed(Key::Space)) {
                send(json!({ "pause": true }));
            }
            egui::Panel::top("bar").frame(frame).show_separator_line(false).show(ui, |ui| self.bar(ui, paused));
        }
        egui::Panel::bottom("status").frame(frame).show_separator_line(false).show(ui, |ui| {
            let status = |ui: &mut egui::Ui| ui.label(egui::RichText::new(&st.status.0).size(14.0).color(hex(&st.status.1)));
            if st.paused.is_none() {
                status(ui);
                return;
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let (starting, note) = &st.mirror;
                let text = egui::RichText::new("Launch mirror-ipad").size(14.0).color(FG);
                let button = egui::Button::new(text).fill(EMPTY).corner_radius(16.0).min_size(Vec2::new(170.0, 32.0));
                if ui.add_enabled(!starting, button).on_hover_text("Pauses autoplay while the mirror starts").clicked() {
                    send(json!({ "mirror": true }));
                }
                ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                    status(ui);
                    if !note.is_empty() {
                        ui.label(egui::RichText::new(note).size(14.0).color(PAUSE));
                    }
                });
            });
        });
        let frame = frame.inner_margin(egui::Margin::symmetric(GAP as i8 - 8, 12));
        egui::CentralPanel::default().frame(frame).show(ui, |ui| self.plan(ui, &st));
    }
}

fn main() -> eframe::Result {
    let state = Arc::new(Mutex::new(State { status: (String::new(), "#9aa1c4".into()), ..Default::default() }));
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title("Block Blast helper") // blockblast.py skips this exact title when it looks for the game
            .with_app_id("blockblast-helper")
            .with_inner_size([3.0 * 8.0 * CELL + 4.0 * GAP, 480.0])
            .with_min_inner_size([600.0, 360.0]),
        ..Default::default()
    };
    eframe::run_native("blockblast-helper", options, Box::new(move |cc| {
        cc.egui_ctx.set_visuals(egui::Visuals { panel_fill: BG, ..egui::Visuals::dark() });
        let (ctx, shared) = (cc.egui_ctx.clone(), state.clone());
        std::thread::spawn(move || {
            for line in std::io::stdin().lock().lines() {
                let Ok(line) = line else { break };
                let Ok(m) = serde_json::from_str::<Msg>(&line) else { continue };
                let mut st = shared.lock().unwrap();
                if m.mode.is_some() { st.mode = m.mode; }
                if let Some(v) = m.plan { st.plan = v; }
                if let Some(v) = m.k { st.k = v; }
                if let Some(v) = m.board { st.board = v; }
                if let Some(v) = m.status { st.status = v; }
                if m.paused.is_some() { st.paused = m.paused; }
                if let Some(v) = m.mirror { st.mirror = v; }
                drop(st);
                ctx.request_repaint();
            }
            shared.lock().unwrap().closed = true; // blockblast.py exited
            ctx.request_repaint();
        });
        Ok(Box::new(App { state, continuous: false }))
    }))
}
