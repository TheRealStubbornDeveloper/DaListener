use std::{mem::size_of, os::windows::io::AsRawHandle, process::Child, ptr::null_mut};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::{
            Diagnostics::ToolHelp::*, JobObjects::*, LibraryLoader::GetModuleHandleW,
            SystemInformation::*,
        },
        UI::{Input::KeyboardAndMouse::*, Shell::*, WindowsAndMessaging::*},
    },
};

pub fn on_screen(x: i32, y: i32) -> bool {
    unsafe { !MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONULL).is_null() }
}

// WDA_EXCLUDEFROMCAPTURE keeps the window visible on screen but absent from
// screen captures; WDA_NONE restores normal capture behavior. Reports only
// confirmed states: enabling needs a successful set plus a 0x11 readback;
// disabling needs a successful set to 0x00 with no contradictory readback.
// This says nothing about capture methods Windows does not mediate.
pub fn set_capture_excluded(hwnd: *mut core::ffi::c_void, excluded: bool) -> bool {
    if hwnd.is_null() {
        return false;
    }
    unsafe {
        if SetWindowDisplayAffinity(hwnd, if excluded { 0x11 } else { 0x00 }) == 0 {
            return false;
        }
        let mut affinity = 0u32;
        if GetWindowDisplayAffinity(hwnd, &mut affinity) == 0 {
            // Readback unavailable: only a disable, which cannot contradict.
            return !excluded;
        }
        if excluded {
            affinity == 0x11
        } else {
            affinity == 0x00
        }
    }
}

pub fn hardware() -> String {
    unsafe {
        let mut ram = MEMORYSTATUSEX::default();
        ram.dwLength = size_of::<MEMORYSTATUSEX>() as u32;
        GlobalMemoryStatusEx(&mut ram);
        let mut display = DISPLAY_DEVICEW::default();
        display.cb = size_of_val(&display) as u32;
        EnumDisplayDevicesW(std::ptr::null(), 0, &mut display, 0);
        let gpu = String::from_utf16_lossy(&display.DeviceString);
        format!(
            "{}   ·   {} logical cores   ·   {:.1} of {:.1} GiB RAM free",
            gpu.trim_end_matches('\0'),
            std::thread::available_parallelism().map_or(1, |n| n.get()),
            ram.ullAvailPhys as f64 / 1073741824.,
            ram.ullTotalPhys as f64 / 1073741824.
        )
    }
}

pub fn zoom_open() -> bool {
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snapshot == INVALID_HANDLE_VALUE {
            return false;
        }
        let mut entry = PROCESSENTRY32W::default();
        entry.dwSize = size_of::<PROCESSENTRY32W>() as u32;
        let mut found = Process32FirstW(snapshot, &mut entry) != 0;
        while found {
            let name = &entry.szExeFile;
            let len = name.iter().position(|c| *c == 0).unwrap_or(name.len());
            if String::from_utf16_lossy(&name[..len]).eq_ignore_ascii_case("Zoom.exe") {
                break;
            }
            found = Process32NextW(snapshot, &mut entry) != 0;
        }
        CloseHandle(snapshot);
        found
    }
}

// If the desktop crashes, Windows also closes its model and capture processes.
pub struct Job(HANDLE);
impl Job {
    pub fn guard(child: &Child) -> Self {
        unsafe {
            let job = CreateJobObjectW(null_mut(), std::ptr::null());
            let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if !job.is_null()
                && SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                    size_of_val(&info) as u32,
                ) != 0
            {
                AssignProcessToJobObject(job, child.as_raw_handle());
            }
            Job(job)
        }
    }
}
impl Drop for Job {
    fn drop(&mut self) {
        unsafe {
            if !self.0.is_null() {
                CloseHandle(self.0);
            }
        }
    }
}

const TRAY: u32 = WM_APP + 1;
unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if msg == TRAY && lp as u32 == WM_LBUTTONUP {
        PostMessageW(hwnd, WM_COMMAND, 1, 0);
        return 0;
    }
    if msg == TRAY && lp as u32 == WM_RBUTTONUP {
        let menu = CreatePopupMenu();
        for (i, label) in [
            w!("Open DaListener"),
            w!("Toggle answers"),
            w!("Pause / resume"),
            w!("End meeting"),
            w!("Quit DaListener"),
        ]
        .iter()
        .enumerate()
        {
            AppendMenuW(menu, MF_STRING, i + 1, *label);
        }
        let mut point = POINT::default();
        GetCursorPos(&mut point);
        SetForegroundWindow(hwnd);
        TrackPopupMenu(menu, TPM_RIGHTBUTTON, point.x, point.y, 0, hwnd, null_mut());
        DestroyMenu(menu);
        return 0;
    }
    DefWindowProcW(hwnd, msg, wp, lp)
}

pub fn tray(shortcuts: bool, send: impl Fn(&'static str) + Send + 'static) {
    std::thread::spawn(move || unsafe {
        let instance = GetModuleHandleW(std::ptr::null());
        let name = w!("DaListenerNativeTray");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(proc),
            hInstance: instance,
            lpszClassName: name,
            ..Default::default()
        };
        RegisterClassW(&wc);
        let hwnd = CreateWindowExW(
            0,
            name,
            name,
            0,
            0,
            0,
            0,
            0,
            null_mut(),
            null_mut(),
            instance,
            null_mut(),
        );
        let mut icon = NOTIFYICONDATAW::default();
        icon.cbSize = size_of_val(&icon) as u32;
        icon.hWnd = hwnd;
        icon.uID = 1;
        icon.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
        icon.uCallbackMessage = TRAY;
        icon.hIcon = LoadIconW(instance, 1 as _);
        if icon.hIcon.is_null() {
            icon.hIcon = LoadIconW(null_mut(), IDI_APPLICATION);
        }
        for (dst, c) in icon.szTip.iter_mut().zip("DaListener".encode_utf16()) {
            *dst = c;
        }
        if hwnd.is_null() || Shell_NotifyIconW(NIM_ADD, &icon) == 0 {
            send("no-tray");
            return;
        }
        for (i, key) in [32, 65, 80, 83, 82, 37, 39].iter().enumerate() {
            if !shortcuts {
                break;
            }
            if RegisterHotKey(
                hwnd,
                i as i32 + 1,
                MOD_ALT | MOD_CONTROL | MOD_NOREPEAT,
                *key,
            ) == 0
            {
                send("conflict");
            }
        }
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            if msg.message == WM_COMMAND || msg.message == WM_HOTKEY {
                let actions: &[&str] = if msg.message == WM_COMMAND {
                    &["show", "toggle", "pause", "stop", "quit"]
                } else {
                    &["toggle", "ask", "pause", "Shorter", "retry", "prev", "next"]
                };
                if let Some(action) = actions.get(msg.wParam.wrapping_sub(1)) {
                    send(action);
                    if *action == "quit" {
                        break;
                    }
                }
            } else {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        Shell_NotifyIconW(NIM_DELETE, &icon);
        DestroyWindow(hwnd);
    });
}
