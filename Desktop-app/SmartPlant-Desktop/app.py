"""
app.py
------
Smart Plant desktop dashboard.

Built on Tkinter, which ships with Python itself. There is no browser engine
and no extra UI dependency, so the only thing to install is pyserial.

    python app.py            connect to the ESP32 (USB or Bluetooth COM port)
    python app.py --mock     simulated readings, no hardware needed
"""

import argparse
import csv
import math
import os
import queue
import sys
import tkinter as tk
from tkinter import ttk
from datetime import datetime

from serial_worker import SerialWorker, available_ports
from mock_source import MockWorker

# ---------------------------------------------------------------- constants

# Thresholds mirror the sketch, so the window never disagrees with the LCD.
TEMP_HOT = 30.0
TEMP_COLD = 15.0
LIGHT_LOW = 50
SOIL_DRY = 30

LOG_FILE = "log.csv"
HISTORY = 80          # readings kept for the chart
FPS_MS = 40           # animation tick

# greenhouse-after-dark palette
GROUND = "#0E1A17"
PANEL = "#16261F"
PANEL_HI = "#1C332B"
LINE = "#25403A"
BONE = "#EAE6DA"
MUTED = "#7E958C"
MOSS = "#6FBF8E"
LAMP = "#E8A33D"
THIRST = "#5FA8D3"
ALARM = "#E2705B"
SOILCOL = "#3E2A1E"
POT = "#8C543B"
POT_DARK = "#7C4A34"

F_DISPLAY = ("Georgia", 30)
F_TITLE = ("Georgia", 15, "bold")
F_BODY = ("Segoe UI", 10)
F_SMALL = ("Segoe UI", 9)
F_LABEL = ("Segoe UI", 8)
F_NUM = ("Consolas", 20, "bold")


def lerp(a, b, t):
    return a + (b - a) * t


# ---------------------------------------------------------------- gauge


class Gauge(tk.Frame):
    """A semicircular dial with a number in the middle."""

    def __init__(self, parent, title, unit, lo, hi):
        super().__init__(parent, bg=PANEL, highlightbackground=LINE,
                         highlightthickness=1)
        self.lo, self.hi = lo, hi
        self.value = 0.0          # animated
        self.target = 0.0
        self.valid = False
        self.color = MOSS

        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x", padx=14, pady=(11, 0))
        tk.Label(head, text=title.upper(), font=F_LABEL, fg=MUTED,
                 bg=PANEL).pack(side="left")
        self.note = tk.Label(head, text="--", font=F_SMALL, fg=MUTED, bg=PANEL)
        self.note.pack(side="right")

        self.cv = tk.Canvas(self, height=118, bg=PANEL, highlightthickness=0)
        self.cv.pack(fill="x", padx=14, pady=(6, 12))
        self.unit = unit
        self.raw = 0.0
        self.cv.bind("<Configure>", lambda e: self.redraw())

    def set(self, value, note, color, valid=True):
        self.valid = valid
        self.target = 0.0 if not valid else max(
            0.0, min(1.0, (value - self.lo) / (self.hi - self.lo)))
        self.raw = value
        self.color = color
        self.note.config(text=note, fg=color if color != MOSS else MUTED)

    def tick(self):
        if abs(self.target - self.value) > 0.001:
            self.value = lerp(self.value, self.target, 0.18)
            self.redraw()

    def redraw(self):
        c = self.cv
        c.delete("all")
        w = c.winfo_width() or 200
        h = 118
        # radius has to fit the width AND leave room for the number below it
        r = max(30, min((w - 26) / 2, h - 44))
        cx, cy = w / 2, 12 + r
        box = (cx - r, cy - r, cx + r, cy + r)

        c.create_arc(box, start=180, extent=-180, style="arc",
                     outline=PANEL_HI, width=11)
        if self.value > 0.004:
            c.create_arc(box, start=180, extent=-180 * self.value, style="arc",
                         outline=self.color, width=11)

        if self.valid:
            txt = f"{self.raw:.1f}" if self.unit == "\u00b0C" else f"{round(self.raw)}"
        else:
            txt = "--"
        c.create_text(cx, cy - 16, text=txt, font=F_NUM, fill=BONE)
        c.create_text(cx, cy + 6, text=self.unit, font=F_SMALL, fill=MUTED)


# ---------------------------------------------------------------- plant


