"""In-game Diplomatic Court overlay, global hotkey, and borderless helper for Attila."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

OVERLAY_HOTKEYS: tuple[str, ...] = (
    "F9",
    "F10",
    "F11",
    "Ctrl+Shift+D",
    "Ctrl+Shift+C",
    "Alt+C",
    "Off",
)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 0x5457  # 'TW'

_VK_MAP: dict[str, int] = {
    **{f"F{n}": 0x70 + (n - 1) for n in range(1, 13)},
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord("0") + d for d in range(10)},
}


def parse_hotkey(spec: str | None) -> tuple[int, int] | None:
    """Parse a hotkey string like 'F9' or 'Ctrl+Shift+D' into (win32_mods, vk).

    Returns None when disabled ('Off' or empty). Raises ValueError for invalid specs.
    """
    text = str(spec or "").strip()
    if not text or text.lower() in ("off", "none"):
        return None
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return None
    mods = MOD_NOREPEAT
    key_token = parts[-1].upper()
    for mod in parts[:-1]:
        m = mod.lower()
        if m in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif m == "shift":
            mods |= MOD_SHIFT
        elif m == "alt":
            mods |= MOD_ALT
        else:
            raise ValueError(f"Unknown hotkey modifier {mod!r} in {spec!r}.")
    vk = _VK_MAP.get(key_token)
    if vk is None:
        raise ValueError(f"Unsupported hotkey key {key_token!r} in {spec!r}.")
    return (mods, vk)


def _process_image_name(pid: int) -> str:
    """Return lowercase executable basename for a Win32 PID, or '' if inaccessible."""
    if not pid or sys.platform != "win32":
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
    except Exception:  # noqa: BLE001
        pass
    finally:
        kernel32.CloseHandle(handle)
    return ""


def _configure_set_window_pos(user32: Any) -> None:
    """Ensure 64-bit HWND argtypes so HWND_TOPMOST (-1) and HWND_NOTOPMOST (-2) work on x64 Windows."""
    try:
        fn = user32.SetWindowPos
        if getattr(fn, "argtypes", None) is None:
            fn.argtypes = [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            fn.restype = wintypes.BOOL
    except Exception:  # noqa: BLE001 - mock objects in offline tests may not expose real ctypes callables
        pass


def find_attila_hwnd() -> int:
    """Return the main visible HWND owned by attila.exe, or 0 if not found."""
    if sys.platform != "win32":
        return 0
    try:
        user32 = ctypes.windll.user32
        by_exe: list[int] = []
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        own_pid = os.getpid()

        def _enum(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            title = buf.value.strip()
            if title.startswith(("ATTILA LLM AI", "ATTILA Smart AI")):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) == own_pid:
                return True
            exe = _process_image_name(int(pid.value))
            if exe == "attila.exe":
                by_exe.append(int(hwnd))
                return False
            return True

        user32.EnumWindows(EnumWindowsProc(_enum), 0)
        if by_exe:
            return by_exe[0]
        exact = int(user32.FindWindowW(None, "Total War: ATTILA") or 0)
        if exact:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(exact, ctypes.byref(pid))
            if _process_image_name(int(pid.value)) == "attila.exe":
                return exact
        return 0
    except Exception:  # noqa: BLE001
        return 0


def focus_attila() -> bool:
    """Return keyboard focus cleanly to Total War: ATTILA if it is open."""
    hwnd = find_attila_hwnd()
    if not hwnd or sys.platform != "win32":
        return False
    try:
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        return True
    except Exception:  # noqa: BLE001
        return False


def bring_window_to_front(hwnd: int) -> bool:
    """Force a Tk/Win32 window above borderless games and give it keyboard focus."""
    if not hwnd or sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        _configure_set_window_pos(user32)
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)

        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
        return True
    except Exception:  # noqa: BLE001
        return False


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def apply_borderless_attila() -> tuple[bool, str]:
    """Strip title bar & borders from Attila's window and stretch it to full monitor size."""
    if sys.platform != "win32":
        return False, "Borderless helper is Windows-only."
    hwnd = find_attila_hwnd()
    if not hwnd:
        return False, "Total War: ATTILA window not found."
    try:
        user32 = ctypes.windll.user32
        _configure_set_window_pos(user32)
        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        WS_BORDER = 0x00800000
        WS_DLGFRAME = 0x00400000
        WS_CAPTION = 0x00C00000
        WS_THICKFRAME = 0x00040000
        WS_MINIMIZEBOX = 0x00020000
        WS_MAXIMIZEBOX = 0x00010000
        WS_SYSMENU = 0x00080000
        WS_EX_DLGMODALFRAME = 0x00000001
        WS_EX_WINDOWEDGE = 0x00000100
        WS_EX_CLIENTEDGE = 0x00000200
        WS_EX_STATICEDGE = 0x00020000
        SW_RESTORE = 9
        HWND_NOTOPMOST = -2
        SWP_FRAMECHANGED = 0x0020
        SWP_SHOWWINDOW = 0x0040
        MONITOR_DEFAULTTONEAREST = 2

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)

        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        new_style = style & ~(
            WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU | WS_BORDER | WS_DLGFRAME
        )
        user32.SetWindowLongW(hwnd, GWL_STYLE, new_style)

        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_ex = ex_style & ~(WS_EX_DLGMODALFRAME | WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE | WS_EX_STATICEDGE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)

        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False, "Could not query monitor dimensions."
        rc = mi.rcMonitor
        w = rc.right - rc.left
        h = rc.bottom - rc.top
        ok_pos = user32.SetWindowPos(hwnd, HWND_NOTOPMOST, rc.left, rc.top, w, h, SWP_FRAMECHANGED | SWP_SHOWWINDOW)
        if not ok_pos:
            return False, "Borderless resize failed (SetWindowPos returned 0)."
        return True, f"Borderless applied ({w}x{h})."
    except Exception as exc:  # noqa: BLE001
        return False, f"Borderless helper failed: {exc}"


