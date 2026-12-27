"""Download NFL weekly player stats, load them into SQLite, export JSON for the site."""
import io, json, os, sqlite3, sys, urllib.request
from pathlib import Path
import pandas as pd

SEASON = int(os.getenv("SEASON", "2026"))   # named by start year
BASE = "https://github.com/nflverse/nflverse-data/releases/download"
ROOT = Path(__file__).parent
POSITIONS = {"QB", "RB", "FB", "WR", "TE", "K"}
STATS = ["car", "ryd", "rtd", "rec", "tgt", "reyd", "retd", "pyd", "td", "fg"]

def read(path):
    with urllib.request.urlopen(f"{BASE}/{path}", timeout=120) as r:
        return pd.read_parquet(io.BytesIO(r.read()))

def load():
    w = read(f"stats_player/stats_player_week_{SEASON}.parquet")
    snaps = read(f"snap_counts/snap_counts_{SEASON}.parquet")
    people = read("players/players.parquet")
    sched = read("schedules/games.parquet")

    w = w[(w.season_type == "REG") & w.position.isin(POSITIONS)]
    num = lambda c: w[c].fillna(0).astype(int)
    games = pd.DataFrame({
        "game_id": w.game_id, "player_id": w.player_id, "player": w.player_display_name,
        "pos": w.position, "team": w.team, "opp": w.opponent_team,
        "car": num("carries"), "ryd": num("rushing_yards"), "rtd": num("rushing_tds"),
        "rec": num("receptions"), "tgt": num("targets"), "reyd": num("receiving_yards"),
        "retd": num("receiving_tds"), "pyd": num("passing_yards"),
        "td": num("rushing_tds") + num("receiving_tds") + num("special_teams_tds"),
        "fg": num("fg_made")})

    # A player who was on the field but recorded nothing has no stats row.
    # Add a zero row, or hit rates would look better than they are.
    s = snaps[(snaps.game_type == "REG") & ((snaps.offense_snaps > 0) | ((snaps.position == "K") & (snaps.st_snaps > 0))) & snaps.position.isin(POSITIONS)]
    ids = people.dropna(subset=["pfr_id", "gsis_id"]).drop_duplicates("pfr_id").set_index("pfr_id").gsis_id
    s = s.assign(player_id=s.pfr_player_id.map(ids)).dropna(subset=["player_id"])
    have = set(zip(games.game_id, games.player_id))
    s = s[[(g, p) not in have for g, p in zip(s.game_id, s.player_id)]]
    zeros = pd.DataFrame({"game_id": s.game_id, "player_id": s.player_id, "player": s.player,
                          "pos": s.position, "team": s.team, "opp": s.opponent,
                          **{k: 0 for k in STATS}})
    games = pd.concat([games, zeros], ignore_index=True)

    # share of offensive snaps, used to tell who is starting
    pct = snaps.assign(player_id=snaps.pfr_player_id.map(ids)).dropna(subset=["player_id"])
    share = dict(zip(zip(pct.game_id, pct.player_id), pct.offense_pct.fillna(0)))
    games["snap"] = [round(share.get(k, 0) * 100) for k in zip(games.game_id, games.player_id)]

    info = sched.drop_duplicates("game_id").set_index("game_id")
    pa, rank = defense(sched)
    games["opp_pa"] = games.opp.map(pa)
    games["opp_rank"] = games.opp.map(rank)
    games["date"] = games.game_id.map(info.gameday)
    games["home"] = (games.team == games.game_id.map(info.home_team)).astype(int)
    if games.empty:
        sys.exit("No rows returned; keeping the previous site.")
    if games.duplicated(["game_id", "player_id"]).any():
        sys.exit("Duplicate player-game rows; check the source.")
    return games

def defense(sched):
    """Each team's points allowed per game this season, and its rank (1 = fewest)."""
    done = sched[(sched.season == SEASON) & (sched.game_type == "REG")].dropna(subset=["home_score", "away_score"])
    allowed = pd.concat([pd.DataFrame({"team": done.home_team, "pts": done.away_score}),
                         pd.DataFrame({"team": done.away_team, "pts": done.home_score})])
    pa = allowed.groupby("team").pts.mean().round(1)
    return pa, pa.rank(method="min").astype(int)

def main():
    games = load()
    with sqlite3.connect(ROOT / "nfl.db") as db:
        games.to_sql("player_games", db, if_exists="replace", index=False)
        db.execute("CREATE UNIQUE INDEX ix_pg ON player_games(game_id, player_id)")
    players = []
    for pid, g in games.sort_values("date", ascending=False).groupby("player_id"):
        first = g.iloc[0]
        players.append({"id": pid, "name": first.player, "team": first.team, "pos": first.pos,
            "g": [[r.date, r.opp, int(r.home)] + [int(getattr(r, k)) for k in STATS + ["snap"]]
                  + [float(r.opp_pa), int(r.opp_rank)]
                  for r in g.itertuples()]})
    data = {"season": SEASON, "through": games.date.max(),
            "cols": ["date", "opp", "home", *STATS, "snap", "opp_pa", "opp_rank"], "players": players}
    (ROOT / "site" / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    print(f"{len(games)} rows, {len(players)} players, through {data['through']}")

if __name__ == "__main__":
    main()
