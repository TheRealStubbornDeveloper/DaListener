"""Exercise actual Windows process loopback against a silent test child only."""
import io
import os
import subprocess
import sys
import threading
import time
import wave


def silent_player():
    import winsound
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 48000, 0, "NONE", "uncompressed"))
        audio.writeframes(bytes(48000 * 2 * 5))
    print(os.getpid(), flush=True)
    winsound.PlaySound(buffer.getvalue(), winsound.SND_MEMORY)


def verify():
    from dalistener.dashboard.windows_audio import app_sources, capture_process
    import psutil
    with subprocess.Popen([sys.executable, __file__, "--player"], stdout=subprocess.PIPE) as player:
        pid = int(player.stdout.readline())
        # Windows venv launchers can spawn the actual interpreter as a child.
        assert pid == player.pid or pid in [p.pid for p in psutil.Process(player.pid).children()]
        source = None
        for _ in range(25):
            source = next((s for s in app_sources()[0] if s.pid == pid and s.active), None)
            if source:
                break
            time.sleep(.1)
        assert source, "No active playback endpoint for the silent test process"
        stop = threading.Event()
        ready = threading.Event()
        frames = []
        def receive(samples):
            frames.append(len(samples))
            if len(frames) >= 12:
                stop.set()
        timer = threading.Timer(4, stop.set)
        timer.start()
        try:
            capture_process(source, stop, receive, ready.set)
        finally:
            timer.cancel()
        assert ready.is_set() and frames
        print("Process loopback delivered", sum(frames), "samples from test child")


if __name__ == "__main__":
    if "--player" in sys.argv:
        silent_player()
    else:
        verify()