class GlobalHotkey:
    """Windows global hotkey listener using GetAsyncKeyState polling.

    Works reliably even while DirectInput/Raw Input games like Total War: ATTILA
    have foreground focus, and never fails with ERROR_HOTKEY_ALREADY_REGISTERED.
    """

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._active_spec: str | None = None
        self._registered = False

    @property
    def active_spec(self) -> str | None:
        return self._active_spec

    @property
    def registered(self) -> bool:
        return self._registered

    def start(self, spec: str | None) -> bool:
        """(Re)start listening for a global hotkey. Returns True if active or cleanly disabled."""
        self.stop()
        parsed = parse_hotkey(spec)
        self._active_spec = spec if parsed is not None else "Off"
        if parsed is None or sys.platform != "win32":
            return True
        mods, vk = parsed
        req_ctrl = bool(mods & MOD_CONTROL)
        req_shift = bool(mods & MOD_SHIFT)
        req_alt = bool(mods & MOD_ALT)
        stop_ev = threading.Event()
        with self._lock:
            self._stop_event = stop_ev

        def _loop() -> None:
            user32 = ctypes.windll.user32
            VK_SHIFT = 0x10
            VK_CONTROL = 0x11
            VK_MENU = 0x12
            was_down = False
            last_fire = 0.0
            self._registered = True
            try:
                while not stop_ev.is_set():
                    key_down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                    if key_down:
                        ctrl_down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                        shift_down = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                        alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                        combo_down = (
                            ctrl_down == req_ctrl
                            and shift_down == req_shift
                            and alt_down == req_alt
                        )
                    else:
                        combo_down = False
                    if combo_down and not was_down:
                        now = time.monotonic()
                        if now - last_fire >= 0.25:
                            last_fire = now
                            try:
                                self._on_trigger()
                            except Exception:  # noqa: BLE001
                                pass
                    was_down = combo_down
                    stop_ev.wait(0.03)
            finally:
                self._registered = False

        t = threading.Thread(target=_loop, name="attila-overlay-hotkey", daemon=True)
        with self._lock:
            self._thread = t
        t.start()
        return True

    def stop(self) -> None:
        with self._lock:
            ev = self._stop_event
            t = self._thread
            self._thread = None
        ev.set()
        if t is not None and t.is_alive():
            t.join(timeout=1.0)
        self._registered = False


