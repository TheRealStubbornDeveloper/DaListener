from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

from .branding import LABELS, activity, brand_image, native_icon


log = logging.getLogger(__name__)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def sign_in_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, "DaListener")[0])
    except FileNotFoundError:
        return False


def set_sign_in(enabled: bool) -> None:
    if sys.platform != "win32":
        raise ValueError("Start at sign-in is only available on Windows.")
    import winreg

    executable = Path(sys.executable)
    command = [str(executable), "--tray-only"]
    if not getattr(sys, "frozen", False):
        windowless = executable.with_name("pythonw.exe")
        command = [str(windowless if windowless.exists() else executable), "-m", "dalistener.dashboard.server", "--tray-only"]
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "DaListener", 0, winreg.REG_SZ, subprocess.list2cmdline(command))
        else:
            try:
                winreg.DeleteValue(key, "DaListener")
            except FileNotFoundError:
                pass


def dashboard_hwnd():
    find_window = ctypes.windll.user32.FindWindowW
    find_window.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    find_window.restype = ctypes.c_void_p
    return find_window("Chrome_WidgetWin_1", "DaListener — Capture Inbox")


def open_dashboard(url: str, view: str = "") -> None:
    if sys.platform == "win32" and not view:
        hwnd = dashboard_hwnd()
        if hwnd:
            user32 = ctypes.windll.user32
            handle = ctypes.c_void_p(hwnd)
            if user32.IsIconic(handle):
                user32.ShowWindow(handle, 9)  # Restore only a minimized window.
            if not user32.SetForegroundWindow(handle):
                user32.FlashWindow(handle, True)
            return
    if view:
        url = f"{url}&view={view}"
    if sys.platform == "win32":
        for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            root = os.environ.get(variable)
            if not root:
                continue
            edge = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if edge.is_file():
                try:
                    subprocess.Popen([str(edge), f"--app={url}"],
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    return
                except OSError:
                    log.exception("Could not open the dedicated Edge window")
    webbrowser.open(url)


class TaskbarIcons:
    """Set the app-mode window icon and use Windows' native taskbar overlay."""

    def __init__(self):
        from comtypes import CLSCTX_INPROC_SERVER, GUID, IUnknown, CoCreateInstance

        class TaskbarList3(IUnknown):
            _iid_ = GUID("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}")
            _methods_ = []

        self.taskbar = CoCreateInstance(GUID("{56FDF344-FD6D-11D0-958A-006097C9A090}"), TaskbarList3, CLSCTX_INPROC_SERVER)
        initialize = ctypes.WINFUNCTYPE(ctypes.c_long)(3, "HrInit")
        if initialize(self.taskbar) < 0:
            raise OSError("Windows taskbar initialization failed.")
        # ITaskbarList3::SetOverlayIcon follows the thumbnail-toolbar methods.
        self.set_overlay = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
        )(18, "SetOverlayIcon")
        self.base = [native_icon(16), native_icon(32)]
        self.overlays = {state: native_icon(16, state, overlay=True) for state in LABELS}
        self.window = None
        self.previous = []
        self.state = ""

    @staticmethod
    def _set_window_icon(hwnd, slot, icon):
        send = ctypes.windll.user32.SendMessageTimeoutW
        send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p,
                         ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
        send.restype = ctypes.c_void_p
        previous = ctypes.c_size_t()
        send(hwnd, 0x80, slot, icon, 2, 100, ctypes.byref(previous))  # WM_SETICON, SMTO_ABORTIFHUNG
        return previous.value

    def refresh(self, state):
        hwnd = dashboard_hwnd()
        if not hwnd:
            return
        if hwnd != self.window:
            self.previous = [self._set_window_icon(hwnd, slot, icon) for slot, icon in enumerate(self.base)]
            self.window, self.state = hwnd, ""
        if state != self.state:
            try:
                if self.set_overlay(self.taskbar, hwnd, self.overlays[state], LABELS[state]) >= 0:
                    self.state = state
            except OSError:
                pass  # Explorer may not have created the taskbar button yet.

    def close(self):
        if self.window and self.window == dashboard_hwnd():
            try:
                self.set_overlay(self.taskbar, self.window, None, None)
            except OSError:
                pass
            for slot, icon in enumerate(self.previous):
                self._set_window_icon(self.window, slot, icon)
        for icon in (*self.base, *self.overlays.values()):
            if icon:
                ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(icon))


class DesktopTray:
    def __init__(self, capture, url: str, shutdown):
        import pystray

        self.capture = capture
        loop = asyncio.get_running_loop()

        def on_loop(action):
            return lambda *_args: loop.call_soon_threadsafe(action)

        def toggle():
            settings = capture.settings
            try:
                capture.configure(settings.model_copy(update={"enabled": not settings.enabled}))
            except (OSError, ValueError) as exc:
                self.icon.notify(str(exc), "DaListener")

        def window(view=""):
            return lambda *_args: loop.call_soon_threadsafe(
                lambda: asyncio.create_task(asyncio.to_thread(open_dashboard, url, view)),
            )

        self.images = {state: brand_image(48, state) for state in LABELS}
        self.state = ""
        self.icon = pystray.Icon("DaListener", self.images["paused"], "DaListener", pystray.Menu(
            pystray.MenuItem("Open Capture Inbox", window(), default=True),
            pystray.MenuItem("Change sound sources…", window("sources")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Pause listening", on_loop(toggle), visible=lambda _: capture.settings.enabled),
            pystray.MenuItem("Resume listening", on_loop(toggle), visible=lambda _: not capture.settings.enabled),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit DaListener", on_loop(shutdown)),
        ))

    async def run(self):
        from importlib import import_module

        from .windows_audio import audio_apartment

        # comtypes may initialize its importing thread as STA. Load it before
        # requesting a COM apartment on this thread.
        import_module("comtypes")
        self.icon.run_detached()
        with audio_apartment():
            try:
                taskbar = TaskbarIcons()
            except (ImportError, OSError):
                log.info("Native taskbar overlays are unavailable.", exc_info=True)
                taskbar = None
            try:
                while True:
                    new_state = activity(self.capture.settings.enabled, self.capture.state)
                    if new_state != self.state:
                        self.state = new_state
                        self.icon.title = f"DaListener — {LABELS[new_state]}"
                        self.icon.icon = self.images[new_state]
                        if self.icon.visible:
                            self.icon.update_menu()
                    if taskbar:
                        taskbar.refresh(new_state)
                    await asyncio.sleep(.40)
            finally:
                if taskbar:
                    taskbar.close()
                self.icon.stop()
