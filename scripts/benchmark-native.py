"""Measure process working sets and CPU. Never opens a microphone or a meeting."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "native/target/release/dalistener-native.exe"


def measure(exe):
    for label, flags in (("hidden", ["--tray-only"]), ("home", []), ("home + answers", ["--overlay"])):
        start = time.perf_counter()
        with subprocess.Popen([exe, "--measure", *flags], cwd=ROOT) as child:
            p = psutil.Process(child.pid)
            time.sleep(2)
            if child.poll() is not None:
                raise RuntimeError(f"Window closed early ({child.returncode})")
            p.cpu_percent()
            values = []
            for _ in range(20):
                time.sleep(.25)
                values.append(p.memory_info().rss / 2**20)
            print(f"{label}: {sum(values) / len(values):.1f} MiB RSS, peak {max(values):.1f}, "
                  f"{p.cpu_percent():.2f}% of one core, {len(p.children(recursive=True))} children", flush=True)
            assert child.wait(timeout=10) == 0
            assert time.perf_counter() - start > 8


def worker(binary):
    cmd = [binary] if binary else [sys.executable, "-m", "dalistener.native_worker"]
    with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as child:
        child.stdin.write(json.dumps({"cmd": "benchmark", "mode": "Server"}) + "\n")
        child.stdin.flush()
        metrics = False
        for line in child.stdout:
            event = json.loads(line)
            print(event["text"], flush=True)
            if event["kind"] == "metrics":
                metrics = True
                p = psutil.Process(child.pid)
                print([(proc.name(), round(proc.memory_info().rss / 2**20, 1)) for proc in [p, *p.children(recursive=True)]])
                child.stdin.close()
        assert child.wait(timeout=10) == 0 and metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=EXE)
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--models", action="store_true")
    args = parser.parse_args()
    os.environ.setdefault("DALISTENER_DATA_DIR", str(ROOT / "build/native-check"))
    if args.models:
        worker(args.worker)
    else:
        measure(args.exe)
