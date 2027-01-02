"""Pick one safe parlay a day (+100, else -200) and keep a graded history."""
import json, math, re, unicodedata, urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from weather import forecast, STADIUMS
import oddslog

# ---- the rules: edit these to change how picks are made ----
MIN_GAMES, MIN_L10 = 5, 0.80
PRIOR = 10          # how many "games" of weight the sportsbook's price gets
VIG = 0.95          # shave the price's implied chance to remove the book's cut
# +100 first, then the closest payout to it, down to -200
TARGETS = (100, *range(-110, -201, -10))
MIN_LEGS, MAX_LEGS = 4, 7    # 5 legs when possible, otherwise the fewest that pay
# players are ranked within their position; try each position's first group, then widen
RANK_STEPS = {"QB": (8, 16, 25), "RB": (15, 30, 50), "WR": (20, 40, 75), "TE": (7, 14, 25)}
MAX_DOG = 10
SNAP_FLAG = 60      # RBs under this snap share get a runner-up leg offered
START_SNAP = 50     # 50%+ of offensive snaps; shown on Rankings only, not a rule
# season hit rates to try, strictest first: one sweep to 90%, then a second down to 80%
SWEEPS = ((1.0, 0.95, 0.90), (1.0, 0.95, 0.90, 0.85, 0.80))
MIN_RATE = min(min(s) for s in SWEEPS)
RECOVER = 3         # a leg that missed is skipped until this many games have gone by
MIN_BUFFER = 1.0            # average must beat the line by this many standard deviations (not field goals)
# windy or rainy games: stat multipliers (wind sizes from 2016-2025 games)
WEATHER = {"REC": 0.96, "REC YDS": 0.92, "PASS YDS": 0.91, "CAR": 1.04, "RUSH YDS": 1.02}
BAD_PASS_BUFFER = 1.5       # passing and receiving legs need more cushion then
STATS = {"CAR": "car", "RUSH YDS": "ryd", "REC": "rec", "REC YDS": "reyd", "PASS YDS": "pyd", "TD": "td", "FG": "fg"}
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
    """Top players at each position by rushing + receiving + passing yards per game."""
    col = data["cols"].index
    played = {}
    for p in data["players"]:
        played.setdefault(p["team"], set()).update(r[0] for r in p["g"])
    rows = []
    for p in data["players"]:
        n = len(p["g"])
        if n < MIN_GAMES:
            continue
        avg = {k: sum(r[col(k)] for r in p["g"]) / n for k in ("ryd", "reyd", "pyd")}
        last = [r[col("snap")] for r in p["g"][:10]]
        pos = "RB" if p["pos"] == "FB" else p["pos"]
        if pos not in RANK_STEPS:
            continue
        rows.append({"name": p["name"], "pos": pos, "team": p["team"], "gp": n, **avg, "total": sum(avg.values()),
                     "starts": sum(x >= START_SNAP for x in last)})
    rows.sort(key=lambda x: x["total"], reverse=True)
    out = []
    for pos, steps in RANK_STEPS.items():
        for i, x in enumerate([x for x in rows if x["pos"] == pos][:steps[-1]], 1):
            out.append({**x, "rank": i, "step": 1 + sum(i > s for s in steps), "pct": i / steps[-1]})
    return out

def big_underdogs(odds, today):
    """Teams getting more than MAX_DOG points today, or None if there are no spreads."""
    lines = [v for v in odds.get("spreads", {}).values() if v["date"] == today]
    if not lines:
        return None
    return {TEAMS.get(v.get("underdog")) for v in lines if v["spread"] > MAX_DOG}

def decimal(american):
    return 1 + (100 / -american if american < 0 else american / 100)

def american(dec):
    return round((dec - 1) * 100) if dec >= 2 else -round(100 / (dec - 1))

def best_combo(pool, target):
    """Best parlay paying at least `target` (decimal): fewest legs, then the
    best-ranked players (lowest total of position ranks, scaled), then highest chance. A 5-leg slip
    is used over a 4-leg one whenever it reaches the payout; pick_safe widens
    the pool to find one.

    A player can have several legs, but only one line per stat (40+ and 50+
    receiving yards can't go on the same slip). Searches every leg in the pool.
    """
    groups = {}
    for x in pool:
        groups.setdefault((x["player"], x["stat"]), []).append(x)
    # fronts[k]: k-leg slips (payout, score, legs) not beaten on both payout and score
    # score = (-rank total, chance, buffer), compared in that order
    fronts = [[(1.0, (0, 1.0, 0.0), ())]] + [[] for _ in range(MAX_LEGS)]
    for group in groups.values():
        for k in range(MAX_LEGS, 0, -1):      # downwards, so a group is used once
            new = fronts[k] + [(d * x["dec"], (r - x["pct"], pr * x["prob"], z + x["z"]), legs + (x,))
                               for d, (r, pr, z), legs in fronts[k - 1] for x in group]
            new.sort(key=lambda s: (min(s[0], target), s[1]), reverse=True)
            keep, top = [], None
            for s in new:
                if top is None or s[1] > top:
                    keep.append(s)
                    top = s[1]
            fronts[k] = keep
    found = {}
    for k in range(MIN_LEGS, MAX_LEGS + 1):
        slips = [s for s in fronts[k] if s[0] >= target - 1e-9]
        if slips:
            found[k] = max(slips, key=lambda s: s[1])[2]
    if not found:
        return None
    k = min(found)
    if k == MIN_LEGS and k + 1 in found:
        k += 1
    return found[k]