class DiplomacyOverlay:
    """Floating always-on-top Diplomatic Court chat overlay."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        on_select_court: Callable[[str], None],
        on_send: Callable[[str], None],
        on_borderless: Callable[[], None],
        hotkey_label_fn: Callable[[], str],
    ) -> None:
        self.root = root
        self._on_select_court = on_select_court
        self._on_send = on_send
        self._on_borderless = on_borderless
        self._hotkey_label_fn = hotkey_label_fn
        self.window: tk.Toplevel | None = None
        self.court_var = tk.StringVar()
        self.hint_var = tk.StringVar(value="Launch or attach to a campaign to open court chat.")
        self.input_var = tk.StringVar()
        self._label_to_key: dict[str, str] = {}
        self._key_to_label: dict[str, str] = {}
        self._drag_offset = (0, 0)
        self._court_combo: ttk.Combobox | None = None
        self._transcript: tk.Text | None = None
        self._entry: tk.Text | None = None
        self._send_btn: ttk.Button | None = None
        self._title_lbl: ttk.Label | None = None

    @property
    def is_visible(self) -> bool:
        if self.window is None:
            return False
        try:
            return bool(self.window.winfo_exists() and self.window.state() != "withdrawn")
        except tk.TclError:
            return False

    def _ensure_window(self) -> tk.Toplevel:
        if self.window is not None and self.window.winfo_exists():
            return self.window
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        win.configure(bg="#14181e")

        width, height = 430, 520
        try:
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            x = max(20, sw - width - 24)
            y = max(36, (sh - height) // 2)
            win.geometry(f"{width}x{height}+{x}+{y}")
        except tk.TclError:
            win.geometry(f"{width}x{height}")

        outer = tk.Frame(win, bg="#14181e", highlightbackground="#3e4b5c", highlightthickness=1, padx=10, pady=8)
        outer.pack(fill="both", expand=True)

        # Draggable header bar
        header = tk.Frame(outer, bg="#1d242e", padx=8, pady=6)
        header.pack(fill="x", pady=(0, 6))
        self._title_lbl = ttk.Label(
            header,
            text=f"Diplomatic Court ({self._hotkey_label_fn()})",
            font=("Segoe UI", 10, "bold"),
        )
        self._title_lbl.pack(side="left")
        close_btn = tk.Button(
            header, text="×", command=lambda: self.hide(return_focus=True),
            bg="#1d242e", fg="#d7dde6", activebackground="#334155", activeforeground="#ffffff",
            relief="flat", bd=0, font=("Segoe UI", 11, "bold"), padx=6, cursor="hand2",
        )
        close_btn.pack(side="right")
        border_btn = tk.Button(
            header, text="Borderless", command=self._on_borderless,
            bg="#263140", fg="#c6d0dd", activebackground="#36465c", activeforeground="#ffffff",
            relief="flat", bd=0, font=("Segoe UI", 8), padx=6, pady=2, cursor="hand2",
        )
        border_btn.pack(side="right", padx=(0, 6))

        def start_drag(ev: Any) -> None:
            self._drag_offset = (ev.x_root - win.winfo_x(), ev.y_root - win.winfo_y())

        def do_drag(ev: Any) -> None:
            win.geometry(f"+{ev.x_root - self._drag_offset[0]}+{ev.y_root - self._drag_offset[1]}")

        for drag_w in (header, self._title_lbl):
            drag_w.bind("<Button-1>", start_drag)
            drag_w.bind("<B1-Motion>", do_drag)

        # Court selector row
        sel_row = tk.Frame(outer, bg="#14181e")
        sel_row.pack(fill="x", pady=(0, 4))
        tk.Label(sel_row, text="Court:", bg="#14181e", fg="#9fb0c4", font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        self._court_combo = ttk.Combobox(sel_row, textvariable=self.court_var, state="readonly", width=32)
        self._court_combo.pack(side="left", fill="x", expand=True)
        self._court_combo.bind("<<ComboboxSelected>>", self._handle_court_pick)

        tk.Label(
            outer, textvariable=self.hint_var, bg="#14181e", fg="#95a3b5",
            font=("Segoe UI", 8), anchor="w", justify="left", wraplength=400,
        ).pack(fill="x", pady=(0, 4))

        # Input row packed FIRST at the bottom so it is NEVER clipped by the transcript above it
        in_row = tk.Frame(outer, bg="#14181e")
        in_row.pack(side="bottom", fill="x", pady=(6, 0))
        self._send_btn = ttk.Button(in_row, text="Send", command=self._handle_send)
        self._send_btn.pack(side="right", anchor="s", ipady=6)
        self._entry = tk.Text(
            in_row, height=3, width=1, wrap="word", bg="#0e1217", fg="#e6edf5",
            insertbackground="#e6edf5", relief="solid", bd=1,
            highlightthickness=1, highlightbackground="#3e4b5c", highlightcolor="#eac583",
            padx=8, pady=6, font=("Segoe UI", 10),
        )
        self._entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._entry.bind("<Return>", self._handle_return)

        # Transcript fills the remaining middle space cleanly
        text_frame = tk.Frame(outer, bg="#0e1217")
        text_frame.pack(side="top", fill="both", expand=True)
        scroll = ttk.Scrollbar(text_frame, orient="vertical")
        scroll.pack(side="right", fill="y")
        self._transcript = tk.Text(
            text_frame, height=10, width=1, wrap="word", state="disabled", bg="#0e1217", fg="#e6edf5",
            insertbackground="#e6edf5", relief="flat", bd=0, padx=8, pady=6,
            font=("Segoe UI", 9), yscrollcommand=scroll.set,
        )
        self._transcript.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self._transcript.yview)
        self._transcript.tag_configure("player_header", foreground="#8ecae6", font=("Segoe UI", 8, "bold"))
        self._transcript.tag_configure("ai_header", foreground="#f4a261", font=("Segoe UI", 8, "bold"))
        self._transcript.tag_configure("player", foreground="#e6edf5")
        self._transcript.tag_configure("ai", foreground="#f5ebd6")
        self._transcript.tag_configure("gap", font=("Segoe UI", 4))

        win.bind("<Escape>", lambda _e: self.hide(return_focus=True))
        self.window = win
        return win

    def _handle_court_pick(self, _event: Any = None) -> None:
        key = self._label_to_key.get(self.court_var.get())
        if key:
            self._on_select_court(key)

    def _handle_return(self, event: Any) -> str | None:
        if getattr(event, "state", 0) & 0x0001:  # Shift+Enter -> newline
            return None
        self._handle_send()
        return "break"

    def _handle_send(self) -> None:
        if self._entry is None:
            return
        text = self._entry.get("1.0", "end-1c").strip()
        if not text:
            return
        sent = self._on_send(text)
        if sent is not False:
            self._entry.delete("1.0", "end")

    def show(self) -> None:
        win = self._ensure_window()
        if self._title_lbl is not None:
            self._title_lbl.configure(text=f"Diplomatic Court ({self._hotkey_label_fn()})")
        win.deiconify()
        win.lift()
        win.attributes("-topmost", True)
        win.update_idletasks()
        if sys.platform == "win32":
            try:
                hwnd = int(win.winfo_id())
                # For overrideredirect Toplevels, GetParent may be 0 and winfo_id() is the HWND itself.
                parent_hwnd = int(ctypes.windll.user32.GetParent(hwnd) or 0)
                bring_window_to_front(parent_hwnd or hwnd)
            except Exception:  # noqa: BLE001
                pass
        try:
            win.focus_force()
            if self._entry is not None:
                self._entry.focus_set()
        except tk.TclError:
            pass

    def hide(self, *, return_focus: bool = False) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.withdraw()
        if return_focus:
            focus_attila()

    def toggle(self) -> None:
        if self.is_visible:
            self.hide(return_focus=True)
        else:
            self.show()

    def sync(
        self,
        *,
        courts: list[tuple[str, str, int]],
        selected_key: str,
        messages: list[dict[str, Any]] | None,
        hint: str,
        can_send: bool,
    ) -> None:
        if self.window is None or not self.window.winfo_exists():
            return
        if self._title_lbl is not None:
            self._title_lbl.configure(text=f"Diplomatic Court ({self._hotkey_label_fn()})")
        self._label_to_key.clear()
        self._key_to_label.clear()
        labels: list[str] = []
        for key, name, unread in courts:
            label = f"{name} ({unread} new)" if unread > 0 else name
            self._label_to_key[label] = key
            self._key_to_label[key] = label
            labels.append(label)
        if self._court_combo is not None:
            self._court_combo.configure(values=tuple(labels))
            if selected_key in self._key_to_label:
                self.court_var.set(self._key_to_label[selected_key])
            elif labels:
                self.court_var.set(labels[0])
            else:
                self.court_var.set("")
        self.hint_var.set(hint)
        if self._send_btn is not None:
            self._send_btn.state(["!disabled"] if can_send else ["disabled"])
        if self._entry is not None:
            self._entry.configure(state="normal" if can_send else "disabled")
        if self._transcript is not None:
            self._transcript.configure(state="normal")
            self._transcript.delete("1.0", "end")
            if not messages:
                self._transcript.insert("end", "Messages with this court will appear here.")
            for msg in messages or []:
                from_court = msg.get("sender") == selected_key
                tag = "ai" if from_court else "player"
                who = "AI Court" if from_court else "You"
                when = f"  ·  Turn {msg['turn']}" if msg.get("turn") is not None else ""
                self._transcript.insert("end", f"{who}{when}\n", f"{tag}_header")
                self._transcript.insert("end", f"{msg['text']}\n", tag)
                self._transcript.insert("end", "\n", "gap")
            self._transcript.see("end")
            self._transcript.configure(state="disabled")

    def destroy(self) -> None:
        if self.window is not None and self.window.winfo_exists():
            try:
                self.window.destroy()
            except tk.TclError:
                pass
        self.window = None
