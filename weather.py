"""Kickoff forecast from Open-Meteo (free, no key) to flag windy or rainy games."""
import json, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

WINDY = 15       # mph sustained, averaged over the game
RAINY = 0.10     # inches per hour, averaged over the game
# outdoor stadiums only; domes and retractable roofs are left out
STADIUMS = {
    "Baltimore Ravens": (39.278, -76.623), "Buffalo Bills": (42.774, -78.787),
    "Carolina Panthers": (35.226, -80.853), "Chicago Bears": (41.862, -87.617),
    "Cincinnati Bengals": (39.095, -84.516), "Cleveland Browns": (41.506, -81.699),
    "Denver Broncos": (39.744, -105.020), "Green Bay Packers": (44.501, -88.062),
    "Jacksonville Jaguars": (30.324, -81.637), "Kansas City Chiefs": (39.049, -94.484),
    "Miami Dolphins": (25.958, -80.239), "New England Patriots": (42.091, -71.264),
    "New York Giants": (40.813, -74.074), "New York Jets": (40.813, -74.074),
    "Philadelphia Eagles": (39.901, -75.168), "Pittsburgh Steelers": (40.447, -80.016),
    "San Francisco 49ers": (37.403, -121.970), "Seattle Seahawks": (47.595, -122.332),
    "Tampa Bay Buccaneers": (27.976, -82.503), "Tennessee Titans": (36.166, -86.771),
    "Washington Commanders": (38.908, -76.864)}

def forecast(game, start):
    """{'wind', 'rain', 'bad'} for "Away @ Home"; None if indoors or unavailable."""
    spot = STADIUMS.get(game.split(" @ ")[-1])
    if not spot or not start:
        return None
    t = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(timezone.utc)
    first = t.replace(minute=0, second=0, microsecond=0)
    hours = {(first + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(4)}
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": spot[0], "longitude": spot[1], "hourly": "wind_speed_10m,precipitation",
        "wind_speed_unit": "mph", "precipitation_unit": "inch", "timezone": "UTC",
        "start_date": min(hours)[:10], "end_date": max(hours)[:10]})
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            h = json.load(r)["hourly"]
        rows = [(w, p) for x, w, p in zip(h["time"], h["wind_speed_10m"], h["precipitation"]) if x in hours]
        wind = sum(w for w, _ in rows) / len(rows)
        rain = sum(p for _, p in rows) / len(rows)
    except Exception as e:
        print("Forecast unavailable for", game, e)
        return None
    return {"wind": round(wind), "rain": round(rain, 2), "bad": wind >= WINDY or rain >= RAINY}
