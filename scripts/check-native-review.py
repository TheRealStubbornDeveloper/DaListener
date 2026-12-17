"""Review-check harness for the native UI. Seeds synthetic data, launches the
app in fixture mode, drives interactions, captures PNGs, and asserts outcomes.
Never opens a microphone, meeting, or remote service."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "native/target/release/dalistener-native.exe"
SNAPSHOT_DIR = ROOT / "build/native-check/review"

sys.path.insert(0, str(ROOT))
from dalistener.dashboard.capture_inbox import CaptureInbox
from dalistener.models import TranscriptEvent, SourceKind, Stability


def seed_data(data_dir: Path):
    """Seed 61 pending captures, one kept, and one meeting with project/note."""
    captures_db = data_dir / "captures.db"
    store = CaptureInbox(captures_db)
    base = 1_700_000_000.0
    for i in range(61):
        key = f"review-{i:03d}"
        store.start(key, "src", f"Review item {i:03d}", base + i)
    # Seed one kept item.
    store.start("kept-1", "src", "Kept item", base + 1000)
    store.update("kept-1", {"kept": True})
    # Seed a meeting with project and note.
    assistant_db = data_dir / "assistant.db"
    meeting_store = CaptureInbox(assistant_db)
    meeting_store.start("meeting-1", "meeting", "Test meeting", base)
    meeting_store.update("meeting-1", {"collection": "Atlas", "note": "Test note"})
    meeting_store.save_line(
        TranscriptEvent("meeting-1", SourceKind.SYSTEM, "u1", "Hello all.", 0, 900, 1, Stability.FINAL),
        "u1", 0,
    )
    meeting_store.finish("meeting-1", base + 1)


def run_fixture(data_dir: Path):
    """Launch the app in fixture mode and wait for completion."""
    env = os.environ.copy()
    env["DALISTENER_DATA_DIR"] = str(data_dir)
    # Create the marker file.
    (data_dir / "review-fixture").write_text("")
    child = subprocess.Popen(
        [str(EXE), "--measure", "--snapshots"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        stdout, stderr = child.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate()
        raise RuntimeError("Fixture timed out (30s)")
    if child.returncode != 0:
        raise RuntimeError(f"Fixture exited {child.returncode}: {stderr.decode(errors='replace')}")


def check_snapshots(data_dir: Path):
    """Verify expected PNG files exist and are nonempty."""
    expected = ["Home", "Settings", "Live", "Answers", "Inbox", "Library", "Meetings"]
    snapshot_dir = data_dir  # write_snapshot writes to prefs() dir
    missing = []
    for name in expected:
        path = snapshot_dir / f"{name}.png"
        if not path.exists() or path.stat().st_size == 0:
            missing.append(name)
    if missing:
        raise RuntimeError(f"Missing or empty snapshots: {missing}")


def affinity_check(pid: int):
    """Read-only Win32 query: print matching window titles and affinity values."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    results = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd, lparam):
        pid_buf = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_buf))
        if pid_buf.value == pid:
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            affinity = wintypes.DWORD()
            user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity))
            results.append((buf.value, affinity.value))
        return True

    user32.EnumWindows(enum_proc, 0)
    for title, affinity in results:
        print(f"  {title!r}: affinity=0x{affinity:02x}")
    return results


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--affinity", type=int, help="Read-only affinity check for PID")
    args = parser.parse_args()

    if args.affinity:
        affinity_check(args.affinity)
        return

    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp)
        seed_data(data_dir)
        run_fixture(data_dir)
        check_snapshots(data_dir)
        # Copy generated PNGs for inspection.
        out_dir = SNAPSHOT_DIR / f"run-{int(time.time())}"
        out_dir.mkdir(parents=True, exist_ok=True)
        for png in data_dir.glob("*.png"):
            shutil.copy2(png, out_dir / png.name)
        print(f"Snapshots saved to {out_dir}")
        print("Review check passed.")


if __name__ == "__main__":
    main()