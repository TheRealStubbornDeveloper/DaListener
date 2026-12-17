#![windows_subsystem = "windows"]
mod windows;
mod worker;

use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use serde_json::{json, Value};
use slint::{ComponentHandle, Model, ModelRc, SharedString, VecModel};
use std::{
    cell::RefCell, collections::VecDeque, path::PathBuf, rc::Rc, sync::mpsc::Sender,
    time::Duration,
};

slint::slint! { #[edition = "1.19"] export {Desk} from "src/desk.slint"; }

thread_local! {static APP:RefCell<Option<App>> = const {RefCell::new(None)};}
fn update(f: impl FnOnce(&mut App)) {
    APP.with(|state| {
        if let Some(app) = state.borrow_mut().as_mut() {
            f(app);
        }
    });
}
fn dispatch(action: &str) {
    update(|app| app.action(action));
}
fn prefs() -> PathBuf {
    std::env::var_os("DALISTENER_DATA_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap()).join("DaListener/DaListener")
        })
        .join("native.json")
}
fn text(v: &Value) -> SharedString {
    v.as_str().unwrap_or_default().into()
}
fn preferred_source(saved: &Value) -> Value {
    let source = &saved["source"];
    if source.is_object() {
        source.clone()
    } else {
        json!({"kind": "auto"})
    }
}
fn same_source(a: &Value, b: &Value) -> bool {
    a["kind"] == b["kind"] && a["id"] == b["id"]
}
fn source_index(sources: &[Value], wanted: &Value) -> i32 {
    sources
        .iter()
        .position(|item| same_source(item, wanted))
        .unwrap_or(0) as i32
}
fn clock(ms: u64) -> String {
    let s = ms / 1000;
    if s >= 3600 {
        format!("{}:{:02}:{:02}", s / 3600, (s % 3600) / 60, s % 60)
    } else {
        format!("{:02}:{:02}", s / 60, s % 60)
    }
}

fn elapsed(ms: u64) -> String {
    format!("{:02}:{:02}", ms / 60000, ms / 1000 % 60)
}
fn timestamped(v: &Value) -> String {
    format!("{}  {}", elapsed(v["start_ms"].as_u64().unwrap_or_default()), text(&v["text"]))
}

fn manual_question(typed: &str) -> Result<String, &'static str> {
    if typed.chars().count() > 1200 {
        return Err("Question exceeds 1200 characters.");
    }
    Ok(typed.trim().to_string())
}
fn threshold_index(value: &Value) -> i32 {
    value.as_f64().map(|n| n * 20.)
        .filter(|n| (0.0..=20.0).contains(n) && n.fract() == 0.)
        .unwrap_or(12.) as i32
}
#[derive(Clone, Default)]
struct Card {
    generation: u64,
    start_ms: u64,
    question: SharedString,
    answer: SharedString,
    ask: SharedString,
    follow_up: SharedString,
    basis: SharedString,
    source: SharedString,
    gap: SharedString,
    confidence: Option<f64>,
    abstain: bool,
}
impl Card {
    fn tentative(&self, threshold: f64) -> bool {
        self.confidence.is_some_and(|score| (score * 100.).round() < (threshold * 100.).round())
    }
    fn warning(&self, threshold: f64) -> &str {
        if self.tentative(threshold) { self.gap.as_str() } else { "" }
    }
    fn rendered(&self) -> String {
        if self.follow_up.is_empty() {
            self.answer.to_string()
        } else {
            format!("{}\nAsk next: {}", self.answer, self.follow_up)
        }
    }
}
fn apply_capture_exclusion(p: &Desk) {
    if let Ok(handle) = p.window().window_handle().window_handle() {
        if let RawWindowHandle::Win32(w) = handle.as_raw() {
            windows::set_capture_excluded(w.hwnd.get() as *mut core::ffi::c_void, p.get_capture_excluded());
        }
    }
}

fn answer_byline(card: &Card, threshold: f64) -> String {
    if card.question.is_empty() {
        return String::new();
    }
    let mut line = elapsed(card.start_ms);
    if let Some(score) = card.confidence {
        let flag = if card.tentative(threshold) { " · Tentative" } else { "" };
        line.push_str(&format!(" · Support {score:.2}{flag} · {}", card.basis));
        if !card.source.is_empty() {
            line.push_str(" · ");
            line.push_str(card.source.as_str());
        }
    } else if !card.answer.is_empty() {
        line.push_str(" · Checking evidence");
    }
    line
}
fn display_items(items: &[Value], wanted: &Value) -> Vec<Value> {
    if items.iter().any(|item| same_source(item, wanted)) {
        return items.to_vec();
    }
    if wanted["kind"] == "app" || wanted["kind"] == "system" {
        let mut shown = items.to_vec();
        shown.push(wanted.clone());
        return shown;
    }
    items.to_vec()
}
// Auxiliary history workers emit terminal `done` like every worker; only these
// kinds on the current revision and page may reach the foreground state machine.
#[derive(Debug, PartialEq)]
enum Aux {
    Apply,
    Fail,
}
fn aux_route(revision: u64, current: u64, page_matches: bool, kind: &str) -> Option<Aux> {
    if revision != current {
        return None;
    }
    match kind {
        // A keep acknowledgement is processed even after navigation; the
        // handler itself decides between reload and count-only refresh.
        "kept" => Some(Aux::Apply),
        "list" | "detail" if page_matches => Some(Aux::Apply),
        "error" => Some(Aux::Fail),
        _ => None,
    }
}
fn count_update(revision: u64, current: u64, event: &Value) -> Option<i64> {
    if revision != current {
        return None;
    }
    match event["kind"].as_str() {
        Some("inbox_count") | Some("list") => event["count"].as_i64().filter(|n| *n >= 0),
        _ => None,
    }
}
fn page_backtrack(page: &str, offset: i32, items: usize) -> bool {
    page == "Inbox" && offset > 0 && items == 0
}

