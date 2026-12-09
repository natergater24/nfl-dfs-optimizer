# NFL DFS Lineup Optimizer

Builds DraftKings Classic NFL lineups (the plain Sunday 1:00 PM main slate, plus every other Classic slate that week) for every DraftKings contest type
(Head-to-Head, 50/50, Double Up, Triple Up (3x), Quintuple Up (5x), 10x Multiplier, Single Entry / 3-Max,
Tournament, Large-Field Tournament (e.g. Millionaire Maker)); Showdown and other styles are not supported yet from free data: DraftKings' own salary CSV, nflverse stats
and Vegas lines (The Odds API). Personal use; never logs in to DraftKings or enters contests.

## Setup
1. `./py -m pip install -r requirements.txt` (`./py` = system Python 3.14)
2. Copy `env.txt.example` to `env.txt` and add `ODDS_API_KEY`
3. `./py -m pytest -q`

## Weekly use
Everything runs on a schedule; see `USER_MANUAL.md` for the plain-language weekly guide.
- Hosted copy (phone): https://nfl-dfs-optimizer.streamlit.app/
- Local app: `bash launch.sh` then open http://localhost:8502 (or the Desktop launcher, `~/Desktop/Launch_NFL_DFS.command`, made by `scripts/make_desktop_launcher.sh`)
- Stages, each runnable with `./py run_pipeline.py --stage <name>`: `tuesday`, `thursday`, `sunday`,
  `sunday_late`, `refresh`, `results`, `build`, `nba`
- If DraftKings blocks the automatic download: add `--salary-csv ~/Downloads/DKSalaries.csv`

Outputs land in `data/published/` (lineups, swaps, player pool, upload CSV, run status). `thursday`, `sunday`,
`sunday_late` and `refresh` build the main slate, publish, then build every other Classic slate this week
(Thanksgiving, Sun-Mon, Early Only…) into `data/published/nfl_slates/<draft_group_id>/` (5,000 sims, 40 candidates;
2,000 sims published) and publish again. The NFL page's **Slate** picker switches between them. The app's Refresh
button allows up to an hour. A "What refreshed" checklist under "Last refreshed" shows each step's result.
If the hosted app misbehaves after a code change: Streamlit Cloud, Manage app, Reboot app.

`data/published/dk_upload_recommended.csv` has one row per contest type, in this order: Head-to-Head,
50/50, Double Up, Triple Up (3x), Quintuple Up (5x), 10x Multiplier, Single Entry / 3-Max, Tournament, Large-Field Tournament (e.g. Millionaire Maker).
Upload only the row(s) you want (plus the header) to DraftKings.

My Results tab: your contest entries (place, points, winnings, which app lineup) filled from exported standings
plus fees and winnings from DraftKings' entry-history download (typing is the fallback), and per-player history. Needs `DK_USERNAME` in `env.txt`; usernames are never published. Standings and entry-history downloads import automatically and are moved out of Downloads into `data/raw/standings/` and `data/raw/entry_history/`.
Every build of a slate is archived in `data/processed/slate_lineups/`, so entries from any build are recognized.
The `tuesday` stage fills nflverse actual points and publishes them. Season filter = NFL season (January slates
belong to the prior season). Unknown contest types show "Type not set". Spec:
`docs/superpowers/specs/2026-10-16-my-results-design.md`.

## NBA (phases 1, 2 and 3 built)
The 🏀 NBA page builds DraftKings Classic NBA lineups for each slate (Main / Night / Late Night): player pool,
Recommended lineup with swaps, My Lineup builder and Tweak & Rebuild. It runs automatically at 2:00 PM and
6:30 PM ET on NBA days: `./py run_pipeline.py --stage nba`. Spec: `docs/superpowers/specs/2026-10-23-nba-optimizer-design.md`.
Phase 2 (games list with started games grayed, refresh warning, "Re-pick open games" late swap; plan `docs/superpowers/plans/2026-10-25-nba-phase2.md`) was added on 2026-12-08. NBA My Results (phase 3: season/contest-type/slate filters, standings import; spec `docs/superpowers/specs/2026-12-09-nba-my-results-design.md`) was added 2026-12-09. The 2:00 PM and 6:30 PM runs are the `nba_afternoon` / `nba_evening` LaunchAgents (installed).

Injuries (NFL and NBA): DraftKings tags plus Sleeper/ESPN news, a game-level "leans in / leans out" reading,
questionable players at 85% (with 15% sit-out sims), never-recommend rules, an Injury watch box with backups (best 1:1 first, plus a two-player rework when it is at least 0.5 points better),
and an injured-only filter. Injury news has a 120-second run budget and an ESPN roster fallback for missing ids. Scheduled runs keep the Mac awake with `caffeinate -dimsu` (works on battery; a closed lid on battery still sleeps). Spec: `docs/superpowers/specs/2026-10-29-injury-news-design.md`.

## How it works
Spec: `docs/superpowers/specs/2026-10-11-nfl-dfs-optimizer-design.md`.
Vegas implied totals → expected team volume → player shares → 10,000 correlated game
simulations → floor/median/ceiling + estimated ownership → integer-programming optimizer
builds ~150 candidates per strategy → each contest type picks the candidate with the best
simulated result against an ownership-weighted field.
