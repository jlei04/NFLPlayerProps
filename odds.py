"""Pull DraftKings alternate player lines from The Odds API, within a credit cap."""
import json, os, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

KEY = os.getenv("ODDS_API_KEY")
CAP = 490            # stop before usage passes this (free plan is 500 a month)
MIN_PRICE = -1000    # drop anything shorter, e.g. -1200
MARKETS = {          # 1 credit each per game
    "player_rush_attempts_alternate": "CAR",
    "player_rush_yds_alternate": "RUSH YDS",
    "player_receptions_alternate": "REC",
    "player_reception_yds_alternate": "REC YDS",
    "player_pass_yds_alternate": "PASS YDS",
    "player_anytime_td": "TD",
    "player_field_goals_alternate": "FG",   # kicker field goals made
}
BASE = "https://api.the-odds-api.com/v4/sports"
OUT = Path(__file__).parent / "data" / "odds.json"
NY = ZoneInfo("America/New_York")

class OutOfCredits(Exception):
    pass

def get(path, **params):
    url = f"{BASE}{path}?" + urllib.parse.urlencode({"apiKey": KEY, **params})
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return json.load(r), r.headers
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        if "OUT_OF_USAGE_CREDITS" in body:
            raise OutOfCredits
        raise SystemExit(f"Odds API error {e.code}: {body[:200]}")

def pull_spreads(store, now, today, used):
    """Spreads for all of today's unstarted games in one call (1 credit). Returns usage."""
    if used + 1 > CAP:
        return used
    try:
        games, head = get("/americanfootball_nfl/odds", bookmakers="draftkings",
                          markets="spreads", oddsFormat="american")
    except SystemExit as e:             # a spread problem must not block player odds
        print("Spreads unavailable:", e)
        return used
    spreads = store.setdefault("spreads", {})
    for g in games:
        start = datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00"))
        if start <= now or start.astimezone(NY).date().isoformat() != today:
            continue                    # skip live lines and other days
        sides = [o for b in g.get("bookmakers", []) for m in b["markets"]
                 if m["key"] == "spreads" for o in m["outcomes"]]
        if sides:
            entry = {"date": today, "start": g["commence_time"], "spread": abs(sides[0]["point"])}
            dog = [o["name"] for o in sides if o["point"] > 0]   # the side getting points
            if dog:
                entry["underdog"] = dog[0]
            spreads[f"{g['away_team']} @ {g['home_team']}"] = entry
    return int(float(head["x-requests-used"]))

def main(now=None):
    if not KEY:
        raise SystemExit("ODDS_API_KEY is not set.")
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(NY).date().isoformat()
    month = today[:7]
    store = json.loads(OUT.read_text()) if OUT.exists() else {}
    store.setdefault("players", {})
    # games already paid for today are skipped, so a re-run only fills in gaps
    pulled = {k: v for k, v in store.get("pulled", {}).items() if v == today}
    store["pulled"] = pulled

    def save():
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(json.dumps(store, separators=(",", ":"), sort_keys=True))

    used = store.get("used", 0)
    try:
        _, head = get("/")                      # free call: reports usage
        used = int(float(head["x-requests-used"]))
        events, _ = get("/americanfootball_nfl/events")   # also free
        for ev in events:
            start = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
            if start <= now or start.astimezone(NY).date().isoformat() != today or ev["id"] in pulled:
                continue
            if used + len(MARKETS) > CAP:
                raise OutOfCredits
            data, head = get(f"/americanfootball_nfl/events/{ev['id']}/odds",
                             bookmakers="draftkings", markets=",".join(MARKETS),
                             oddsFormat="american")
            used = int(float(head["x-requests-used"]))
            found = {}
            for book in data.get("bookmakers", []):
                for m in book["markets"]:
                    stat = MARKETS.get(m["key"])
                    for o in m["outcomes"]:
                        if stat and o["name"] in ("Over", "Yes") and o["price"] >= MIN_PRICE:
                            # Over 14.5 is the same as "15+"; anytime TD has no point
                            found.setdefault(o["description"], []).append(
                                [stat, int(o.get("point", 0.5) // 1) + 1, int(o["price"])])
            game = f"{ev['away_team']} @ {ev['home_team']}"
            for name, legs in found.items():
                store["players"][name] = {"date": today, "game": game, "legs": legs}
            if found:
                store["updated"] = today
                pulled[ev["id"]] = today
            else:
                print(f"No DraftKings lines yet for {game}")
        used = pull_spreads(store, now, today, used)
        store.pop("last_run", None)
        store.pop("out_month", None)
        if used + len(MARKETS) > CAP:
            store["out_month"] = month
    except OutOfCredits:
        store["out_month"] = month              # keep the last odds we have
    finally:
        store["used"] = used        # keep what was paid for, even after an error
        save()
    print(f"Credits used this month: {used}. Out: {store.get('out_month') == month}")

if __name__ == "__main__":
    main()
