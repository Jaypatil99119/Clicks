"""Clicks: click a random point inside a chosen screen box when a Windows notification arrives."""
import ctypes
import html
import json
import os
import queue
import random
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from ctypes import wintypes
from pathlib import Path

DB_PATH = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Notifications/wpndatabase.db"

WM_HOTKEY = 0x0312
MOUSE_DOWN, MOUSE_UP = 0x0002, 0x0004
MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0002, 0x0004, 0x4000
VK_CONTROL, VK_LWIN, VK_LEFT, VK_RIGHT = 0x11, 0x5B, 0x25, 0x27
EXTENDED, KEYUP = 0x0001, 0x0002
SAVE_PATH = Path(os.environ.get("APPDATA", "")) / "Clicks/boxes.json"
EXPLORER = r"Software\Microsoft\Windows\CurrentVersion\Explorer"

user32 = None


def init_win32():
    global user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels on scaled screens
    except OSError:
        pass
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]


def random_point(box):
    x1, y1, x2, y2 = box
    return random.randint(x1, x2), random.randint(y1, y2)


def notification_text(payload):
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", "ignore")
    parts = re.findall(r"<text[^>]*>(.*?)</text>", payload or "", re.S)
    return html.unescape(" | ".join(parts))


def read_notifications(path, after_id):
    """Return [(id, text)] for toast notifications newer than after_id."""
    con = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        rows = con.execute(
            "SELECT Id, Payload FROM Notification WHERE Type='toast' AND Id>? ORDER BY Id",
            (after_id,),
        ).fetchall()
    finally:
        con.close()
    return [(i, notification_text(p)) for i, p in rows]


def desktop_index(ids, current):
    """Position of the current desktop in Windows' list of 16-byte desktop ids."""
    chunks = [ids[i:i + 16] for i in range(0, len(ids), 16)]
    return chunks.index(current)


