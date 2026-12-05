"""
serial_worker.py
----------------
Background thread that reads the ESP32's stream (USB cable or the outgoing
Bluetooth COM port -- both look identical to Windows) and parses one JSON
object per line.

Everything it produces goes into a thread-safe queue. Tkinter is not
thread-safe, so the window drains that queue on its own timer instead of
being called from this thread.
"""

import json
import queue
import threading
import time

import serial
from serial.tools import list_ports

RECONNECT_DELAY = 2.0


def available_ports():
    """Every serial port Windows can see, including paired Bluetooth ones."""
    found = []
    for p in list_ports.comports():
        desc = p.description or "Unknown device"
        # Windows names Bluetooth ports "Standard Serial over Bluetooth link"
        is_bt = "bluetooth" in desc.lower()
        found.append({
            "device": p.device,
            "description": desc,
            "bluetooth": is_bt,
        })
    return found


class SerialWorker:
    """Reads JSON lines from a serial port and queues them up."""

    def __init__(self, port, baud=115200):
        self.port = port
        self.baud = baud
        self.events = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._serial = None

    # ---------------- lifecycle ----------------

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            if self._serial and self._serial.is_open:
                self._serial.close()
        except Exception:
            pass
        if self._thread:
            self._thread.join(timeout=2.0)

    # ---------------- queue helpers ----------------

    def _status(self, state, detail=""):
        self.events.put(("status", {"state": state, "detail": detail}))

    def _reading(self, data):
        self.events.put(("reading", data))

    # ---------------- worker thread ----------------

    def _run(self):
        while not self._stop.is_set():
            try:
                self._status("connecting", self.port)
                self._serial = serial.Serial(self.port, self.baud, timeout=1)
                # Opening the port resets most ESP32 boards over USB.
                time.sleep(2.0)
                self._serial.reset_input_buffer()
                self._status("connected", self.port)
                self._read_loop()
            except serial.SerialException as e:
                self._status("error", _short(e))
            except Exception as e:
                self._status("error", _short(e))

            try:
                if self._serial and self._serial.is_open:
                    self._serial.close()
            except Exception:
                pass

            if self._stop.is_set():
                break
            self._stop.wait(RECONNECT_DELAY)

    def _read_loop(self):
        while not self._stop.is_set():
            raw = self._serial.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="ignore").strip()
            if not line:
                continue
            data = parse_line(line)
            if data is not None:
                self._reading(data)


def parse_line(line):
    """Turn one serial line into a reading dict, or None if it's not one.

    Skips ESP32 boot noise, the 'Bluetooth started' banner, and any
    half-received line, so startup chatter never reaches the UI.
    """
    if not (line.startswith("{") and line.endswith("}")):
        return None
    try:
        d = json.loads(line)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(d, dict) or "temp" not in d:
        return None

    return {
        "temp": _num(d.get("temp"), -99.0),
        "hum": _num(d.get("hum"), -1.0),
        "soil": _num(d.get("soil"), 0.0),
        "light": _num(d.get("light"), 0.0),
        "fan": 1 if _num(d.get("fan"), 0) else 0,
        "msg": str(d.get("msg", "")),
        "ts": time.time(),
    }


def _num(v, fallback):
    try:
        return float(v)
    except (TypeError, ValueError):
        return fallback


def _short(err, limit=70):
    s = str(err).replace("\n", " ")
    return s[:limit] + ("..." if len(s) > limit else "")