#[derive(Default)]
struct Cards {
    replies: VecDeque<Card>,
    index: usize,
}
impl Cards {
    fn push(&mut self, card: Card) {
        let follow = self.index + 1 >= self.replies.len();
        self.replies.push_back(card);
        if self.replies.len() > 80 {
            self.replies.pop_front();
            self.index = self.index.saturating_sub(1);
        }
        if follow {
            self.index = self.replies.len() - 1;
        }
    }
    fn answer(&mut self, v: &Value) {
        if let Some(card) = self.replies.back_mut().filter(|c| Some(c.generation) == v["generation"].as_u64()) {
            card.answer = text(&v["text"]);
            card.ask = text(&v["ask"]);
            card.follow_up = text(&v["follow_up"]);
            card.confidence = v["confidence"].as_f64();
            card.source = text(&v["source"]);
            card.basis = text(&v["basis"]);
            card.gap = text(&v["gap"]);
            card.abstain = v["abstain"] == true;
        }
    }
    fn current(&self) -> Card {
        self.replies.get(self.index).cloned().unwrap_or_default()
    }
}

struct App {
    main: Desk,
    pop: Desk,
    control: Option<Sender<Value>>,
    records: Vec<String>,
    sources: Vec<Value>,
    source: Value,
    revision: u64,
    count_revision: u64,
    write_pending: bool,
    cards: Cards,
    lines: Rc<VecModel<SharedString>>,
    has_draft: bool,
    live_start: Option<std::time::Instant>,
    tray: bool,
    quitting: bool,
}

