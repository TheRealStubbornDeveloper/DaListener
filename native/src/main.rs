#![windows_subsystem = "windows"]
mod windows;
mod worker;

use serde_json::{json, Value};
use slint::{ComponentHandle, ModelRc, SharedString};
use std::{
    cell::RefCell, collections::VecDeque, path::PathBuf, sync::mpsc::Sender, time::Duration,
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
fn answer_byline(confidence: &str, source: &str, score: f64) -> String {
    match confidence {
        "abstain" => "Not enough context".into(),
        "library" => format!("Library match {score:.2} · {source}"),
        _ => "From this meeting".into(),
    }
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

#[derive(Default)]
struct Cards {
    replies: VecDeque<(String, String, String, String)>,
    index: usize,
}
impl Cards {
    fn push(&mut self, q: String) {
        let follow = self.index + 1 >= self.replies.len();
        self.replies
            .push_back((q, String::new(), String::new(), String::new()));
        if self.replies.len() > 80 {
            self.replies.pop_front();
            self.index = self.index.saturating_sub(1);
        }
        if follow {
            self.index = self.replies.len() - 1;
        }
    }
    fn current(&self) -> (String, String, String, String) {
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
    cards: Cards,
    lines: VecDeque<String>,
    tray: bool,
    quitting: bool,
}

impl App {
    fn options(&self) -> Value {
        let w = &self.main;
        json!({"mode":w.get_mode().as_str(),"model":w.get_model().as_str(),"base":w.get_base().as_str(),
          "style":w.get_style().as_str(),"strict":w.get_strict(),"names":w.get_names().as_str(),
          "theme":w.get_theme().as_str(),"large":w.get_large(),"pinned":self.pop.get_pinned(),"shortcuts":w.get_shortcuts(),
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
                    w.set_base(text(&v["base"]));
                    w.set_model(text(&v["model"]));
                }
                Some("Local" | "Transcript only") => w.set_mode("Transcript only".into()),
                _ => {} // Old Automatic and Cloud settings use the new LAN defaults.
            }
            w.set_style(text(&v["style"]));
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
                    width.clamp(448, 3000) as u32,
                    height.clamp(260, 2500) as u32,
                ));
            }
        }
    }
    fn sync(&self) {
        let (w, p) = (&self.main, &self.pop);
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
        p.set_transcript(w.get_transcript());
        p.set_topic(w.get_topic());
        let (q, a, ask, byline) = self.cards.current();
        for win in [w, p] {
            win.set_question(q.as_str().into());
            win.set_answer(a.as_str().into());
            win.set_understanding(ask.as_str().into());
            win.set_byline(byline.as_str().into());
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
                    if action == "note" {
                        req["note"] = json!(w.get_note().as_str());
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
                    self.records.clear();
                    w.set_records(ModelRc::default());
                }
                self.revision += 1;
                let revision = self.revision;
                worker::start(req, move |event| {
                    let _ = slint::invoke_from_event_loop(move || {
                        update(|app| {
                            if revision == app.revision
                                && (event["page"] == app.main.get_page().as_str()
                                    || event["kind"] == "error")
                            {
                                app.event(event);
                            }
                        })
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
                    self.cards = Cards::default();
                    self.lines.clear();
                    w.set_transcript("".into());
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
            }
            "collapse" => {
                self.pop.set_collapsed(!self.pop.get_collapsed());
                let h = if self.pop.get_collapsed() {
                    80.
                } else if self.pop.get_compact() {
                    275.
                } else {
                    550.
                };
                self.pop.window().set_size(slint::LogicalSize::new(490., h));
            }
            "compact" => {
                self.pop.set_compact(!self.pop.get_compact());
                self.pop.window().set_size(slint::LogicalSize::new(
                    490.,
                    if self.pop.get_compact() { 275. } else { 550. },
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
            "ask" | "Shorter" | "retry" | "Technical" | "Explain" | "Example" | "Clarify"
                if w.get_live() =>
            {
                let q = if action == "ask" {
                    SharedString::default()
                } else {
                    w.get_question()
                };
                self.cards.index = self.cards.replies.len().saturating_sub(1);
                self.send(json!({"cmd":"ask","style":if action=="retry"||action=="ask"{""}else{action},"text":q.as_str()}));
            }
            _ => {}
        }
        self.sync();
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
            }
            "topic" => w.set_topic(s),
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
                if v["final"] == true {
                    self.lines.push_front(s.to_string());
                    self.lines.truncate(8);
                    w.set_transcript(self.lines.make_contiguous().join("\n").into());
                } else {
                    w.set_transcript(
                        format!("{s}\n{}", self.lines.make_contiguous().join("\n")).into(),
                    );
                }
            }
            "question" => {
                self.cards.push(s.to_string());
                if self.pop.get_collapsed() {
                    self.action("collapse");
                }
            }
            "answer" => {
                let confidence = v["confidence"].as_str().unwrap_or("meeting");
                let source = v["source"].as_str().unwrap_or("");
                let score = v["score"].as_f64().unwrap_or(0.0);
                if let Some(card) = self.cards.replies.back_mut() {
                    card.1 = s.to_string();
                    card.2 = v["ask"].as_str().unwrap_or("").to_string();
                    card.3 = answer_byline(confidence, source, score);
                }
            }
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
                if self.quitting {
                    let _ = slint::quit_event_loop();
                }
            }
            _ => {}
        }
        self.sync();
    }
}

fn main() -> Result<(), slint::PlatformError> {
    let w = Desk::new()?;
    let pop = Desk::new()?;
    pop.set_overlay(true);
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
        cards: Cards::default(),
        lines: VecDeque::new(),
        tray: true,
        quitting: false,
    };
    app.load();
    app.sync();
    APP.with(|cell| *cell.borrow_mut() = Some(app));
    dispatch("scan");
    let args = std::env::args().collect::<Vec<_>>();
    let has = |s: &str| args.iter().any(|arg| arg == s);
    if !has("--measure") || has("--tray-only") {
        windows::tray(!has("--measure") && w.get_shortcuts(), |action| {
            let _ = slint::invoke_from_event_loop(move || dispatch(action));
        });
    }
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
            for (n, page) in ["Home", "Settings", "Live", "Answers"]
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
                            app.event(json!({"kind":"question","text":"How should we handle a traffic spike?"}));
                            app.event(json!({"kind":"answer","text":"Start by measuring where requests slow down. Cache frequent reads and queue background work so users can still get a response."}));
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
                        if let Ok(pixels) = desk.window().take_snapshot() {
                            let path = prefs().with_file_name(format!("{page}.png"));
                            if let Ok(file) = std::fs::File::create(path) {
                                let mut enc =
                                    png::Encoder::new(file, pixels.width(), pixels.height());
                                enc.set_color(png::ColorType::Rgba);
                                enc.write_header()
                                    .unwrap()
                                    .write_image_data(pixels.as_bytes())
                                    .unwrap();
                            }
                        }
                    })
                });
            }
        }
        slint::Timer::single_shot(Duration::from_secs(9), || {
            let _ = slint::quit_event_loop();
        });
    }
    slint::run_event_loop_until_quit()
}

#[cfg(test)]
mod tests {
    use super::*;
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
        assert_eq!(answer_byline("abstain", "", 0.0), "Not enough context");
        assert_eq!(
            answer_byline("library", "Q3 planning", 0.94),
            "Library match 0.94 · Q3 planning"
        );
        assert_eq!(answer_byline("meeting", "", 0.0), "From this meeting");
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
            cards.push(n.to_string());
        }
        assert_eq!(cards.replies.len(), 80);
        assert_eq!(cards.current().0, "89");
        cards.index = 5;
        cards.push("later".into());
        assert_eq!(cards.current().0, "15");
    }
}