class Plant(tk.Canvas):
    """The plant character. Leaves droop when dry and pale when hot."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=PANEL, highlightthickness=0, **kw)
        self.droop = 0.0          # animated 0..1
        self.droop_t = 0.0
        self.leafcol = MOSS
        self.soil = 0.6
        self.glow = 0.0

    def set_state(self, soil_pct, hot, dark):
        self.droop_t = 1.0 if soil_pct < SOIL_DRY else 0.0
        self.soil = max(0.0, min(1.0, soil_pct / 100.0))
        self.leafcol = "#C9A45C" if hot else ("#8FA36B" if soil_pct < SOIL_DRY else MOSS)
        self.glow = 0.0 if dark else 1.0

    def tick(self):
        if abs(self.droop_t - self.droop) > 0.004:
            self.droop = lerp(self.droop, self.droop_t, 0.12)
        self.redraw()

    @staticmethod
    def _leaf(cx, cy, angle_deg, length, width, steps=11):
        """Polygon points for one leaf growing out of (cx, cy)."""
        a = math.radians(angle_deg)
        dx, dy = math.cos(a), -math.sin(a)
        nx, ny = -dy, dx
        top, bot = [], []
        for i in range(steps + 1):
            t = i / steps
            wd = width * math.sin(math.pi * t)
            bx, by = cx + dx * length * t, cy + dy * length * t
            top += [bx + nx * wd, by + ny * wd]
            bot = [bx - nx * wd, by - ny * wd] + bot
        return top + bot

    def redraw(self):
        self.delete("all")
        w = self.winfo_width() or 210
        h = self.winfo_height() or 250
        cx = w / 2
        base = h - 42          # top of the pot

        # soft lamp glow when the plant has enough light
        if self.glow > 0.02:
            for r, shade in ((70, "#1A2C22"), (54, "#1E3123"), (38, "#233724")):
                self.create_oval(cx - r, base - 112 - r * .62, cx + r,
                                 base - 112 + r * .62, fill=shade, outline="")

        # stem
        self.create_line(cx, base, cx, base - 108, fill=MOSS, width=4,
                         capstyle="round")

        d = self.droop
        # (angle when healthy, length, width, y offset up the stem)
        leaves = [
            (152, 62, 15, 52),
            (28, 58, 14, 70),
            (160, 50, 12, 84),
            (20, 46, 11, 98),
        ]
        for i, (ang, ln, wd, up) in enumerate(leaves):
            # drooping pulls every leaf toward the horizon
            drop = -34 * d if ang < 90 else 34 * d
            pts = self._leaf(cx, base - up, ang + drop, ln, wd)
            self.create_polygon(pts, fill=self.leafcol, outline="", smooth=True)

        # pot
        self.create_polygon(cx - 40, base, cx + 40, base,
                            cx + 31, base + 38, cx - 31, base + 38,
                            fill=POT_DARK, outline="")
        self.create_rectangle(cx - 44, base - 9, cx + 44, base + 2,
                              fill=POT, outline="")
        # soil level inside the rim
        sh = 3 + self.soil * 26
        self.create_rectangle(cx - 38, base + 34 - sh, cx + 38, base + 34,
                              fill=SOILCOL, outline="")


# ---------------------------------------------------------------- chart


class Chart(tk.Canvas):
    """Scrolling line chart of temperature, humidity and soil."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=PANEL, highlightthickness=0, **kw)
        self.data = []
        self.bind("<Configure>", lambda e: self.redraw())

    def push(self, r):
        self.data.append(r)
        if len(self.data) > HISTORY:
            self.data.pop(0)
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = self.winfo_width() or 600
        h = self.winfo_height() or 200
        l, r, t, b = 40, 14, 14, 26
        x0, x1, y0, y1 = l, w - r, t, h - b

        def py(v):
            v = max(0.0, min(100.0, v))
            return y1 - (v / 100.0) * (y1 - y0)

        for tick in (0, 25, 50, 75, 100):
            y = py(tick)
            self.create_line(x0, y, x1, y, fill=LINE)
            self.create_text(x0 - 8, y, text=str(tick), anchor="e",
                             font=("Consolas", 8), fill=MUTED)

        # the 30 C line, so the fan's behaviour is readable
        yh = py(TEMP_HOT)
        self.create_line(x0, yh, x1, yh, fill=LAMP, dash=(4, 4))
        self.create_text(x1 - 4, yh - 9, text="fan on above 30\u00b0C", anchor="e",
                         font=F_LABEL, fill=LAMP)

        n = len(self.data)
        if n < 2:
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2,
                             text="Waiting for readings\u2026",
                             font=F_BODY, fill=MUTED)
            return

        def px(i):
            return x0 + (i / (n - 1)) * (x1 - x0)

        for key, col in (("temp", LAMP), ("hum", THIRST), ("soil", MOSS)):
            pts = []
            for i, d in enumerate(self.data):
                v = d.get(key)
                if v is None or v <= -99 or v < 0:
                    continue
                pts += [px(i), py(v)]
            if len(pts) >= 4:
                self.create_line(pts, fill=col, width=2, smooth=True,
                                 capstyle="round")
                self.create_oval(pts[-2] - 3, pts[-1] - 3, pts[-2] + 3,
                                 pts[-1] + 3, fill=col, outline="")

        self.create_text(x0, y1 + 12, text=f"{n} readings", anchor="w",
                         font=F_LABEL, fill=MUTED)