impl App {
    fn options(&self) -> Value {
        let w = &self.main;
        json!({"mode":w.get_mode().as_str(),"model":w.get_model().as_str(),"base":w.get_base().as_str(),
          "style":w.get_style().as_str(),"strict":w.get_strict(),"names":w.get_names().as_str(),
          "theme":w.get_theme().as_str(),"large":w.get_large(),"pinned":self.pop.get_pinned(),"shortcuts":w.get_shortcuts(),
          "confidence_threshold":w.get_threshold_index() as f64 / 20.,
          "capture_excluded":self.pop.get_capture_excluded(),
          "overlay_opacity":w.get_overlay_opacity(),
          "source":self.source.clone()})
    }
    fn remember_overlay(&self) {
        let p = &self.pop;
        if !p.window().is_visible() {
            return;
        }
        let point = p.window().position();
        let size = p.window().size();
        let path = prefs().with_file_name("overlay.json");
        if std::fs::create_dir_all(path.parent().unwrap()).is_ok() {
            let _ = std::fs::write(
                path,
                json!([
                    point.x,
                    point.y,
                    size.width,
                    size.height,
                    p.get_compact() as i32,
                    p.get_pinned() as i32
                ])
                .to_string(),
            );
        }
    }
    fn persist(&self) -> bool {
        let path = prefs();
        std::fs::create_dir_all(path.parent().unwrap())
            .and_then(|_| std::fs::write(path, self.options().to_string()))
            .is_ok()
    }
    fn save(&self) {
        if self.main.get_base().contains(['@', '?', '#']) {
            self.main.set_warning(
                "Use the API key field for credentials. Remove URL parameters.".into(),
            );
            return;
        }
        if self.persist() {
            self.main.set_message("Preferences saved.".into());
        } else {
            self.main.set_message("Could not save preferences.".into());
        }
    }
    fn load(&mut self) {
        let mut saved_source = json!({"kind": "auto"});
        if let Ok(v) = serde_json::from_slice::<Value>(&std::fs::read(prefs()).unwrap_or_default())
        {
            let w = &self.main;
            w.set_shortcuts(v["shortcuts"] != false);
            match v["mode"].as_str() {
                Some("Server" | "Hybrid") => {
                    let base = if v["base"] == "http://llm.lan:8080/v1" {
                        "http://127.0.0.1:8083/v1"
                    } else {
                        v["base"].as_str().unwrap_or_default()
                    };
                    w.set_base(base.into());
                    w.set_model(text(&v["model"]));
                }
                Some("Local" | "Transcript only") => w.set_mode("Transcript only".into()),
                _ => {} // Old Automatic and Cloud settings use the new LAN defaults.
            }
            w.set_style(text(&v["style"]));
            w.set_threshold_index(threshold_index(&v["confidence_threshold"]));
            w.set_theme(text(&v["theme"]));
            w.set_large(v["large"] == true);
            w.set_strict(v["strict"] == true);
            saved_source = preferred_source(&v);
            if let Some(names) = v["names"]
                .as_str()
                .map(str::trim)
                .filter(|names| !names.is_empty())
            {
                w.set_names(names.into());
            }
            self.pop.set_pinned(v["pinned"] != false);
            self.pop.set_capture_excluded(v["capture_excluded"] == true);
            w.set_overlay_opacity(v["overlay_opacity"].as_f64().unwrap_or(1.0).clamp(0.85, 1.0) as f32);
            self.pop
                .set_overlay_opacity(v["overlay_opacity"].as_f64().unwrap_or(1.0).clamp(0.85, 1.0) as f32);
        }
        self.source = saved_source;
        if let Ok([x, y, width, height, compact, pin]) = serde_json::from_slice::<[i32; 6]>(
            &std::fs::read(prefs().with_file_name("overlay.json")).unwrap_or_default(),
        ) {
            if windows::on_screen(x, y) {
                self.pop.set_pinned(pin != 0);
                self.pop.set_compact(compact != 0);
                self.pop
                    .window()
                    .set_position(slint::PhysicalPosition::new(x, y));
                self.pop.window().set_size(slint::PhysicalSize::new(
                    width.clamp(360, 3000) as u32,
                    height.clamp(if compact != 0 { 220 } else { 320 }, 2500) as u32,
                ));
            }
        }
        apply_capture_exclusion(&self.pop);
    }
    fn sync(&self) {
        let (w, p) = (&self.main, &self.pop);
        w.set_zoom_source(self.source_is_zoom());
        p.set_theme(w.get_theme());
        p.set_large(w.get_large());
        p.set_busy(w.get_busy());
        p.set_live(w.get_live());
        p.set_paused(w.get_paused());
        p.set_message(if w.get_live() {
            w.get_provider()
        } else {
            w.get_message()
        });
        p.set_warning(w.get_warning());
        p.set_topic(w.get_topic());
        let card = self.cards.current();
        let threshold = w.get_threshold_index() as f64 / 20.;
        let byline = SharedString::from(answer_byline(&card, threshold).as_str());
        p.set_new_answers(self.cards.replies.len().saturating_sub(self.cards.index + 1) as i32);
        p.set_overlay_opacity(w.get_overlay_opacity());
        w.set_capture_excluded(p.get_capture_excluded());
        for win in [w, p] {
            win.set_insufficient(card.abstain);
            win.set_question(card.question.clone());
            win.set_answer(card.rendered().into());
            win.set_understanding(card.ask.clone());
            win.set_byline(byline.clone());
            win.set_gap(card.warning(threshold).into());
            win.set_counter(if self.cards.replies.is_empty() {
                SharedString::default()
            } else {
                format!("{} / {}", self.cards.index + 1, self.cards.replies.len()).into()
            });
        }
    }
    fn send(&self, v: Value) {
        if let Some(tx) = &self.control {
            let _ = tx.send(v);
        }
    }
    fn action(&mut self, action: &str) {
        let w = &self.main;
        match action {
            "Home" | "Settings" | "Live" => {
                w.set_page(action.into());
            }
            "Meetings" | "Library" | "Inbox" | "search" | "forward" | "back" | "detail"
            | "keep" | "note" => {
                if matches!(action, "keep" | "note") && self.write_pending {
                    return;
                }
                if matches!(action, "Meetings" | "Inbox" | "Library") {
                    w.set_page(action.into());
                    w.set_search("".into());
                }
                let mut req = json!({"cmd":"history","page":w.get_page().as_str(),"query":w.get_search().as_str()});
                if matches!(action, "detail" | "keep" | "note") {
                    let Some(id) = self.records.get(w.get_selected() as usize) else {
                        return;
                    };
                    req["id"] = json!(id);
                    req["keep"] = json!(action == "keep");
                    if action == "detail" {
                        w.set_detail_project("".into());
                        w.set_detail_ready(false);
                    }
                    if matches!(action, "keep" | "note") {
                        req["note"] = json!(w.get_note().as_str());
                        self.write_pending = true;
                        w.set_history_writing(true);
                    }
                    if action == "note" {
                        req["project"] = json!(w.get_detail_project().as_str());
                    }
                } else {
                    let offset = match action {
                        "forward" => w.get_offset() + 60,
                        "back" => (w.get_offset() - 60).max(0),
                        _ => 0,
                    };
                    w.set_offset(offset);
                    req["offset"] = json!(offset);
                    w.set_selected(-1);
                    w.set_detail("".into());
                    w.set_note("".into());
                    w.set_detail_project("".into());
                    w.set_detail_ready(false);
                    self.records.clear();
                    w.set_records(ModelRc::default());
                }
                w.set_history_error("".into());
                let count_revision = if req["page"] == "Inbox" && req.get("id").is_none() {
                    self.count_revision += 1;
                    self.count_revision
                } else {
                    self.count_revision
                };
                self.revision += 1;
                let revision = self.revision;
                let save = matches!(action, "keep" | "note");
                worker::start(req, move |event| {
                    let _ = slint::invoke_from_event_loop(move || {
                        update(|app| app.aux_event(revision, count_revision, save, event))
                    });
                });
            }
            "save" => {
                w.set_warning("".into());
                self.save();
                w.set_page("Home".into());
            }
            "scan" if self.control.is_some() => self.send(json!({"cmd":"sources"})),
            "source" => {
                let picked = w.get_source_picked().to_string();
                let i = self
                    .sources
                    .iter()
                    .position(|item| item["name"].as_str() == Some(picked.as_str()))
                    .unwrap_or(0);
                if let Some(chosen) = self.sources.get(i).cloned() {
                    self.source = chosen;
                    self.persist();
                    if self.control.is_some() {
                        self.send(json!({"cmd":"source","source":self.source.clone()}));
                    }
                }
            }
            "start" | "benchmark" | "validate" | "scan" if self.control.is_none() => {
                let mut opts = self.options();
                opts["cmd"] = json!(action);
                if matches!(action, "validate" | "start" | "benchmark") && opts["mode"] == "Server"
                {
                    opts["key"] = json!(w.get_secret().as_str());
                    w.set_secret("".into());
                }
                if action == "start" {
                    opts["project"] = json!(w.get_project().as_str());
                    self.cards = Cards::default();
                    self.lines.clear();
                    self.has_draft = false;
                    w.set_follow_speech(true);
                    self.pop.set_follow_speech(true);
                    w.set_context("".into());
                    w.set_summary("".into());
                    w.set_through("".into());
                    w.set_topics("".into());
                    w.set_topic("".into());
                    w.set_provider("".into());
                }

                w.set_busy(true);
                w.set_warning("".into());
                w.set_message("Preparing…".into());
                self.control = Some(worker::start(opts, |event| {
                    let _ = slint::invoke_from_event_loop(move || update(|app| app.event(event)));
                }));
            }
            "show" => {
                let _ = w.show();
            }
            "tray" if self.tray => {
                let _ = w.hide();
            }
            "tray" | "no-tray" => {
                self.tray = false;
                let _ = w.show();
                w.set_message("The Windows tray is unavailable.".into());
            }
            "conflict" => w.set_message("A global shortcut is already in use.".into()),
            "quit" => {
                self.remember_overlay();
                if self.control.is_some() {
                    self.quitting = true;
                    self.send(json!({"cmd":"stop"}));
                    slint::Timer::single_shot(Duration::from_secs(6), || {
                        let _ = slint::quit_event_loop();
                    });
                } else {
                    let _ = slint::quit_event_loop();
                }
            }
            "toggle" if self.pop.window().is_visible() => {
                let _ = self.pop.hide();
            }
            "toggle" | "pop" => {
                let _ = self.pop.show();
                apply_capture_exclusion(&self.pop);
            }
            "latest" => {
                self.cards.index = self.cards.replies.len().saturating_sub(1);
            }
            "clarify" => {
                w.set_page("Live".into());
                let _ = w.show();
            }
            "pin" => {
                self.pop.set_pinned(!self.pop.get_pinned());
                self.persist();
            }
            "capture-exclude" => {
                self.pop.set_capture_excluded(!self.pop.get_capture_excluded());
                self.persist();
                apply_capture_exclusion(&self.pop);
            }
            "collapse" => {
                self.pop.set_collapsed(!self.pop.get_collapsed());
                let h = if self.pop.get_collapsed() {
                    72.
                } else if self.pop.get_compact() {
                    240.
                } else {
                    340.
                };
                self.pop.window().set_size(slint::LogicalSize::new(420., h));
            }
            "compact" => {
                self.pop.set_compact(!self.pop.get_compact());
                self.pop.window().set_size(slint::LogicalSize::new(
                    420.,
                    if self.pop.get_compact() { 240. } else { 340. },
                ));
            }
            "stop" => {
                self.send(json!({"cmd":"stop"}));
                w.set_message("Stopping…".into());
            }
            "pause" if w.get_live() => {
                self.send(json!({"cmd":if w.get_paused(){"resume"}else{"pause"}}))
            }
            "next" => {
                self.cards.index =
                    (self.cards.index + 1).min(self.cards.replies.len().saturating_sub(1))
            }
            "prev" => self.cards.index = self.cards.index.saturating_sub(1),
            "Bookmark" if w.get_live() && !w.get_answer().is_empty() => self.send(
                json!({"cmd":"bookmark","text":format!("{}\n{}",w.get_question(),w.get_answer())}),
            ),
            "ask" | "infer" | "Shorter" | "retry" | "Technical" | "Explain" | "Example" | "Clarify"
                if w.get_live() && w.get_mode() != "Transcript only" =>
            {
                let mut oversized = false;
                let text = match action {
                    "ask" => match manual_question(w.get_question_input().as_str()) {
                        Ok(typed) => {
                            w.set_question_input("".into());
                            typed
                        }
                        Err(warning) => {
                            oversized = true;
                            w.set_warning(warning.into());
                            String::new()
                        }
                    },
                    "infer" => String::new(),
                    _ => w.get_question().to_string(),
                };
                if !oversized {
                    self.cards.index = self.cards.replies.len().saturating_sub(1);
                     self.send(json!({"cmd":"ask","style":if action=="retry"||action=="ask"{""}else{action},"text":text}));
                 }
             }
             _ => {}
         }
        self.sync();
    }

