# Big Papi Ballers NFL Props

NFL player stats (rushing, receiving, QB) with DraftKings odds. Updated daily at 6 AM New York time.

## Publish
1. Create a new **public** GitHub repo, with no files in it.
2. Settings > Pages > Source: **GitHub Actions**.
3. Settings > Secrets and variables > Actions: add `ODDS_API_KEY` (your NFL key).
4. From this folder:

       git init -b main
       git add .
       git commit -m "NFL props"
       git remote add origin https://github.com/<you>/<repo>.git
       git push -u origin main

5. Actions > Update stats > Run workflow (a push alone does not pull odds).

The workflow commits `data/odds.json`, so `git pull` before your next push.

## Run locally
    pip install -r requirements.txt
    python build.py
    python -m http.server -d site 8000

## Notes
- Stats: nflverse (CC BY 4.0), regular season only. Odds: The Odds API.
- Odds are pulled for games on the day of the run, and stop before 490 credits a month.
- Next season: set `SEASON`.

## Reviewing a parlay
Check every leg before betting:
- **Snap share:** a running back under 60% of snaps over the last 3 games is sharing the backfield. For carries and rushing yards he must also have under 60% of the RB carries. The site marks the leg with ⚠ and notes it on the Safe parlay tab. It is a warning only; the pick does not change.
- **Run or pass defense:** Opp def rank is points allowed, so also check what the opponent allows in the leg's own stat.
- **Game script:** an underdog that falls behind usually runs less.
- **Weather:** wind or rain lowers passing and receiving legs.
- **Recent miss:** the pick skips a leg if the player fell short of that line in any of his last 3 games.