def load_saved(path):
    """Return {"boxes": {name: [x1, y1, x2, y2, desktop]}, "last": name}."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        boxes = {str(n): [int(v) for v in b] for n, b in data["boxes"].items() if len(b) == 5}
        return {"boxes": boxes, "last": str(data.get("last", ""))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"boxes": {}, "last": ""}


def write_saved(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def describe(target):
    (x1, y1, x2, y2), desktop = target
    return f"top-left ({x1}, {y1}), bottom-right ({x2}, {y2}), desktop {desktop + 1}"


def on_primary(box, width, height):
    """True if the centre of the box is on the main screen, which starts at (0, 0)."""
    x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    return 0 <= x < width and 0 <= y < height


def fit(width, height, max_width, max_height):
    """Size of a width x height picture shrunk to fit, keeping its shape."""
    scale = min(max_width / width, max_height / height, 1)
    return max(int(width * scale), 1), max(int(height * scale), 1)


def to_screen(x, y, shown, screen):
    """Map a point on the preview picture to real screen coordinates."""
    left, top, right, bottom = screen
    sx = left + x * (right - left) // shown[0]
    sy = top + y * (bottom - top) // shown[1]
    return min(max(sx, left), right - 1), min(max(sy, top), bottom - 1)


def bgra_to_ppm(data, width, height):
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = data[2::4], data[1::4], data[0::4]
    return b"P6 %d %d 255\n" % (width, height) + bytes(rgb)


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def second_screen():
    """(left, top, right, bottom) of the first screen that is not the main one, or None."""
    found = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                   ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def visit(monitor, _dc, _rect, _data):
        info = MONITORINFO(ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(wintypes.HANDLE(monitor), ctypes.byref(info))
        if not info.dwFlags & 1:  # 1 marks the main screen
            r = info.rcMonitor
            found.append((r.left, r.top, r.right, r.bottom))
        return True

    user32.EnumDisplayMonitors(None, None, proc_type(visit), 0)
    return found[0] if found else None


def capture(screen, size):
    """Picture of one screen, shrunk to size, as PPM bytes."""
    gdi32 = ctypes.WinDLL("gdi32")
    handle = wintypes.HANDLE
    user32.GetDC.restype = handle
    user32.ReleaseDC.argtypes = [wintypes.HWND, handle]
    gdi32.CreateCompatibleDC.restype, gdi32.CreateCompatibleDC.argtypes = handle, [handle]
    gdi32.CreateCompatibleBitmap.restype = handle
    gdi32.CreateCompatibleBitmap.argtypes = [handle, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype, gdi32.SelectObject.argtypes = handle, [handle, handle]
    gdi32.SetStretchBltMode.argtypes = [handle, ctypes.c_int]
    gdi32.StretchBlt.argtypes = [handle, *[ctypes.c_int] * 4, handle, *[ctypes.c_int] * 4, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [handle, handle, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = [handle]

    (left, top, right, bottom), (width, height) = screen, size
    source = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(source)
    bitmap = gdi32.CreateCompatibleBitmap(source, width, height)
    previous = gdi32.SelectObject(memory, bitmap)
    try:
        gdi32.SetStretchBltMode(memory, 4)  # smooth shrinking
        gdi32.StretchBlt(memory, 0, 0, width, height, source, left, top,
                         right - left, bottom - top, 0x00CC0020 | 0x40000000)
        gdi32.SelectObject(memory, previous)
        # Negative height asks for the rows top-down.
        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
        pixels = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(header), 0)
        return bgra_to_ppm(pixels.raw, width, height)
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, source)


def move_window(hwnd, screen):
    """Put a window on the given screen and maximise it."""
    user32.ShowWindow(hwnd, 9)  # restore, so it can be moved
    user32.SetWindowPos(hwnd, None, screen[0] + 50, screen[1] + 50, 1000, 700, 0x0004)
    user32.ShowWindow(hwnd, 3)  # maximise


def window_on_main(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return on_primary((r.left, r.top, r.right, r.bottom),
                      user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))


def read_value(key, name):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def current_desktop():
    """0 for the leftmost virtual desktop, 1 for the next one, and so on."""
    ids = read_value(EXPLORER + r"\VirtualDesktops", "VirtualDesktopIDs")
    if not ids or len(ids) <= 16:
        return 0  # only one desktop
    current = read_value(EXPLORER + r"\VirtualDesktops", "CurrentVirtualDesktop")
    if not current:  # Windows 10 keeps it per session
        session = wintypes.DWORD()
        ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
        current = read_value(rf"{EXPLORER}\SessionInfo\{session.value}\VirtualDesktops",
                             "CurrentVirtualDesktop")
    try:
        return desktop_index(ids, current)
    except ValueError:
        raise RuntimeError("Cannot tell which virtual desktop is showing.")


def switch_desktop(wanted):
    """Press Ctrl+Win+Left/Right until the wanted desktop is showing."""
    steps = wanted - current_desktop()
    if not steps:
        return
    arrow = VK_RIGHT if steps > 0 else VK_LEFT
    for _ in range(abs(steps)):
        keys = ((VK_CONTROL, 0), (VK_LWIN, EXTENDED), (arrow, EXTENDED))
        for key, flags in keys:
            user32.keybd_event(key, 0, flags, 0)
        for key, flags in reversed(keys):
            user32.keybd_event(key, 0, flags | KEYUP, 0)
        time.sleep(0.35)
    for _ in range(20):
        if current_desktop() == wanted:
            time.sleep(0.3)  # let the animation finish
            return
        time.sleep(0.1)
    raise RuntimeError("Could not switch desktop, so nothing was clicked.")


def click_off_screen(box):
    """Click on a screen you are not looking at, then give the mouse and focus back."""
    x, y = random_point(box)
    if not user32.MonitorFromPoint(wintypes.POINT(x, y), 0):
        raise RuntimeError("That box is not on any screen. Is the virtual screen on?")
    while any(user32.GetAsyncKeyState(button) & 0x8000 for button in (1, 2)):
        time.sleep(0.05)  # do not break a click or drag that is in progress
    previous = user32.GetForegroundWindow()
    cursor = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    try:
        user32.SetCursorPos(x, y)
        # Hold the pointer there so moving the mouse cannot drag it away mid-click.
        user32.ClipCursor(ctypes.byref(wintypes.RECT(x, y, x + 1, y + 1)))
        time.sleep(random.uniform(0.02, 0.04))
        user32.mouse_event(MOUSE_DOWN, 0, 0, 0, 0)
        time.sleep(random.uniform(0.04, 0.08))
        user32.mouse_event(MOUSE_UP, 0, 0, 0, 0)
        time.sleep(0.03)
    finally:
        user32.ClipCursor(None)
        user32.SetCursorPos(cursor.x, cursor.y)
        if previous:
            user32.SetForegroundWindow(previous)
            if user32.GetForegroundWindow() != previous:
                user32.SwitchToThisWindow(previous, True)
    return f"Clicked at ({x}, {y}) on the second screen."


def click_box(box, desktop):
    """Click a random point of a screen box, switching desktop only if it is on the main screen."""
    if not on_primary(box, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)):
        return click_off_screen(box)
    home = current_desktop()
    cursor = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    try:
        switch_desktop(desktop)
        x, y = random_point(box)
        user32.SetCursorPos(x, y)
        time.sleep(random.uniform(0.05, 0.15))
        user32.mouse_event(MOUSE_DOWN, 0, 0, 0, 0)
        time.sleep(random.uniform(0.05, 0.12))
        user32.mouse_event(MOUSE_UP, 0, 0, 0, 0)
        time.sleep(0.2)
        return f"Clicked at ({x}, {y})."
    finally:
        switch_desktop(home)
        user32.SetCursorPos(cursor.x, cursor.y)


def hotkey_thread(events):
    mods = MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
    for ident, key, name in ((1, "S", "select"), (2, "P", "pause"), (3, "H", "swap")):
        if not user32.RegisterHotKey(None, ident, mods, ord(key)):
            events.put(("log", f"Hotkey Ctrl+Shift+{key} is taken by another program."))
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY:
            events.put(({1: "select", 2: "pause", 3: "swap"}[msg.wParam], None))


class App:
    def __init__(self, root):
        self.root = root
        self.target = None
        self.running = False
        self.last_id = 0
        self.overlay = None
        self.preview = None
        self.sent = None
        self.viewer = None
        self.events = queue.Queue()
        self.jobs = queue.Queue()
        self.db_error = ""

        root.title("Clicks")
        root.geometry("460x620")
        tk.Label(root, text="To select the box: press the button below, then go to your task.\n"
                            "When the screen dims, click its top-left and bottom-right corners.").pack(pady=8)
        tk.Button(root, text="Select box (in 5 s)", width=24,
                  command=lambda: root.after(5000, self.select)).pack(pady=(0, 8))

        virtual = tk.LabelFrame(root, text="Virtual screen (no desktop switching)")
        virtual.pack(fill="x", padx=8, pady=(0, 8))
        tk.Button(virtual, text="Live view (see and click the virtual screen)",
                  command=self.live_view).pack(side="bottom", fill="x", padx=4, pady=(0, 4))
        tk.Label(virtual, text="Ctrl+Shift+H moves the window here and back").pack(side="bottom")
        tk.Button(virtual, text="Send window (in 5 s)",
                  command=lambda: root.after(5000, self.send_window)).pack(side="left", padx=4, pady=4)
        tk.Button(virtual, text="Select box on it",
                  command=self.select_virtual).pack(side="left", padx=4)
        tk.Button(virtual, text="Bring window back",
                  command=self.bring_back).pack(side="left", padx=4)

        saved = tk.Frame(root)
        saved.pack(pady=(0, 8))
        tk.Label(saved, text="Saved box").pack(side="left")
        self.name = tk.StringVar()
        self.names = ttk.Combobox(saved, textvariable=self.name, width=18)
        self.names.pack(side="left", padx=6)
        self.names.bind("<<ComboboxSelected>>", lambda _: self.load_box())
        tk.Button(saved, text="Save", command=self.save_box).pack(side="left", padx=2)
        tk.Button(saved, text="Delete", command=self.delete_box).pack(side="left", padx=2)

        form = tk.Frame(root)
        form.pack()
        self.keyword = tk.StringVar()
        self.min_delay = tk.StringVar(value="1.0")
        self.max_delay = tk.StringVar(value="3.0")
        for row, (label, var) in enumerate((
                ("Notification must contain", self.keyword),
                ("Shortest delay (seconds)", self.min_delay),
                ("Longest delay (seconds)", self.max_delay))):
            tk.Label(form, text=label, anchor="w").grid(row=row, column=0, sticky="w")
            tk.Entry(form, textvariable=var, width=18).grid(row=row, column=1, padx=6, pady=2)

        buttons = tk.Frame(root)
        buttons.pack(pady=6)
        self.start_button = tk.Button(buttons, text="Start", width=12, command=self.toggle)
        self.start_button.pack(side="left", padx=4)
        tk.Button(buttons, text="Test in 5 s", width=12,
                  command=lambda: root.after(5000, self.queue_click)).pack(side="left", padx=4)

        self.log_box = tk.Text(root, height=8, state="disabled")
        self.log_box.pack(fill="both", expand=True, padx=8, pady=8)

        self.saved = load_saved(SAVE_PATH)
        self.names.config(values=sorted(self.saved["boxes"]))
        if self.saved["last"] in self.saved["boxes"]:
            self.name.set(self.saved["last"])
            self.load_box()

        threading.Thread(target=hotkey_thread, args=(self.events,), daemon=True).start()
        threading.Thread(target=self.worker, daemon=True).start()
        self.tick()

    def log(self, message):
        self.log_box.config(state="normal")
        self.log_box.insert("end", time.strftime("%H:%M:%S ") + message + "\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def save_box(self):
        name = self.name.get().strip()
        if not self.target:
            return self.log("Select a box first.")
        if not name:
            return self.log("Type a name for the box, then press Save.")
        box, desktop = self.target
        self.saved["boxes"][name] = [*box, desktop]
        self.store(name, f"Saved '{name}': {describe(self.target)}.")

    def load_box(self):
        name = self.name.get()
        if name not in self.saved["boxes"]:
            return
        *box, desktop = self.saved["boxes"][name]
        self.target = (tuple(box), desktop)
        self.store(name, f"Loaded '{name}': {describe(self.target)}.")

    def delete_box(self):
        name = self.name.get().strip()
        if self.saved["boxes"].pop(name, None) is None:
            return self.log("Pick a saved box to delete.")
        self.name.set("")
        self.store("", f"Deleted '{name}'.")

    def store(self, last, message):
        self.saved["last"] = last
        self.names.config(values=sorted(self.saved["boxes"]))
        try:
            write_saved(SAVE_PATH, self.saved)
        except OSError as error:
            return self.log(f"Could not write the saved boxes: {error}")
        self.log(message)

    def toggle(self):
        if self.running:
            self.running = False
            self.start_button.config(text="Start")
            self.log("Stopped.")
            return
        if not self.target:
            return self.log("Select a box first.")
        if not self.keyword.get().strip():
            return self.log("Type a word that appears in the task notification.")
        try:
            rows = read_notifications(DB_PATH, 0)
        except (sqlite3.Error, OSError) as error:
            return self.log(f"Cannot read Windows notifications: {error}")
        self.last_id = rows[-1][0] if rows else 0
        self.running = True
        self.start_button.config(text="Stop")
        self.log("Watching for notifications.")

    def queue_click(self):
        if not self.target:
            return self.log("Select a box first.")
        try:
            low, high = sorted((float(self.min_delay.get()), float(self.max_delay.get())))
        except ValueError:
            return self.log("Delays must be numbers.")
        away = not on_primary(self.target[0], user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        if away and self.sent and user32.IsWindow(self.sent) and window_on_main(self.sent):
            return self.log("Skipped: the task window is on your screen. Press Ctrl+Shift+H.")
        self.jobs.put((self.target, max(low, 0), max(high, 0)))

    def worker(self):
        while True:
            (box, desktop), low, high = self.jobs.get()
            try:
                time.sleep(random.uniform(low, high))
                self.events.put(("log", click_box(box, desktop)))
            except Exception as error:  # keep the worker alive and show the reason
                self.events.put(("log", str(error)))

    def select(self):
        if self.overlay:
            return
        if self.running:
            self.toggle()
        left, top, width, height = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        self.overlay = win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.geometry(f"{width}x{height}+{left}+{top}")
        win.attributes("-alpha", 0.3)
        win.attributes("-topmost", True)
        canvas = tk.Canvas(win, bg="black", cursor="crosshair", highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        corners = []
        # Centre of the main screen, in the overlay's own coordinates.
        middle = user32.GetSystemMetrics(0) // 2 - left
        prompt = canvas.create_text(middle, 60 - top, fill="white", font=("Segoe UI", 24, "bold"),
                                    text="Click the TOP-LEFT corner (Esc cancels)")
        outline = canvas.create_rectangle(0, 0, 0, 0, outline="red", width=3, state="hidden")

        def close():
            win.destroy()
            self.overlay = None

        def finish():
            (ax, ay), (bx, by) = corners
            try:
                box = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
                self.target = (box, current_desktop())
                self.name.set("")
                self.log(f"Box selected: {describe(self.target)}.")
                self.log("To keep it, type a name next to 'Saved box' and press Save.")
            except RuntimeError as error:
                self.log(str(error))

        def move(event):
            if corners:
                ax, ay = corners[0]
                canvas.coords(outline, ax - left, ay - top, event.x, event.y)

        def click(event):
            corners.append((event.x_root, event.y_root))
            if len(corners) == 1:
                canvas.itemconfig(outline, state="normal")
                canvas.coords(outline, event.x, event.y, event.x, event.y)
                canvas.itemconfig(prompt, text="Now click the BOTTOM-RIGHT corner")
            else:
                close()
                self.root.after(250, finish)  # let the overlay disappear first

        canvas.bind("<Button-1>", click)
        canvas.bind("<Motion>", move)
        win.bind("<Escape>", lambda _: close())
        win.focus_force()

    def send_window(self):
        screen = second_screen()
        if not screen:
            return self.log("No second screen found. Install the driver and choose 'Extend'.")
        hwnd = user32.GetForegroundWindow()
        if not hwnd or self.root.focus_displayof():
            return self.log("Click your task window during the 5 seconds.")
        self.sent = hwnd
        move_window(hwnd, screen)
        self.log("Window sent. Now press 'Select box on it'.")

    def bring_back(self):
        if not self.sent:
            return self.log("Nothing sent yet. Use Win+Shift+Arrow on the window instead.")
        move_window(self.sent, (0, 0))
        user32.SetForegroundWindow(self.sent)
        self.log("Window brought back.")

    def swap_window(self):
        screen = second_screen()
        if not screen:
            return self.log("No second screen found.")
        if not self.sent or not user32.IsWindow(self.sent):
            self.sent = user32.GetForegroundWindow()
        if not self.sent:
            return
        if window_on_main(self.sent):
            move_window(self.sent, screen)
            self.log("Window sent to the virtual screen.")
        else:
            self.bring_back()

    def live_view(self):
        if self.viewer:
            return self.viewer.lift()
        screen = second_screen()
        if not screen:
            return self.log("No second screen found. Install the driver and choose 'Extend'.")
        main_width, main_height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        shown = fit(screen[2] - screen[0], screen[3] - screen[1],
                    main_width * 2 // 5, main_height * 2 // 5)
        self.viewer = win = tk.Toplevel(self.root)
        win.title("Live view - click to interact")
        win.geometry(f"+{main_width - shown[0] - 20}+{main_height - shown[1] - 100}")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        canvas = tk.Canvas(win, width=shown[0], height=shown[1], highlightthickness=0)
        canvas.pack()
        picture = canvas.create_image(0, 0, anchor="nw")

        def close():
            win.destroy()
            self.viewer = None

        def refresh():
            if self.viewer is not win:
                return
            current = second_screen()
            if current != screen:
                return close()
            canvas.picture = tk.PhotoImage(data=capture(screen, shown), format="PPM")
            canvas.itemconfig(picture, image=canvas.picture)
            win.after(500, refresh)

        def click(event):
            x, y = to_screen(event.x, event.y, shown, screen)
            self.jobs.put((((x, y, x, y), 0), 0, 0))  # exactly there, no delay

        canvas.bind("<ButtonRelease-1>", click)
        win.protocol("WM_DELETE_WINDOW", close)
        refresh()

    def select_virtual(self):
        if self.preview:
            return self.preview.lift()
        screen = second_screen()
        if not screen:
            return self.log("No second screen found. Install the driver and choose 'Extend'.")
        if self.running:
            self.toggle()
        shown = fit(screen[2] - screen[0], screen[3] - screen[1],
                    user32.GetSystemMetrics(0) * 8 // 10, user32.GetSystemMetrics(1) * 7 // 10)
        self.preview = win = tk.Toplevel(self.root)
        win.title("Virtual screen")
        win.geometry("+40+40")
        prompt = tk.Label(win, text="Click the TOP-LEFT corner", font=("Segoe UI", 14, "bold"))
        prompt.pack()
        canvas = tk.Canvas(win, width=shown[0], height=shown[1], cursor="crosshair",
                           highlightthickness=0)
        canvas.pack()
        picture = canvas.create_image(0, 0, anchor="nw")
        outline = canvas.create_rectangle(0, 0, 0, 0, outline="red", width=2, state="hidden")
        corners = []

        def close():
            win.destroy()
            self.preview = None

        def refresh():
            if self.preview is not win:
                return
            canvas.picture = tk.PhotoImage(data=capture(screen, shown), format="PPM")
            canvas.itemconfig(picture, image=canvas.picture)
            win.after(700, refresh)

        def move(event):
            if corners:
                canvas.coords(outline, *corners[0], event.x, event.y)

        def click(event):
            corners.append((event.x, event.y))
            if len(corners) == 1:
                canvas.coords(outline, event.x, event.y, event.x, event.y)
                canvas.itemconfig(outline, state="normal")
                prompt.config(text="Now click the BOTTOM-RIGHT corner")
                return
            (ax, ay), (bx, by) = (to_screen(x, y, shown, screen) for x, y in corners)
            close()
            self.target = ((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)), current_desktop())
            self.name.set("")
            self.log(f"Box selected on second screen: {describe(self.target)}.")
            self.log("To keep it, type a name next to 'Saved box' and press Save.")

        canvas.bind("<Button-1>", click)
        canvas.bind("<Motion>", move)
        win.bind("<Escape>", lambda _: close())
        win.protocol("WM_DELETE_WINDOW", close)
        refresh()

    def tick(self):
        while not self.events.empty():
            kind, data = self.events.get()
            if kind == "log":
                self.log(data)
            elif kind == "select":
                self.select()
            elif kind == "swap":
                self.swap_window()
            elif kind == "pause" and (self.running or self.target):
                self.toggle()
        if self.running:
            self.poll()
        self.root.after(500, self.tick)

    def poll(self):
        try:
            rows = read_notifications(DB_PATH, self.last_id)
            self.db_error = ""
        except (sqlite3.Error, OSError) as error:
            if str(error) != self.db_error:
                self.db_error = str(error)
                self.log(f"Cannot read notifications: {error}")
            return
        word = self.keyword.get().strip().lower()
        for ident, text in rows:
            self.last_id = ident
            if word and word in text.lower():
                self.log(f"Notification: {text[:80]}")
                self.queue_click()


def main():
    if sys.platform != "win32":
        sys.exit("Clicks runs on Windows only.")
    init_win32()
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
