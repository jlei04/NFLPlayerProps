"""Pick one safe parlay a day at +100 or longer and keep a graded history."""
import json, math, re, unicodedata, urllib.request
from datetime import datetime
from itertools import combinations
from pathlib import Path
from zoneinfo import ZoneInfo

# ---- the rules: edit these to change how picks are made ----
MIN_GAMES, MIN_L10 = 10, 0.80
PRIOR = 10          # how many "games" of weight the sportsbook's price gets
VIG = 0.95          # shave the price's implied chance to remove the book's cut
TARGET = 2.0        # decimal payout; 2.0 = +100
TOP_N, MAX_DOG = 100, 10
MIN_STARTS, START_SNAP = 10, 50   # "started" = 50%+ of offensive snaps
TIERS = (1.0, 0.95, 0.90)   # safe parlay: hit rates to try, strictest first
MIN_BUFFER = 1.0            # average must beat the line by this many standard deviations
STATS = {"CAR": "car", "RUSH YDS": "ryd", "REC": "rec", "REC YDS": "reyd", "PASS YDS": "pyd", "TD": "td"}
INJURIES = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
ROOT = Path(__file__).parent
OUT = ROOT / "data" / "safe.json"

def norm(s):
    s = re.sub(r"\s+(jr|sr|ii|iii|iv)\.?$", "", unicodedata.normalize("NFD", s).lower())
    return re.sub("[^a-z]", "", s)

def injured():
    """Names listed out, doubtful or questionable; None if the feed fails."""
    try:
        with urllib.request.urlopen(INJURIES, timeout=30) as r:
            teams = json.load(r)["injuries"]
        return {norm(i["athlete"]["displayName"]) for t in teams for i in t["injuries"]
                if i["status"].lower() in ("out", "injured reserve")}
    except Exception as e:
        print("Injury feed unavailable:", e)
        return None

TEAMS = dict(x.split(":")[::-1] for x in (
    "ARI:Arizona Cardinals,ATL:Atlanta Falcons,BAL:Baltimore Ravens,BUF:Buffalo Bills,CAR:Carolina Panthers,CHI:Chicago Bears,CIN:Cincinnati Bengals,CLE:Cleveland Browns,DAL:Dallas Cowboys,DEN:Denver Broncos,DET:Detroit Lions,GB:Green Bay Packers,HOU:Houston Texans,IND:Indianapolis Colts,JAX:Jacksonville Jaguars,KC:Kansas City Chiefs,LV:Las Vegas Raiders,LAC:Los Angeles Chargers,LA:Los Angeles Rams,MIA:Miami Dolphins,MIN:Minnesota Vikings,NE:New England Patriots,NO:New Orleans Saints,NYG:New York Giants,NYJ:New York Jets,PHI:Philadelphia Eagles,PIT:Pittsburgh Steelers,SF:San Francisco 49ers,SEA:Seattle Seahawks,TB:Tampa Bay Buccaneers,TEN:Tennessee Titans,WAS:Washington Commanders").split(","))

def ranking(data):
    """Top players by rushing + receiving + passing yards + receptions + carries per game."""
    col = data["cols"].index
    played = {}
    for p in data["players"]:
        played.setdefault(p["team"], set()).update(r[0] for r in p["g"])
    rows = []
    for p in data["players"]:
        n = len(p["g"])
        if n < 0.7 * len(played[p["team"]]):
            continue
        avg = {k: sum(r[col(k)] for r in p["g"]) / n for k in ("ryd", "reyd", "rec", "car", "pyd")}
        last = [r[col("snap")] for r in p["g"][:10]]
        rows.append({"name": p["name"], "team": p["team"], "gp": n, **avg, "total": sum(avg.values()),
                     "starts": sum(x >= START_SNAP for x in last)})
    rows.sort(key=lambda x: x["total"], reverse=True)
    return [{**x, "rank": i, "eligible": x["starts"] >= MIN_STARTS} for i, x in enumerate(rows[:TOP_N], 1)]

def big_underdogs(odds, today):
    """Teams getting more than MAX_DOG points today, or None if there are no spreads."""
    lines = [v for v in odds.get("spreads", {}).values() if v["date"] == today]
    if not lines:
        return None
    return {TEAMS.get(v.get("underdog")) for v in lines if v["spread"] > MAX_DOG}