# ---------------------------------------------------------------- app


class App(tk.Tk):
    def __init__(self, mock=False):
        super().__init__()
        self.mock = mock
        self.worker = None
        self.logging = False
        self.title("Smart Plant  \u00b7  live monitor")
        self.geometry("1120x760")
        self.minsize(940, 660)
        self.configure(bg=GROUND)

        self._build_header()
        self._build_stage()
        self._build_gauges()
        self._build_chart()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.refresh_ports()
        self.after(120, self.pump)
        self.after(FPS_MS, self.animate)

        if self.mock:
            self.after(400, lambda: self.connect(force="MOCK"))

    # ---------------- layout ----------------

    def _build_header(self):
        bar = tk.Frame(self, bg=GROUND)
        bar.pack(fill="x", padx=18, pady=(14, 8))

        tk.Label(bar, text="\u2698", font=("Segoe UI", 15), fg=MOSS,
                 bg=GROUND).pack(side="left")
        tk.Label(bar, text="  Smart Plant", font=F_TITLE, fg=BONE,
                 bg=GROUND).pack(side="left")

        right = tk.Frame(bar, bg=GROUND)
        right.pack(side="right")

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("P.TCombobox", fieldbackground=PANEL, background=PANEL,
                        foreground=BONE, arrowcolor=BONE, bordercolor=LINE,
                        lightcolor=LINE, darkcolor=LINE, borderwidth=1,
                        padding=5)
        # readonly is a separate visual state and needs its own colours,
        # otherwise ttk falls back to a white system field
        style.map("P.TCombobox",
                  fieldbackground=[("readonly", PANEL), ("disabled", PANEL)],
                  foreground=[("readonly", BONE)],
                  selectbackground=[("readonly", PANEL)],
                  selectforeground=[("readonly", BONE)],
                  background=[("readonly", PANEL)])
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", BONE)
        self.option_add("*TCombobox*Listbox.selectBackground", MOSS)
        self.option_add("*TCombobox*Listbox.selectForeground", "#0B1713")

        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(right, textvariable=self.port_var, width=34,
                                     state="readonly", style="P.TCombobox")
        self.port_box.pack(side="left", padx=(0, 6))

        tk.Button(right, text="Refresh", command=self.refresh_ports,
                  font=F_SMALL, bg=PANEL, fg=BONE, relief="flat",
                  activebackground=PANEL_HI, activeforeground=BONE,
                  padx=12, pady=5, cursor="hand2").pack(side="left", padx=3)

        self.btn = tk.Button(right, text="Connect", command=self.toggle,
                             font=("Segoe UI", 9, "bold"), bg=MOSS, fg="#0B1713",
                             relief="flat", activebackground="#83CD9F",
                             padx=16, pady=5, cursor="hand2")
        self.btn.pack(side="left", padx=3)

        self.log_var = tk.IntVar()
        tk.Checkbutton(right, text="Log to CSV", variable=self.log_var,
                       command=self.toggle_log, font=F_SMALL, fg=MUTED,
                       bg=GROUND, selectcolor=PANEL, activebackground=GROUND,
                       activeforeground=BONE, relief="flat",
                       cursor="hand2").pack(side="left", padx=8)

        self.status = tk.Label(right, text="  \u25cf  Disconnected", font=F_SMALL,
                               fg=MUTED, bg=PANEL, padx=12, pady=5)
        self.status.pack(side="left", padx=(4, 0))

    def _build_stage(self):
        stage = tk.Frame(self, bg=PANEL, highlightbackground=LINE,
                         highlightthickness=1)
        stage.pack(fill="x", padx=18, pady=6)

        self.plant = Plant(stage, width=210, height=250)
        self.plant.pack(side="left", padx=(18, 6), pady=14)

        right = tk.Frame(stage, bg=PANEL)
        right.pack(side="left", fill="both", expand=True, padx=(10, 24))

        self.msg = tk.Label(right, text="Waiting for the plant\u2026",
                            font=F_DISPLAY, fg=BONE, bg=PANEL, anchor="w",
                            justify="left")
        self.msg.pack(fill="x", pady=(46, 2))

        self.sub = tk.Label(right, text="Pick a port and connect to start listening.",
                            font=F_BODY, fg=MUTED, bg=PANEL, anchor="w")
        self.sub.pack(fill="x")

        fanrow = tk.Frame(right, bg=PANEL)
        fanrow.pack(fill="x", pady=(20, 0))
        self.fan = tk.Label(fanrow, text="  \u2749  Fan off  ", font=F_SMALL,
                            fg=MUTED, bg=PANEL_HI, padx=8, pady=5)
        self.fan.pack(side="left")
        tk.Label(fanrow, text="   Cooling starts above 30 \u00b0C", font=F_SMALL,
                 fg=MUTED, bg=PANEL).pack(side="left")

    def _build_gauges(self):
        row = tk.Frame(self, bg=GROUND)
        row.pack(fill="x", padx=18, pady=6)
        self.gauges = {}
        specs = [("temp", "Temperature", "\u00b0C", 0, 45),
                 ("hum", "Humidity", "%", 0, 100),
                 ("soil", "Soil moisture", "%", 0, 100),
                 ("light", "Light", "%", 0, 100)]
        for i, (key, title, unit, lo, hi) in enumerate(specs):
            g = Gauge(row, title, unit, lo, hi)
            g.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 7, 0))
            row.columnconfigure(i, weight=1)
            self.gauges[key] = g

    def _build_chart(self):
        box = tk.Frame(self, bg=PANEL, highlightbackground=LINE,
                       highlightthickness=1)
        box.pack(fill="both", expand=True, padx=18, pady=(6, 16))

        head = tk.Frame(box, bg=PANEL)
        head.pack(fill="x", padx=16, pady=(11, 0))
        tk.Label(head, text="LAST FEW MINUTES", font=F_LABEL, fg=MUTED,
                 bg=PANEL).pack(side="left")
        for name, col in (("Soil", MOSS), ("Humidity", THIRST),
                          ("Temperature", LAMP)):
            tk.Label(head, text="  \u2014 " + name, font=F_LABEL, fg=col,
                     bg=PANEL).pack(side="right")

        self.chart = Chart(box, height=190)
        self.chart.pack(fill="both", expand=True, padx=16, pady=(6, 12))

    # ---------------- ports & connection ----------------

    def refresh_ports(self):
        if self.mock:
            self.ports = [{"device": "MOCK",
                           "description": "Simulated plant (no hardware)",
                           "bluetooth": False}]
        else:
            self.ports = available_ports()

        if not self.ports:
            self.port_box["values"] = ["No serial ports found"]
            self.port_box.current(0)
            return

        labels = []
        for p in self.ports:
            tag = "  [Bluetooth]" if p.get("bluetooth") else ""
            labels.append(f"{p['device']} — {p['description']}{tag}")
        self.port_box["values"] = labels
        self.port_box.current(0)

    def selected_port(self):
        i = self.port_box.current()
        if i < 0 or not self.ports:
            return None
        return self.ports[i]["device"]

    def toggle(self):
        if self.worker:
            self.disconnect()
        else:
            self.connect()

    def connect(self, force=None):
        port = force or self.selected_port()
        if not port:
            self.sub.config(text="No port selected. Plug the board in, then press Refresh.")
            return
        self.disconnect()
        if self.mock or port == "MOCK":
            self.worker = MockWorker()
        else:
            self.worker = SerialWorker(port, 115200)
        self.worker.start()
        self.btn.config(text="Disconnect", bg=PANEL, fg=BONE,
                        activebackground=PANEL_HI)
        self.set_status("connecting", port)

    def disconnect(self):
        if self.worker:
            self.worker.stop()
            self.worker = None
        self.btn.config(text="Connect", bg=MOSS, fg="#0B1713",
                        activebackground="#83CD9F")
        self.set_status("disconnected", "")

    def set_status(self, state, detail):
        if state == "connected":
            txt = "Simulated" if detail == "MOCK" else "Connected \u00b7 " + detail
            self.status.config(text="  \u25cf  " + txt, fg=MOSS)
            self.sub.config(text="Listening. The plant updates every two seconds.")
        elif state == "connecting":
            self.status.config(text="  \u25cf  Connecting\u2026", fg=LAMP)
            self.sub.config(text="Opening " + detail + " \u2026")
        elif state == "error":
            self.status.config(text="  \u25cf  Port error", fg=ALARM)
            self.sub.config(text="Can't read the port \u2014 retrying every 2 seconds. "
                                 "Is the Arduino Serial Monitor still open?")
        else:
            self.status.config(text="  \u25cf  Disconnected", fg=MUTED)
            self.sub.config(text="Pick a port and connect to start listening.")

    def toggle_log(self):
        self.logging = bool(self.log_var.get())
        if self.logging:
            self.sub.config(text="Saving every reading to " + os.path.abspath(LOG_FILE))

    # ---------------- main loops ----------------

    def pump(self):
        """Drain whatever the reader thread produced. Runs on the UI thread."""
        if self.worker:
            try:
                while True:
                    kind, payload = self.worker.events.get_nowait()
                    if kind == "reading":
                        self.apply(payload)
                    elif kind == "status":
                        self.set_status(payload["state"], payload["detail"])
            except queue.Empty:
                pass
        self.after(120, self.pump)

    def animate(self):
        for g in self.gauges.values():
            g.tick()
        self.plant.tick()
        self.after(FPS_MS, self.animate)

    def apply(self, r):
        temp_ok = r["temp"] > -99
        hum_ok = r["hum"] >= 0
        hot = temp_ok and r["temp"] > TEMP_HOT
        dry = r["soil"] < SOIL_DRY
        dark = r["light"] < LIGHT_LOW

        self.gauges["temp"].set(
            r["temp"],
            "sensor error" if not temp_ok else
            "too hot" if hot else
            "too cold" if r["temp"] <= TEMP_COLD else "comfortable",
            LAMP if (hot or not temp_ok) else
            THIRST if temp_ok and r["temp"] <= TEMP_COLD else MOSS,
            temp_ok)

        self.gauges["hum"].set(r["hum"], "relative" if hum_ok else "sensor error",
                               MOSS if hum_ok else LAMP, hum_ok)
        self.gauges["soil"].set(r["soil"], "getting dry" if dry else "well watered",
                                LAMP if dry else MOSS)
        self.gauges["light"].set(r["light"], "needs more" if dark else "bright enough",
                                 LAMP if dark else MOSS)

        msg = r["msg"] or "\u2026"
        self.msg.config(text=msg, fg=MOSS if "happy" in msg else LAMP)
        self.plant.set_state(r["soil"], hot, dark)

        if r["fan"]:
            self.fan.config(text="  \u2749  Fan running  ", fg=THIRST)
        else:
            self.fan.config(text="  \u2749  Fan off  ", fg=MUTED)

        self.chart.push(r)
        if self.logging:
            self.write_log(r)

    def write_log(self, r):
        try:
            new = not os.path.exists(LOG_FILE)
            with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
                wr = csv.writer(f)
                if new:
                    wr.writerow(["timestamp", "temp_c", "humidity_pct", "soil_pct",
                                 "light_pct", "fan", "message"])
                wr.writerow([datetime.now().isoformat(timespec="seconds"),
                             r["temp"], r["hum"], r["soil"], r["light"],
                             r["fan"], r["msg"]])
        except OSError:
            pass

    def on_close(self):
        self.disconnect()
        self.destroy()


def main():
    ap = argparse.ArgumentParser(description="Smart Plant desktop dashboard")
    ap.add_argument("--mock", action="store_true",
                    help="run with simulated readings, no hardware")
    args = ap.parse_args()

    # crisper text on high-DPI Windows displays
    if sys.platform == "win32":
        try:
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    App(mock=args.mock).mainloop()


if __name__ == "__main__":
    main()