def weather_note(skies):
    """Plain statement of how weather touched today's pick; "" if it didn't."""
    bad, missed = [], []
    for game, sky in sorted(skies.items()):
        if sky and sky["bad"]:
            bad.append(f"{game} ({sky['wind']} mph wind, {sky['rain']} in/hr rain)")
        elif sky is None and game.split(" @ ")[-1] in STADIUMS:
            missed.append(game)
    notes = []
    if bad:
        notes.append("WEATHER IMPACT: " + "; ".join(bad) + ". Passing and receiving legs were "
                     "marked down and needed more cushion; rushing legs got a small boost.")
    if missed:
        notes.append("Weather NOT checked for: " + "; ".join(missed) + ".")
    return " ".join(notes)

def qualifying(data, odds, today, skip, skies):
    """Every leg that passes the rules today, and the big underdogs (None if not checked)."""
    ranks = {norm(x["name"]): x for x in ranking(data)}
    ok = set(ranks)
    # kickers gain no yards, so ranking cannot apply; used only if players fall short
    ok |= {norm(x["name"]) for x in data["players"] if x["pos"] == "K"}
    dogs = big_underdogs(odds, today)
    col = data["cols"].index
    players = {norm(p["name"]): p for p in data["players"]}
    legs = []
    for name, o in odds["players"].items():
        p = players.get(norm(name))
        if (not p or o["date"] != today or norm(name) in skip or norm(name) not in ok
                or p["team"] in (dogs or ())):
            continue
        if o["game"] not in skies:
            start = odds.get("spreads", {}).get(o["game"], {}).get("start")
            skies[o["game"]] = forecast(o["game"], start)
        sky = skies[o["game"]]
        for stat, line, price in o["legs"]:
            adj = WEATHER.get(stat, 1.0) if sky and sky["bad"] else 1.0
            need = BAD_PASS_BUFFER if adj < 1 else MIN_BUFFER
            v = [r[col(STATS[stat])] for r in p["g"]]
            n = len(v)
            if n < MIN_GAMES:
                continue
            avg = sum(v) / n
            sd = math.sqrt(sum((x - avg) ** 2 for x in v) / n)
            z = (avg * adj - line) / (sd or 1)    # buffer, comparable across stats
            hit = sum(x >= line for x in v)
            last = v and [r[col(STATS[stat])] >= line for r in p["g"][:10]]
            if (z < need and stat != "FG") or min(v[:RECOVER]) < line or hit / n < MIN_RATE or sum(last) / len(last) < MIN_L10:
                continue
            dec = decimal(price)
            line_info = odds.get("spreads", {}).get(o["game"], {})
            spread = line_info.get("spread") if line_info.get("date") == today else None
            if spread is not None and TEAMS.get(line_info.get("underdog")) != p["team"]:
                spread = -spread                  # favorites show a minus
            legs.append({"spread": spread, "player": name, "stat": stat, "line": line, "odds": price, "game": o["game"],
                         "record": f"{hit}/{n}", "low": min(v), "cushion": round(avg * adj - line, 1), "weather": sky,
                         "rate": hit / n, "z": z, "dec": dec,
                         "pos": p["pos"], "rank": ranks.get(norm(name), {}).get("rank"),
                         "step": ranks.get(norm(name), {}).get("step", 4),     # kickers go last
                         "pct": ranks.get(norm(name), {}).get("pct", 1.01),    # rank as a share of its position
                         "prob": min(0.99, adj * (hit + PRIOR * VIG / dec) / (n + PRIOR))})
    return legs, dogs

def public(leg):
    return {a: b for a, b in leg.items() if a not in ("rate", "z", "dec", "prob", "step", "pct")}

def shares_backfield(data, name, day, stat):
    """Same rule as the page: a RB under 60% of snaps over the 3 games before that day.

    For carries and rushing yards he must also have under 60% of his team's RB carries.
    """
    p = next((p for p in data["players"] if norm(p["name"]) == norm(name)), None)
    if not p or p["pos"] not in ("RB", "FB"):
        return False
    col = data["cols"].index
    rows = [r for r in p["g"] if r[0] < day][:3]
    if not rows or int(sum(r[col("snap")] for r in rows) / len(rows) + 0.5) >= SNAP_FLAG:
        return False
    if stat not in ("CAR", "RUSH YDS"):
        return True
    dates = {r[0] for r in rows}
    team = sum(r[col("car")] for q in data["players"] if q["team"] == p["team"] and q["pos"] in ("RB", "FB")
               for r in q["g"] if r[0] in dates)
    return not team or 100 * sum(r[col("car")] for r in rows) / team < SNAP_FLAG

