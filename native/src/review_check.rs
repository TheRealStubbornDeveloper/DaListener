//! Staged fixture driver for the review-check harness.
//! Activated only when the `review-check` feature is enabled and a
//! `review-fixture` marker file exists in the data directory.

use serde_json::{json, Value};
use slint::ComponentHandle;
use std::sync::mpsc;

use crate::{update, App, Desk, write_snapshot};

/// Check whether fixture mode is active: feature enabled + marker file.
pub fn active(data_dir: &std::path::Path) -> bool {
    data_dir.join("review-fixture").is_file()
}

/// Abort fixture writes unless the selected ID is the expected review item.
pub fn allowed_write(id: &str) -> bool {
    id == "review-061"
}

/// Drive the staged fixture sequence through all required pages.
pub fn start(app: &mut App, desk: &Desk, _data_dir: std::path::PathBuf) {
    // Synthetic foreground sentinel.
    let (tx, _rx) = mpsc::channel::<Value>();
    app.control = Some(tx);

    // Synthetic live event with seq 0 (deferred to avoid RefCell re-borrow).
    slint::Timer::single_shot(std::time::Duration::from_millis(50), || {
        update(|app| {
            app.event(json!({
                "kind": "live",
                "text": "Zoom (auto) · Local speech only",
                "seq": 0,
                "source": {"kind": "auto"},
                "source_label": "Zoom",
                "answers_available": true
            }));
        });
    });

    let desk_main = desk.clone_strong();
    let desk_pop = desk.clone_strong();

    // Stage 1: Home snapshot.
    slint::Timer::single_shot(std::time::Duration::from_millis(300), {
        let d = desk_main.clone_strong();
        move || { update(|app| { app.main.set_page("Home".into()); }); write_snapshot(&d, "Home"); }
    });

    // Stage 2: Settings snapshot.
    slint::Timer::single_shot(std::time::Duration::from_millis(600), {
        let d = desk_main.clone_strong();
        move || { update(|app| { app.main.set_page("Settings".into()); }); write_snapshot(&d, "Settings"); }
    });

    // Stage 3: Live snapshot.
    slint::Timer::single_shot(std::time::Duration::from_millis(900), {
        let d = desk_main.clone_strong();
        move || { update(|app| { app.main.set_page("Live".into()); }); write_snapshot(&d, "Live"); }
    });

    // Stage 4: Answers (overlay) snapshot.
    slint::Timer::single_shot(std::time::Duration::from_millis(1200), {
        let d = desk_pop.clone_strong();
        move || {
            update(|app| {
                app.action("pop");
                app.event(json!({"kind":"question","generation":1,"text":"How should we handle a traffic spike?"}));
                app.event(json!({"kind":"answer","generation":1,"confidence":0.8,"basis":"This meeting","text":"Start by measuring where requests slow down.","final":true}));
            });
            write_snapshot(&d, "Answers");
        }
    });

    // Stage 5: Inbox — navigate and let the real history pipe respond.
    slint::Timer::single_shot(std::time::Duration::from_millis(1800), {
        let d = desk_main.clone_strong();
        move || { update(|app| { app.action("Inbox"); }); }
    });

    // Stage 6: Inbox snapshot (after history responds).
    slint::Timer::single_shot(std::time::Duration::from_millis(3000), {
        let d = desk_main.clone_strong();
        move || { write_snapshot(&d, "Inbox"); }
    });

    // Stage 7: Library snapshot.
    slint::Timer::single_shot(std::time::Duration::from_millis(3500), {
        let d = desk_main.clone_strong();
        move || { update(|app| { app.action("Library"); }); write_snapshot(&d, "Library"); }
    });

    // Stage 8: Meetings snapshot.
    slint::Timer::single_shot(std::time::Duration::from_millis(4000), {
        let d = desk_main.clone_strong();
        move || { update(|app| { app.action("Meetings"); }); write_snapshot(&d, "Meetings"); }
    });

    // Stage 9: Quit after all snapshots.
    slint::Timer::single_shot(std::time::Duration::from_millis(5000), || {
        let _ = slint::quit_event_loop();
    });

    // Watchdog: 25 seconds then nonzero exit.
    slint::Timer::single_shot(std::time::Duration::from_secs(25), || {
        eprintln!("review-check fixture timed out");
        std::process::exit(1);
    });
}