    fn refresh_inbox(&mut self) {
        self.count_revision += 1;
        let revision = self.count_revision;
        let req = json!({"cmd":"history","page":"Inbox","count_only":true});
        worker::start(req, move |event| {
            let _ = slint::invoke_from_event_loop(move || {
                update(|app| {
                    if let Some(count) = count_update(revision, app.count_revision, &event) {
                        app.main.set_inbox_count(count as i32);
                    }
                })
            });
        });
    }
    // Auxiliary history results: whitelist before the foreground state machine.
    // Terminal `done` and lifecycle events from these workers never route here.
    fn aux_event(&mut self, revision: u64, count_revision: u64, save: bool, event: Value) {
        if revision != self.revision {
            return;
        }
        let kind = event["kind"].as_str().unwrap_or("").to_string();
        let on_page = event["page"] == self.main.get_page().as_str();
        match aux_route(revision, self.revision, on_page, &kind) {
            Some(Aux::Apply) => {
                if let Some(count) = count_update(count_revision, self.count_revision, &event) {
                    self.main.set_inbox_count(count as i32);
                }
                if kind == "kept" {
                    self.write_pending = false;
                    self.main.set_history_writing(false);
                    self.count_revision += 1;
                    if self.main.get_page() == "Inbox" {
                        let w = &self.main;
                        w.set_selected(-1);
                        w.set_detail("".into());
                        w.set_note("".into());
                        w.set_detail_project("".into());
                        w.set_detail_ready(false);
                        self.records.clear();
                        w.set_records(ModelRc::default());
                        self.request_history_page();
                    } else {
                        self.refresh_inbox();
                    }
                    return;
                }
                self.write_pending = false;
                self.main.set_history_writing(false);
                let items = event["items"].as_array().map_or(0, Vec::len);
                self.event(event);
                if kind == "list" {
                    let offset = self.main.get_offset();
                    if page_backtrack(self.main.get_page().as_str(), offset, items) {
                        self.main.set_offset(offset.saturating_sub(60));
                        self.request_history_page();
                    }
                }
            }
            Some(Aux::Fail) => {
                self.write_pending = false;
                self.main.set_history_writing(false);
                self.main.set_history_error(
                    if save { "Could not save changes." } else { "Could not load history." }.into(),
                );
            }
            None => {}
        }
    }
    fn request_history_page(&mut self) {
        let req = json!({"cmd":"history","page":self.main.get_page().as_str(),
            "query":self.main.get_search().as_str(),"offset":self.main.get_offset()});
        let count_revision = if req["page"] == "Inbox" {
            self.count_revision += 1;
            self.count_revision
        } else {
            self.count_revision
        };
        self.revision += 1;
        let revision = self.revision;
        worker::start(req, move |event| {
            let _ = slint::invoke_from_event_loop(move || {
                update(|app| app.aux_event(revision, count_revision, false, event))
            });
        });
    }