def runners_up(data, slip, pool):
    """For each flagged leg, the next best leg that is not flagged, and the new slip odds.

    Prefers one that keeps the target payout, then hit-rate tier, rank group and chance.
    """
    day, target = slip["date"], decimal(slip.get("target", 100))
    now, out = list(slip["legs"]), []
    pool = [x for x in pool if not shares_backfield(data, x["player"], day, x["stat"])]
    for i, leg in enumerate(slip["legs"]):
        if not shares_backfield(data, leg["player"], day, leg["stat"]):
            continue
        used = {(x["player"], x["stat"]) for x in now}
        rest = math.prod(decimal(x["odds"]) for j, x in enumerate(now) if j != i)
        options = [x for x in pool if (x["player"], x["stat"]) not in used]
        if not options:
            continue
        best = max(options, key=lambda x: (rest * x["dec"] >= target - 1e-9,
                   sum(x["rate"] >= t for t in SWEEPS[-1]), -x["step"], x["prob"]))
        now[i] = public(best)
        out.append({**now[i], "replaces": f'{leg["player"]} {leg["line"]}+ {leg["stat"]}',
                    "slip_odds": american(rest * best["dec"])})
    return out

def pick_safe(data, odds, today, skip, skies=None):
    """Try +100 at every hit-rate tier first; only then try -200."""
    legs, dogs = qualifying(data, odds, today, skip, skies := {} if skies is None else skies)
    for target in TARGETS:
        # hit rate first, rank second: every 100% leg from each position's first group, then
        # second, then third (kickers last) before dropping to 95%, 90%, and so on
        tries = [[x for x in legs if x["step"] <= s and x["rate"] >= t]
                 for t in SWEEPS[-1] for s in (1, 2, 3, 4)]
        found = [b for b in (best_combo(pool, decimal(target)) for pool in tries) if b]
        # widen the pool to get 5 legs before settling for any other size
        best = next((b for b in found if len(b) == MIN_LEGS + 1), found[0] if found else None)
        if best:
                return {"note": weather_note(skies), "date": today, "spreads_checked": dogs is not None, "tier": round(min(x["rate"] for x in best) * 100),
                        "target": target, "same_game": len({x["game"] for x in best}) < len(best),
                        "odds": american(math.prod(x["dec"] for x in best)),
                        "chance": round(math.prod(VIG / x["dec"] for x in best) * 100),
                        "legs": [public(x) for x in best],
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
    log = oddslog.record(odds)
    oddslog.grade(log, data, STATS, norm)
    (ROOT / "site" / "log.json").write_text(json.dumps(oddslog.summary(log), separators=(",", ":")))
    (ROOT / "site" / "rankings.json").write_text(json.dumps(ranking(data)))
    skip = injured()
    OUT.parent.mkdir(exist_ok=True)
    for filename, picker in (("safe.json", pick_safe),):
        path = OUT.parent / filename
        history = json.loads(path.read_text()) if path.exists() else []
        for day in history:
            if day["result"] == "pending":
                grade(day, data)
        skies = {}
        if not any(d["date"] == today for d in history):   # one pick a day, never rewritten
            new = picker(data, odds, today, skip or set(), skies)
            if new:
                new["injuries_checked"] = skip is not None
                history.insert(0, new)
            else:
                print(f"{filename}: no qualifying parlay today.")
        for slip in history:
            d = slip["date"]
            if "backups" not in slip and d in log and any(shares_backfield(data, x["player"], d, x["stat"]) for x in slip["legs"]):
                # that day's logged lines, with stats from before that day only
                before = {**data, "players": [{**p, "g": g} for p in data["players"]
                                              if (g := [r for r in p["g"] if r[0] < d])]}
                lines = {"players": {n: {**e, "date": d, "legs": [x[:3] for x in e["legs"]]} for n, e in log[d].items()},
                         "spreads": odds.get("spreads", {})}
                pool = qualifying(before, lines, d, (skip or set()) if d == today else set(), {})[0]
                slip["backups"] = runners_up(before, slip, pool)
                slip["backups_late"] = d != today      # worked out after that day
            grade({"date": d, "legs": slip.get("backups", [])}, data) if slip.get("backups") else None
        reason = "" if any(d["date"] == today for d in history) else "No parlay met the rules when this ran."
        (ROOT / "site" / "status.json").write_text(json.dumps({"date": today, "reason": reason, "weather": weather_note(skies)}))
        path.write_text(json.dumps(history, indent=1))
        (ROOT / "site" / filename).write_text(json.dumps(history))

if __name__ == "__main__":
    main()
