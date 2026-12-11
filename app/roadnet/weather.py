"""Live weather from Open-Meteo (free, no API key), mapped onto the model's three weather classes.

If the internet is down the app keeps working: the user picks the weather by hand.
"""

from __future__ import annotations

import json
import time
import urllib.request

_CACHE: dict = {}
TTL_SECONDS = 600

# WMO weather codes -> (model class, description)
def classify(code: int) -> tuple[str, str]:
    if code in (45, 48):
        return "Fog", "Fog"
    if code in (0, 1):
        return "Clear", "Clear sky" if code == 0 else "Mainly clear"
    if code in (2, 3):
        return "Clear", "Partly cloudy" if code == 2 else "Overcast"
    if 51 <= code <= 57:
        return "Rain", "Drizzle"
    if 61 <= code <= 67 or 80 <= code <= 82:
        return "Rain", "Rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "Rain", "Snow"
    if code >= 95:
        return "Rain", "Thunderstorm"
    return "Clear", "Unknown"


def current_weather(lat: float, lon: float, timeout: float = 3.0) -> dict:
    key = (round(lat, 2), round(lon, 2))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL_SECONDS:
        return hit[1]
    url = ("https://api.open-meteo.com/v1/forecast"
           f"?latitude={lat:.4f}&longitude={lon:.4f}"
           "&current=temperature_2m,weather_code,visibility,precipitation&timezone=auto")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ReRouter-student-project/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            cur = json.loads(resp.read().decode())["current"]
        code = int(cur.get("weather_code", 0))
        cls, desc = classify(code)
        vis = cur.get("visibility")
        if vis is not None and vis < 1000 and cls == "Clear":  # thick haze / smog in winter
            cls, desc = "Fog", "Low visibility"
        out = {"available": True, "condition": cls, "description": desc,
               "temperature_c": cur.get("temperature_2m"), "visibility_m": vis,
               "code": code, "time": cur.get("time"), "source": "Open-Meteo"}
    except Exception as err:
        out = {"available": False, "condition": None, "reason": type(err).__name__}
    _CACHE[key] = (time.time(), out)
    return out