    fn source_is_zoom(&self) -> bool {
        self.source["kind"].as_str() == Some("auto")
            || self.source["name"].as_str().unwrap_or("").contains("Zoom")
    }

    fn event(&mut self, v: Value) {
        let w = &self.main;
        let s = text(&v["text"]);
        match v["kind"].as_str().unwrap_or("") {
            "list" => {
                let mut labels = Vec::<SharedString>::new();
                for row in v["items"].as_array().unwrap() {
                    self.records.push(text(&row[0]).to_string());
                    labels.push(text(&row[1]));
                }
                w.set_records(ModelRc::from(labels.as_slice()));
                w.set_more(v["more"] == true);
            }
            "detail" => {
                w.set_detail(s);
                w.set_note(text(&v["note"]));
                w.set_detail_project(text(&v["project"]));
                w.set_detail_ready(true);
            }
            "context" => w.set_context(s),
            "overview" => {
                w.set_summary(s);
                w.set_through(elapsed(v["start_ms"].as_u64().unwrap_or_default()).into());
                let topics = v["topics"].as_array().map(Vec::as_slice).unwrap_or_default();
                w.set_topic(topics.last().map(|t| text(&t["text"])).unwrap_or_default());
                w.set_topics(topics.iter().map(timestamped).collect::<Vec<_>>().join("\n").into());
            }
            "sources" => {
                let items = display_items(
                    &v["items"].as_array().cloned().unwrap_or_default(),
                    &self.source,
                );
                let labels: Vec<SharedString> =
                    items.iter().map(|item| text(&item["name"])).collect();
                w.set_source_labels(ModelRc::from(labels.as_slice()));
                w.set_source_index(source_index(&items, &self.source));
                self.sources = items;
            }
            "status" => w.set_message(s),
            "metrics" => {
                w.set_metrics(s);
                w.set_message("Performance test complete".into());
            }
            "error" => {
                w.set_warning(s);
                w.set_message("Check Settings for options.".into());
            }
            "paused" => {
                w.set_paused(true);
                w.set_message(s);
            }
            "live" => {
                let first = !w.get_live();
                if first {
                    self.live_start = Some(std::time::Instant::now());
                }
                w.set_live(true);
                w.set_paused(false);
                w.set_provider(s.clone());
                w.set_message(s);
                if first {
                    w.set_page("Live".into());
                    self.sync();
                    let _ = self.pop.show();
                }
            }
            "line" => {
                let row = timestamped(&v);
                if v["final"] == true && self.has_draft {
                    let count = self.lines.row_count();
                    if count > 0 {
                        self.lines.set_row_data(count - 1, row.into());
                    }
                } else {
                    self.lines.push(row.into());
                }
                self.has_draft = v["final"] != true;
                for win in [&self.main, &self.pop] {
                    win.set_scroll_rev(win.get_scroll_rev() + 1);
                }
            }
            "question" => {
                let Some(generation) = v["generation"].as_u64() else { return };
                self.cards.push(Card {
                    generation,
                    start_ms: v["start_ms"].as_u64().unwrap_or_default(),
                    question: s,
                    ..Card::default()
                });
            }
            "answer" => self.cards.answer(&v),
            "done" => {
                self.control = None;
                w.set_busy(false);
                w.set_paused(false);
                if w.get_live()
                    && (w.get_message() == w.get_provider()
                        || w.get_message() == "Stopping…"
                        || w.get_message() == "Paused")
                {
                    w.set_message("Stopped. Saved speech is available in Meetings.".into());
                } else if w.get_message() == "Stopping…" {
                    w.set_message("Cancelled.".into());
                }
                w.set_live(false);
                self.live_start = None;
                w.set_elapsed_text("".into());
                if self.quitting {
                    let _ = slint::quit_event_loop();
                }
            }
            _ => {}
        }
        self.sync();
    }
}

