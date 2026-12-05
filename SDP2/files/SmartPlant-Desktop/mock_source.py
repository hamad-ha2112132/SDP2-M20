"""
mock_source.py
--------------
Produces readings in exactly the format the ESP32 sends, so the dashboard can
be demonstrated with no hardware attached.

    python app.py --mock
"""

import math
import queue
import random
import threading
import time

TEMP_HOT = 30.0
TEMP_COLD = 15.0
LIGHT_LOW = 50
SOIL_DRY_PCT = 30


def overall_message(temp, soil, light):
    """Same priority order as overallMessage() in the sketch."""
    if temp > -99 and temp > TEMP_HOT:
        return "Too hot for me!"
    if temp > -99 and temp <= TEMP_COLD:
        return "Too cold for me!"
    if soil < SOIL_DRY_PCT:
        return "Water me!"
    if light < LIGHT_LOW:
        return "Take me to sun!"
    return "I'm happy :)"


class MockWorker:
    """Same interface as SerialWorker, but invents the data."""

    def __init__(self, port="MOCK", baud=115200, interval=1.5):
        self.events = queue.Queue()
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self._t = 0.0
        self._soil = 85.0

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _run(self):
        self.events.put(("status", {"state": "connected", "detail": "MOCK"}))
        while not self._stop.is_set():
            self._t += 0.3

            # Sweeps across 30 C so the fan and the hot message both toggle.
            temp = 29.5 + 3.0 * math.sin(self._t / 4.0) + random.uniform(-0.15, 0.15)
            hum = 47 + 6 * math.sin(self._t / 6.0) + random.uniform(-1, 1)

            # Dries out, then jumps back up as if someone watered it.
            self._soil -= random.uniform(1.5, 3.0)
            if self._soil < 8:
                self._soil = 96.0

            # Crosses the 50% "needs sun" line.
            light = 55 + 45 * math.sin(self._t / 5.0) + random.uniform(-3, 3)
            light = max(0, min(100, light))

            self.events.put(("reading", {
                "temp": round(temp, 1),
                "hum": round(hum),
                "soil": round(self._soil),
                "light": round(light),
                "fan": 1 if temp > TEMP_HOT else 0,
                "msg": overall_message(temp, self._soil, light),
                "ts": time.time(),
            }))
            self._stop.wait(self.interval)
