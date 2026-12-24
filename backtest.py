"""Replay past game days using only earlier data, and compare rule changes.

No past odds are used, so this measures how often legs hit, not profit.
Injuries and the underdog filter are not modelled.
Run:  python build.py && python backtest.py
"""
import json, math
import parlay as p

LADDER = {"CAR": range(5, 26), "RUSH YDS": range(15, 151, 5), "REC": range(2, 11),
          "REC YDS": range(15, 151, 5), "PASS YDS": range(150, 351, 10)}
BASE = dict(hit=0.90, l10=p.MIN_L10, buffer=p.MIN_BUFFER, starts=p.MIN_STARTS, games=p.MIN_GAMES)
VARIANTS = {"current rules": {}, "100% season only": {"hit": 1.0}, "bigger buffer (1.5)": {"buffer": 1.5},
            "smaller buffer (0.5)": {"buffer": 0.5}, "all of last 10": {"l10": 1.0},
            "no starter rule": {"starts": 0}}

def replay(data, rule):
    col = data["cols"].index
    p.MIN_STARTS = rule["starts"]
    results = []
    for day in sorted({r[0] for x in data["players"] for r in x["g"]}):
        past = [{**x, "g": [r for r in x["g"] if r[0] < day]} for x in data["players"]]
        past = [x for x in past if x["g"]]
        ok = {x["name"] for x in p.ranking({**data, "players": past}) if x["eligible"]}
        now = {x["id"]: next((r for r in x["g"] if r[0] == day), None) for x in data["players"]}
        for x in past:
            if x["name"] not in ok or not now[x["id"]] or len(x["g"]) < rule["games"]:
                continue
            for stat, ladder in LADDER.items():
                v = [r[col(p.STATS[stat])] for r in x["g"]]
                n, avg = len(v), sum(v) / len(v)
                sd = math.sqrt(sum((q - avg) ** 2 for q in v) / n) or 1
                lines = [l for l in ladder
                         if (avg - l) / sd >= rule["buffer"] and sum(q >= l for q in v) / n >= rule["hit"]
                         and sum(q >= l for q in v[:10]) / len(v[:10]) >= rule["l10"]]
                if lines:   # test the highest line that passes, the hardest one
                    results.append((day, x["name"], stat, max(lines), now[x["id"]][col(p.STATS[stat])]))
    return results

def main():
    data = json.loads((p.ROOT / "site" / "data.json").read_text())
    saved = p.ROOT / "data" / "safe.json"
    for d in json.loads(saved.read_text()) if saved.exists() else []:
        p.grade(d, data)
        print(f"Saved pick {d['date']}: {d['result']}")
        for l in d["legs"]:
            print(f"  {l['player']} {l['line']}+ {l['stat']}: got {l.get('actual')} (record was {l['record']})")
    print(f"\n{'rules':22}{'legs':>6}{'hit rate':>10}{'4 legs':>8}")
    for name, change in VARIANTS.items():
        res = replay(data, {**BASE, **change})
        rate = sum(r[4] >= r[3] for r in res) / len(res) if res else 0
        print(f"{name:22}{len(res):6}{rate:10.1%}{rate ** 4:8.0%}")
        if name == "current rules":
            by = {s: [r[4] >= r[3] for r in res if r[2] == s] for s in LADDER}
    print("\nCurrent rules by stat:", {s: f"{sum(v)}/{len(v)}" for s, v in by.items() if v})

if __name__ == "__main__":
    main()