fn write_snapshot(desk: &Desk, name: &str) {
    if let Ok(pixels) = desk.window().take_snapshot() {
        let path = prefs().with_file_name(format!("{name}.png"));
        if let Ok(file) = std::fs::File::create(path) {
            let mut enc = png::Encoder::new(file, pixels.width(), pixels.height());
            enc.set_color(png::ColorType::Rgba);
            enc.write_header()
                .unwrap()
                .write_image_data(pixels.as_bytes())
                .unwrap();
        }
    }
}

fn main() -> Result<(), slint::PlatformError> {
    let w = Desk::new()?;
    let pop = Desk::new()?;
    pop.set_overlay(true);
    let lines = Rc::new(VecModel::from(Vec::<SharedString>::new()));
    w.set_transcript(ModelRc::from(lines.clone()));
    pop.set_transcript(ModelRc::from(lines.clone()));
    w.set_hardware(windows::hardware().into());
    w.set_zoom(windows::zoom_open());
    for win in [&w, &pop] {
        win.on_action(|action| dispatch(&action));
    }
    w.window().on_close_requested(|| {
        dispatch("quit");
        slint::CloseRequestResponse::KeepWindowShown
    });
    let mut app = App {
        main: w.clone_strong(),
        pop,
        control: None,
        records: vec![],
        sources: vec![json!({"kind": "auto", "name": "Zoom (auto)"})],
        source: json!({"kind": "auto"}),
        revision: 0,
        count_revision: 0,
        write_pending: false,
        cards: Cards::default(),
        lines,
        has_draft: false,
        live_start: None,
        tray: true,
        quitting: false,
    };
    app.load();
    app.sync();
    APP.with(|cell| *cell.borrow_mut() = Some(app));
    APP.with(|cell| {
        if let Some(app) = cell.borrow_mut().as_mut() {
            app.refresh_inbox();
        }
    });
    dispatch("scan");
    let args = std::env::args().collect::<Vec<_>>();
    let has = |s: &str| args.iter().any(|arg| arg == s);
    if !has("--measure") || has("--tray-only") {
        windows::tray(!has("--measure") && w.get_shortcuts(), |action| {
            let _ = slint::invoke_from_event_loop(move || dispatch(action));
        });
    }
    let tick = slint::Timer::default();
    let weak = w.as_weak();
    tick.start(
        slint::TimerMode::Repeated,
        Duration::from_secs(1),
        move || {
            let live_start = APP.with(|cell| cell.borrow().as_ref().and_then(|a| a.live_start));
            if let Some(w) = weak.upgrade() {
                if let Some(t) = live_start {
                    w.set_elapsed_text(clock(t.elapsed().as_millis() as u64).into());
                } else if w.get_elapsed_text() != "" {
                    w.set_elapsed_text("".into());
                }
            }
        },
    );
    let timer = slint::Timer::default();
    let weak = w.as_weak();
    timer.start(
        slint::TimerMode::Repeated,
        Duration::from_secs(6),
        move || {
            if let Some(w) = weak.upgrade() {
                if w.window().is_visible() && w.get_page() == "Home" {
                    w.set_zoom(windows::zoom_open());
                    w.set_hardware(windows::hardware().into());
                }
            }
        },
    );
    if !has("--tray-only") {
        w.show()?;
    }
    if has("--measure") {
        if has("--overlay") {
            dispatch("pop");
        }
        if has("--settings") {
            dispatch("Settings");
        }
        if has("--check-models") && std::env::var_os("DALISTENER_DATA_DIR").is_some() {
            dispatch("benchmark");
            let check = slint::Timer::default();
            let weak = w.as_weak();
            check.start(slint::TimerMode::Repeated,Duration::from_millis(250),move||{
                if let Some(window)=weak.upgrade(){
                    if !window.get_busy(){
                        let result=json!({"metrics":window.get_metrics().as_str(),"message":window.get_message().as_str(),"warning":window.get_warning().as_str()});
                        let _=std::fs::write(prefs().with_file_name("desktop-benchmark.json"),result.to_string());
                        let _=slint::quit_event_loop();
                    }
                }
            });
            slint::Timer::single_shot(Duration::from_secs(120), || dispatch("quit"));
            return slint::run_event_loop_until_quit();
        }
        if has("--snapshots") && std::env::var_os("DALISTENER_DATA_DIR").is_some() {
            slint::Timer::single_shot(Duration::from_millis(1000), || update(|app| {
                app.event(json!({"kind":"live","text":"Zoom (auto)"}));
            }));
            slint::Timer::single_shot(Duration::from_millis(4500), || update(|app| {
                app.event(json!({"kind":"list","page":"Inbox","more":false,"items":[
                    ["1","Dec 18   09:12     Standup     discussed the release plan"],
                    ["2","Dec 17   16:40     Design review     spacing and density"],
                    ["3","Dec 16   11:05     1:1     career growth"]]}));
            }));
            for (n, page) in ["Home", "Settings", "Live", "Answers", "Inbox"]
                .into_iter()
                .enumerate()
            {
                slint::Timer::single_shot(Duration::from_millis(400 + 900 * n as u64), move || {
                    update(|app| {
                        if page == "Answers" {
                            app.action("pop");
                        } else {
                            app.main.set_page(page.into());
                        }
                        if page == "Settings" {
                            app.main.set_mode("Server".into());
                        }
                        if page == "Live" {
                            app.event(json!({"kind":"question","generation":1,"text":"How should we handle a traffic spike?"}));
                            app.event(json!({"kind":"answer","generation":1,"confidence":0.0,"basis":"General suggestion","text":"Start by measuring where requests slow down. Cache frequent reads and queue background work so users can still get a response."}));
                        }
                    })
                });
                slint::Timer::single_shot(Duration::from_millis(900 + 900 * n as u64), move || {
                    update(|app| {
                        let desk = if page == "Answers" {
                            &app.pop
                        } else {
                            &app.main
                        };
                        write_snapshot(desk, page);
                    })
                });
            }
            slint::Timer::single_shot(Duration::from_millis(4000), || update(|app| {
                app.event(json!({"kind":"question","generation":2,"text":"How should we scale this service?"}));
                app.event(json!({"kind":"answer","generation":2,"text":"Start by measuring where requests slow down.","abstain":true}));
            }));
            slint::Timer::single_shot(Duration::from_millis(4600), || {
                update(|app| write_snapshot(&app.pop, "AnswersInsufficient"));
            });
            slint::Timer::single_shot(Duration::from_millis(5200), || update(|app| {
                app.event(json!({"kind":"question","generation":3,"text":"And the cache?"}));
                app.event(json!({"kind":"answer","generation":3,"text":"Cache frequent reads and queue background work.","confidence":0.8,"basis":"This meeting"}));
                app.action("compact");
            }));
            slint::Timer::single_shot(Duration::from_millis(5900), || {
                update(|app| write_snapshot(&app.pop, "AnswersCompact"));
            });
        }
        slint::Timer::single_shot(Duration::from_millis(7000), || {
            let _ = slint::quit_event_loop();
        });
    }
    slint::run_event_loop_until_quit()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn auxiliary_routing_whitelists_results_and_local_errors() {
        // Only list/detail/kept on the current revision and page reach the
        // foreground state machine; local errors report pane failures.
        assert_eq!(aux_route(1, 1, true, "list"), Some(Aux::Apply));
        assert_eq!(aux_route(1, 1, true, "detail"), Some(Aux::Apply));
        assert_eq!(aux_route(1, 1, true, "kept"), Some(Aux::Apply));
        // A keep acknowledgement survives navigation; stale ones never apply.
        assert_eq!(aux_route(1, 1, false, "kept"), Some(Aux::Apply));
        assert_eq!(aux_route(1, 2, false, "kept"), None);
        assert_eq!(aux_route(1, 1, false, "error"), Some(Aux::Fail));
        assert_eq!(aux_route(1, 1, true, "error"), Some(Aux::Fail));
        assert_eq!(aux_route(1, 2, true, "list"), None);
        assert_eq!(aux_route(1, 1, false, "list"), None);
        // Terminal done and lifecycle events from auxiliary workers never route.
        assert_eq!(aux_route(1, 1, true, "done"), None);
        assert_eq!(aux_route(1, 1, true, "line"), None);
        assert_eq!(aux_route(1, 1, true, "live"), None);
    }
    #[test]
    fn count_acceptance_requires_newest_valid_count() {
        assert_eq!(count_update(3, 3, &json!({"kind": "inbox_count", "count": 61})), Some(61));
        assert_eq!(count_update(3, 3, &json!({"kind": "list", "count": 60})), Some(60));
        assert_eq!(count_update(3, 3, &json!({"kind": "inbox_count", "count": -1})), None);
        assert_eq!(count_update(3, 3, &json!({"kind": "list"})), None);
        assert_eq!(count_update(2, 3, &json!({"kind": "inbox_count", "count": 9})), None);
        assert_eq!(count_update(3, 3, &json!({"kind": "error", "text": "x"})), None);
    }
    #[test]
    fn empty_inbox_page_steps_back_one_page() {
        assert!(page_backtrack("Inbox", 60, 0));
        assert!(!page_backtrack("Inbox", 0, 0));
        assert!(!page_backtrack("Inbox", 60, 3));
        assert!(!page_backtrack("Meetings", 60, 0));
    }
    #[test]
    fn source_preference_round_trips() {
        assert_eq!(preferred_source(&json!({})), json!({"kind": "auto"}));
        let app = json!({"kind": "app", "id": "b2", "pid": 11, "name": "Chrome"});
        assert_eq!(preferred_source(&json!({"source": app.clone()})), app);
        let items = vec![json!({"kind": "auto"}), app.clone()];
        assert_eq!(source_index(&items, &app), 1);
        assert_eq!(
            source_index(&items, &json!({"kind": "app", "id": "gone"})),
            0
        );
    }
    #[test]
    fn byline_formats_confidence() {
        let mut card = Card {
            start_ms: 65000,
            question: "When?".into(),
            answer: "Friday.".into(),
            basis: "Library".into(),
            source: "Q3 planning".into(),
            gap: "Confirm date.".into(),
            ..Card::default()
        };
        assert_eq!(answer_byline(&card, 0.6), "01:05 · Checking evidence");
        card.confidence = Some(0.59);
        assert_eq!(answer_byline(&card, 0.6),
            "01:05 · Support 0.59 · Tentative · Library · Q3 planning");
        assert_eq!(card.warning(0.6), "Confirm date.");
        assert_eq!(card.warning(0.55), "");
        for score in [0.60, 1.00] {
            card.confidence = Some(score);
            assert_eq!(answer_byline(&card, 0.6),
                format!("01:05 · Support {score:.2} · Library · Q3 planning"));
        }
        assert_eq!(elapsed(3601000), "60:01");
    }
    #[test]
    fn threshold_preferences() {
        for bad in [json!(null), json!("0.8"), json!(0.63), json!(-1), json!(1.05)] {
            assert_eq!(threshold_index(&bad), 12);
        }
        for i in 0..=20 {
            assert_eq!(threshold_index(&json!(i as f64 / 20.)), i);
        }
    }
    #[test]
    fn missing_source_stays_in_the_picker() {
        let items = vec![json!({"kind": "auto"}), json!({"kind": "app", "id": "c1"})];
        let wanted = json!({"kind": "app", "id": "gone", "name": "Slack"});
        let shown = display_items(&items, &wanted);
        assert_eq!(shown.len(), 3);
        assert_eq!(shown[2], wanted);
        assert_eq!(source_index(&shown, &wanted), 2);
        assert_eq!(display_items(&items, &items[0]).len(), 2);
    }
    #[test]
    fn bounded_navigation() {
        let mut cards = Cards::default();
        for n in 0..90 {
            cards.push(Card { generation: n, ..Card::default() });
        }
        assert_eq!(cards.replies.len(), 80);
        assert_eq!(cards.current().generation, 89);
        cards.answer(&json!({"generation":89,"text":"Original"}));
        cards.index = 5;
        cards.push(Card { generation: 90, ..Card::default() });
        cards.answer(&json!({"generation":90,"text":"Current"}));
        cards.answer(&json!({"generation":89,"text":"Stale","confidence":1.0}));
        assert_eq!(cards.current().generation, 15);
        cards.index = 78;
        assert_eq!(cards.current().answer, "Original");
        cards.index = 79;
        assert_eq!(cards.current().answer, "Current");
        assert_eq!(cards.current().confidence, None);
    }
    #[test]
    fn follow_up_survives_checked_answer() {
        let mut cards = Cards::default();
        cards.push(Card { generation: 1, ..Card::default() });
        cards.answer(&json!({"generation":1,"text":"Friday.","follow_up":"Which tests?"}));
        cards.answer(&json!({"generation":1,"text":"Friday.","follow_up":"Which tests?","confidence":1.0}));
        let card = cards.current();
        assert_eq!(card.answer.as_str(), "Friday.");
        assert_eq!(card.follow_up.as_str(), "Which tests?");
        assert_eq!(card.rendered(), "Friday.\nAsk next: Which tests?");
        cards.index = 0;
        assert_eq!(cards.current().rendered(), "Friday.\nAsk next: Which tests?");
    }
    #[test]
    fn scroll_model_keeps_history_and_commits_drafts() {
        let model = Rc::new(VecModel::from(Vec::<SharedString>::new()));
        let mut has_draft = false;
        let mut line = |start_ms: u64, text: &str, final_: bool| {
            let row = timestamped(&json!({"start_ms": start_ms, "text": text}));
            if final_ && has_draft {
                let count = model.row_count();
                if count > 0 {
                    model.set_row_data(count - 1, row.into());
                }
            } else {
                model.push(row.into());
            }
            has_draft = !final_;
        };
        for n in 0..100 {
            line(n * 1000, &format!("line {n}"), true);
        }
        assert_eq!(model.row_count(), 100);
        assert_eq!(&*model.row_data(0).unwrap(), "00:00  line 0");
        line(100000, "drafting", false);
        assert_eq!(model.row_count(), 101);
        assert_eq!(&*model.row_data(100).unwrap(), "01:40  drafting");
        line(100000, "revised", true);
        assert_eq!(model.row_count(), 101);
        assert_eq!(&*model.row_data(100).unwrap(), "01:40  revised");
        assert!(!has_draft);
        model.clear();
        assert_eq!(model.row_count(), 0);
    }
    #[test]
    fn manual_question_trims_and_caps() {
        assert_eq!(manual_question("  Ship?  "), Ok("Ship?".to_string()));
        assert_eq!(manual_question(&"q".repeat(1200)).unwrap().len(), 1200);
        assert_eq!(manual_question(&"q".repeat(1201)), Err("Question exceeds 1200 characters."));
    }
}

