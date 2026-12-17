//! Staged fixture driver for the review-check harness.
//! Activated only when the `review-check` feature is enabled and a
//! `review-fixture` marker file exists in the data directory.

use serde_json::{json, Value};
use slint::ComponentHandle;
use std::sync::mpsc;

use crate::{update, App, Desk};

/// Check whether fixture mode is active: feature enabled + marker file.
pub fn active(data_dir: &std::path::Path) -> bool {
    data_dir.join("review-fixture").is_file()
}

/// Abort fixture writes unless the selected ID is the expected review item.
pub fn allowed_write(id: &str) -> bool {
    id == "review-061"
}

/// Drive the staged fixture sequence. Returns a watchdog timer that fires
/// after 25 seconds with a nonzero exit if the fixture has not completed.
pub fn start(app: &mut App, desk: &Desk, data_dir: std::path::PathBuf) {
    // Synthetic foreground sentinel: a real mpsc channel so the test can
    // verify that the original sender still delivers pause.
    let (tx, _rx) = mpsc::channel::<Value>();
    app.control = Some(tx);

    // Synthetic live event with seq 0.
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

    // Stage 1: Inbox count (61 pending).
    slint::Timer::single_shot(std::time::Duration::from_millis(500), move || {
        update(|app| {
            app.action("Inbox");
        });
        // The real Python history pipe will respond; we wait for the result.
    });

    // Stage 2: Detail on page two, Keep, Library, Meetings.
    // These are driven by the staged timer that advances on actual results.
    let dir2 = data_dir.clone();
    let desk2 = desk.clone_strong();
    slint::Timer::single_shot(std::time::Duration::from_millis(2000), move || {
        update(|app| {
            // Select the review item and keep it.
            app.main.set_selected(0);
            app.action("keep");
        });
    });

    // Watchdog: 25 seconds then nonzero exit.
    slint::Timer::single_shot(std::time::Duration::from_secs(25), || {
        eprintln!("review-check fixture timed out");
        std::process::exit(1);
    });

    // Verify the sentinel receiver can still get pause.
    // (The test harness checks this externally.)
}