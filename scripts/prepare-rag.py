"""Stage the offline MiniLM embedding bundle into build/rag with verified checksums.

Downloads from the pinned Hugging Face revision over httpx (following redirects),
verifies each file, and promotes verified downloads atomically. Files already
present with a valid checksum are reused, so a prepared bundle works offline.
"""
import hashlib
import sys
from pathlib import Path

import httpx

REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
REPO = Path(__file__).resolve().parent.parent
BUNDLE = REPO / "build" / "rag"
BASE = f"https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/{REVISION}"

FILES = [
    ("onnx/model_quantized.onnx", "model_quantized.onnx", "sha256",
     "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1"),
    ("tokenizer.json", "tokenizer.json", "gitblob",
     "c17ed520ed8438736732a54957a69306b8822215"),
]


def digest(algorithm, data):
    if algorithm == "sha256":
        return hashlib.sha256(data).hexdigest()
    header = f"blob {len(data)}\0".encode()
    return hashlib.sha1(header + data).hexdigest()


def stage(client=None):
    client = client if client is not None else httpx.Client(follow_redirects=True, timeout=300)
    BUNDLE.mkdir(parents=True, exist_ok=True)
    failures = []
    for remote, target_name, algorithm, expected in FILES:
        target = BUNDLE / target_name
        if target.exists() and digest(algorithm, target.read_bytes()) == expected:
            print(f"reuse {target_name}")
            continue
        try:
            with client.stream("GET", f"{BASE}/{remote}") as response:
                response.raise_for_status()
                data = b"".join(response.iter_bytes())
        except Exception as exc:
            failures.append(f"{target_name}: {exc}")
            continue
        if digest(algorithm, data) != expected:
            failures.append(f"{target_name}: checksum mismatch")
            continue
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        print(f"staged {target_name}")
    if failures:
        print("prepare-rag failed:", *failures, sep="\n  ")
        return False
    return True


if __name__ == "__main__":
    sys.exit(0 if stage() else 1)