def pick_safe(data, odds, today, skip):
    ok = {norm(x["name"]) for x in ranking(data) if x["eligible"]}
    dogs = big_underdogs(odds, today)
    """Strictest hit rate that can reach +100, then fewest legs (4 to 7)."""
    col = data["cols"].index
    players = {norm(p["name"]): p for p in data["players"]}
    legs = []
    for name, o in odds["players"].items():
        p = players.get(norm(name))
        if (not p or o["date"] != today or norm(name) in skip or norm(name) not in ok
                or p["team"] in (dogs or ())):
            continue
        for stat, line, price in o["legs"]:
            v = [r[col(STATS[stat])] for r in p["g"]]
            n = len(v)
            if n < MIN_GAMES:
                continue
            avg = sum(v) / n
            sd = math.sqrt(sum((x - avg) ** 2 for x in v) / n)
            z = (avg - line) / (sd or 1)          # buffer, comparable across stats
            hit = sum(x >= line for x in v)
            last = v and [r[col(STATS[stat])] >= line for r in p["g"][:10]]
            if z < MIN_BUFFER or hit / n < TIERS[-1] or sum(last) / len(last) < MIN_L10:
                continue
            dec = 1 + (100 / -price if price < 0 else price / 100)
            line_info = odds.get("spreads", {}).get(o["game"], {})
            spread = line_info.get("spread") if line_info.get("date") == today else None
            if spread is not None and TEAMS.get(line_info.get("underdog")) != p["team"]:
                spread = -spread                  # favorites show a minus
            legs.append({"spread": spread, "player": name, "stat": stat, "line": line, "odds": price, "game": o["game"],
                         "record": f"{hit}/{n}", "low": min(v), "cushion": round(avg - line, 1),
                         "rate": hit / n, "z": z, "dec": dec,
                         "prob": (hit + PRIOR * VIG / dec) / (n + PRIOR)})
    for tier in TIERS:
        pool = [x for x in legs if x["rate"] >= tier]
        pool.sort(key=lambda x: (math.log(x["prob"]) / math.log(x["dec"]), x["z"]), reverse=True)
        pool = pool[:30]
        for k in range(4, 8):
            found = [c for c in combinations(pool, k)
                     if len({(x["player"], x["stat"]) for x in c}) == k and math.prod(x["dec"] for x in c) >= TARGET]
            if found:
                best = max(found, key=lambda c: (math.prod(x["prob"] for x in c), sum(x["z"] for x in c)))
                return {"date": today, "spreads_checked": dogs is not None, "tier": round(tier * 100),
                        "same_game": len({x["game"] for x in best}) < k,
                        "odds": round((math.prod(x["dec"] for x in best) - 1) * 100),
                        "chance": round(math.prod(VIG / x["dec"] for x in best) * 100),
                        "legs": [{a: b for a, b in x.items() if a not in ("rate", "z", "dec", "prob")} for x in best],
                        "result": "pending"}
    return None

def grade(day, data):
    col = data["cols"].index
    games = {norm(p["name"]): {r[0]: r for r in p["g"]} for p in data["players"]}
    for leg in day["legs"]:
        row = games.get(norm(leg["player"]), {}).get(day["date"])
        if row:
            leg["actual"] = row[col(STATS[leg["stat"]])]
            leg["result"] = "won" if leg["actual"] >= leg["line"] else "lost"
        elif data["through"] >= day["date"] and (datetime.now(ZoneInfo("America/New_York")).date() - datetime.fromisoformat(day["date"]).date()).days > 2:
            leg["result"] = "void"      # did not play
    res = [leg.get("result") for leg in day["legs"]]
    if "lost" in res:
        day["result"] = "lost"
    elif all(res):
        day["result"] = "won" if "won" in res else "void"

def main():
    data = json.loads((ROOT / "site" / "data.json").read_text())
    odds_file = ROOT / "data" / "odds.json"
    odds = json.loads(odds_file.read_text()) if odds_file.exists() else {"players": {}}
    today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    (ROOT / "site" / "rankings.json").write_text(json.dumps(ranking(data)))
    skip = injured()
    OUT.parent.mkdir(exist_ok=True)
    for filename, picker in (("safe.json", pick_safe),):
        path = OUT.parent / filename
        history = json.loads(path.read_text()) if path.exists() else []
        for day in history:
            if day["result"] == "pending":
                grade(day, data)
        if not any(d["date"] == today for d in history):   # one pick a day, never rewritten
            new = picker(data, odds, today, skip or set())
            if new:
                new["injuries_checked"] = skip is not None
                history.insert(0, new)
            else:
                print(f"{filename}: no qualifying parlay today.")
        reason = "" if any(d["date"] == today for d in history) else "No parlay met the rules when this ran."
        (ROOT / "site" / "status.json").write_text(json.dumps({"date": today, "reason": reason}))
        path.write_text(json.dumps(history, indent=1))
        (ROOT / "site" / filename).write_text(json.dumps(history))

if __name__ == "__main__":
    main()
