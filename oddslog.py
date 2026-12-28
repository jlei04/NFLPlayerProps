"""Odds log: every DraftKings line pulled, graded after the game, summarized for the site."""
import json
from pathlib import Path

DATA = Path(__file__).parent / "data"
KEEP = 5        # past prices used per line
DECAY = 0.7     # each older price counts this much as much as the one after it

def load():
    return {p.stem[4:]: json.loads(p.read_text()) for p in sorted(DATA.glob("log-*.json"))}

def save(log, days):
    DATA.mkdir(exist_ok=True)
    for day in days:
        (DATA / f"log-{day}.json").write_text(json.dumps(log[day], separators=(",", ":"), sort_keys=True))

def record(odds):
    """One file per game day, so later pulls never overwrite earlier days."""
    log, changed = load(), set()
    for name, o in odds.get("players", {}).items():
        day = log.setdefault(o["date"], {})
        entry = day.get(name, {"legs": []})
        legs = {(x[0], x[1]): x for x in entry["legs"]}
        for stat, line, price in o["legs"]:
            was = legs.get((stat, line))
            if was is None or was[2] != price:
                legs[stat, line] = [stat, line, price] + (was[3:] if was else [])
                changed.add(o["date"])
        day[name] = {"game": o["game"], "legs": list(legs.values())}
    save(log, changed)
    return log

def grade(log, data, stats, norm):
    """Add what the player actually did as a fourth item on each logged leg."""
    col = data["cols"].index
    games = {norm(p["name"]): {r[0]: r for r in p["g"]} for p in data["players"]}
    changed = set()
    for day, players in log.items():
        for name, entry in players.items():
            row = games.get(norm(name), {}).get(day)
            for leg in entry["legs"] if row else []:
                actual = row[col(stats[leg[0]])]
                if leg[3:] != [actual]:          # also picks up stat corrections
                    leg[3:] = [actual]
                    changed.add(day)
    save(log, changed)

def estimate(prices):
    """One American price from past ones (newest first), weighting recent ones more."""
    chance = [-v / (100 - v) if v < 0 else 100 / (v + 100) for v in prices]
    weight = [DECAY ** i for i in range(len(chance))]
    p = sum(c * w for c, w in zip(chance, weight)) / sum(weight)
    american = -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p
    return int(5 * round(american / 5))

def summary(log):
    """Per player: [stat, line, times hit, times graded, estimated price, past [date, price]]."""
    lines = {}
    for day in sorted(log, reverse=True):
        for name, entry in log[day].items():
            for leg in entry["legs"]:
                row = lines.setdefault(name, {}).setdefault((leg[0], leg[1]), [leg[0], leg[1], 0, 0, []])
                if len(leg) > 3:
                    row[2] += leg[3] >= leg[1]
                    row[3] += 1
                if len(row[4]) < KEEP:
                    row[4].append([day, leg[2]])
    return {name: [[*r[:4], estimate([v for _, v in r[4]]), r[4]] for r in rows.values()]
            for name, rows in lines.items()}
