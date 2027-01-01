"""Clicks: click a random point inside a chosen box when a Windows notification arrives."""
import ctypes
import html
import os
import queue
import random
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

DB_PATH = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Notifications/wpndatabase.db"

WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_HOTKEY = 0x0200, 0x0201, 0x0202, 0x0312
MOUSE_DOWN, MOUSE_UP = 0x0002, 0x0004
MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0002, 0x0004, 0x4000
GA_ROOT, SW_RESTORE, VK_MENU, KEYUP = 2, 9, 0x12, 0x0002

user32 = None


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def init_win32():
    global user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels on scaled screens
    except OSError:
        pass
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    H, P = wintypes.HWND, ctypes.POINTER(wintypes.POINT)
    signatures = {
        "WindowFromPoint": (H, [wintypes.POINT]),
        "GetAncestor": (H, [H, wintypes.UINT]),
        "GetForegroundWindow": (H, []),
        "SetForegroundWindow": (wintypes.BOOL, [H]),
        "SwitchToThisWindow": (None, [H, wintypes.BOOL]),
        "IsWindow": (wintypes.BOOL, [H]),
        "IsIconic": (wintypes.BOOL, [H]),
        "ShowWindow": (wintypes.BOOL, [H, ctypes.c_int]),
        "ScreenToClient": (wintypes.BOOL, [H, P]),
        "ClientToScreen": (wintypes.BOOL, [H, P]),
        "PostMessageW": (wintypes.BOOL, [H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        "GetCursorPos": (wintypes.BOOL, [P]),
        "SetCursorPos": (wintypes.BOOL, [ctypes.c_int, ctypes.c_int]),
    }
    for name, (restype, argtypes) in signatures.items():
        fn = getattr(user32, name)
        fn.restype, fn.argtypes = restype, argtypes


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


def idle_seconds():
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    user32.GetLastInputInfo(ctypes.byref(info))
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


class Target:
    """The chosen box, stored relative to its window so it survives the window moving."""

    def __init__(self, x1, y1, x2, y2):
        centre = wintypes.POINT((x1 + x2) // 2, (y1 + y2) // 2)
        self.hwnd = user32.WindowFromPoint(centre)
        if not self.hwnd:
            raise RuntimeError("No window found under the box.")
        self.root = user32.GetAncestor(self.hwnd, GA_ROOT)
        a, b = wintypes.POINT(x1, y1), wintypes.POINT(x2, y2)
        user32.ScreenToClient(self.hwnd, ctypes.byref(a))
        user32.ScreenToClient(self.hwnd, ctypes.byref(b))
        self.box = (a.x, a.y, b.x, b.y)

    def check(self):
        if not user32.IsWindow(self.hwnd):
            raise RuntimeError("The target window is gone. Select the box again.")

    def background_click(self):
        """Send the click to the window without moving the mouse or switching desktop."""
        self.check()
        x, y = random_point(self.box)
        pos = (y & 0xFFFF) << 16 | (x & 0xFFFF)
        user32.PostMessageW(self.hwnd, WM_MOUSEMOVE, 0, pos)
        user32.PostMessageW(self.hwnd, WM_LBUTTONDOWN, 1, pos)
        time.sleep(random.uniform(0.05, 0.12))
        user32.PostMessageW(self.hwnd, WM_LBUTTONUP, 0, pos)
        return f"Sent background click at ({x}, {y}). Check that it registered."

    def switch_click(self):
        """Jump to the window, click for real, then jump back."""
        self.check()
        previous = user32.GetForegroundWindow()
        cursor = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(cursor))
        try:
            if user32.IsIconic(self.root):
                user32.ShowWindow(self.root, SW_RESTORE)
            focus(self.root)
            time.sleep(0.6)  # desktop switch animation
            x, y = random_point(self.box)
            point = wintypes.POINT(x, y)
            user32.ClientToScreen(self.hwnd, ctypes.byref(point))
            under = user32.WindowFromPoint(point)
            if user32.GetForegroundWindow() != self.root or user32.GetAncestor(under, GA_ROOT) != self.root:
                raise RuntimeError("Could not bring the target to the front, so nothing was clicked.")
            user32.SetCursorPos(point.x, point.y)
            time.sleep(random.uniform(0.05, 0.15))
            user32.mouse_event(MOUSE_DOWN, 0, 0, 0, 0)
            time.sleep(random.uniform(0.05, 0.12))
            user32.mouse_event(MOUSE_UP, 0, 0, 0, 0)
            time.sleep(0.2)
            return f"Clicked at screen ({point.x}, {point.y})."
        finally:
            user32.SetCursorPos(cursor.x, cursor.y)
            if previous and previous != self.root:
                focus(previous)


def focus(hwnd):
    # A tap of Alt lets a background program change the foreground window.
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYUP, 0)
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() != hwnd:
        user32.SwitchToThisWindow(hwnd, True)


def hotkey_thread(events):
    mods = MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
    for ident, key, name in ((1, "S", "select"), (2, "P", "pause")):
        if not user32.RegisterHotKey(None, ident, mods, ord(key)):
            events.put(("log", f"Hotkey Ctrl+Shift+{key} is taken by another program."))
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY:
            events.put(("select" if msg.wParam == 1 else "pause", None))


class App:
    def __init__(self, root):
        self.root = root
        self.target = None
        self.running = False
        self.last_id = 0
        self.overlay = None
        self.events = queue.Queue()
        self.jobs = queue.Queue()
        self.db_error = ""

        root.title("Clicks")
        root.geometry("460x420")
        tk.Label(root, text="Go to the desktop with your task, then press Ctrl+Shift+S\n"
                            "and click the top-left, then the bottom-right corner.").pack(pady=8)

        form = tk.Frame(root)
        form.pack()
        self.keyword = tk.StringVar()
        self.min_delay = tk.StringVar(value="1.0")
        self.max_delay = tk.StringVar(value="3.0")
        self.idle = tk.StringVar(value="1.0")
        for row, (label, var) in enumerate((
                ("Notification must contain", self.keyword),
                ("Shortest delay (seconds)", self.min_delay),
                ("Longest delay (seconds)", self.max_delay),
                ("Wait until I'm idle for (seconds)", self.idle))):
            tk.Label(form, text=label, anchor="w").grid(row=row, column=0, sticky="w")
            tk.Entry(form, textvariable=var, width=18).grid(row=row, column=1, padx=6, pady=2)

        self.mode = tk.StringVar(value="switch")
        tk.Radiobutton(root, text="Switch to the task, click, switch back", variable=self.mode,
                       value="switch").pack(anchor="w", padx=20)
        tk.Radiobutton(root, text="Background click, no switching (try Test first)", variable=self.mode,
                       value="background").pack(anchor="w", padx=20)

        buttons = tk.Frame(root)
        buttons.pack(pady=6)
        self.start_button = tk.Button(buttons, text="Start", width=12, command=self.toggle)
        self.start_button.pack(side="left", padx=4)
        tk.Button(buttons, text="Test in 5 s", width=12,
                  command=lambda: root.after(5000, self.queue_click)).pack(side="left", padx=4)

        self.log_box = tk.Text(root, height=8, state="disabled")
        self.log_box.pack(fill="both", expand=True, padx=8, pady=8)

        threading.Thread(target=hotkey_thread, args=(self.events,), daemon=True).start()
        threading.Thread(target=self.worker, daemon=True).start()
        self.tick()

    def log(self, message):
        self.log_box.config(state="normal")
        self.log_box.insert("end", time.strftime("%H:%M:%S ") + message + "\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def toggle(self):
        if self.running:
            self.running = False
            self.start_button.config(text="Start")
            self.log("Stopped.")
            return
        if not self.target:
            return self.log("Select a box first (Ctrl+Shift+S).")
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

    def settings(self):
        low, high, idle = (float(v.get()) for v in (self.min_delay, self.max_delay, self.idle))
        return min(low, high), max(low, high), idle, self.mode.get()

    def queue_click(self):
        if not self.target:
            return self.log("Select a box first (Ctrl+Shift+S).")
        try:
            self.jobs.put((self.target, *self.settings()))
        except ValueError:
            self.log("Delays and idle time must be numbers.")

    def worker(self):
        while True:
            target, low, high, idle, mode = self.jobs.get()
            try:
                time.sleep(random.uniform(low, high))
                if mode == "switch":
                    while idle_seconds() < idle:
                        time.sleep(0.2)
                    result = target.switch_click()
                else:
                    result = target.background_click()
                self.events.put(("log", result))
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

        def close():
            win.destroy()
            self.overlay = None

        def finish():
            (ax, ay), (bx, by) = corners
            try:
                self.target = Target(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
                self.log(f"Box saved: {abs(bx - ax)} x {abs(by - ay)} pixels. Press Start.")
            except RuntimeError as error:
                self.log(str(error))

        def click(event):
            corners.append((event.x_root, event.y_root))
            if len(corners) == 1:
                x, y = event.x, event.y
                canvas.create_oval(x - 5, y - 5, x + 5, y + 5, fill="red")
            else:
                close()
                self.root.after(250, finish)  # let the overlay disappear first

        canvas.bind("<Button-1>", click)
        win.bind("<Escape>", lambda _: close())
        win.focus_force()

    def tick(self):
        while not self.events.empty():
            kind, data = self.events.get()
            if kind == "log":
                self.log(data)
            elif kind == "select":
                self.select()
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
