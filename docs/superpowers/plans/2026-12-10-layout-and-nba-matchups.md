# Page Header Layout + NBA Matchup Ratings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** (1) Re-order the top of both the 🏈 NFL and 🏀 NBA pages as Nathan asked; (2) show a colored NBA "Matchup" rating (opponent + defense-vs-position rank) like NFL's.

**Architecture:** Layout is a Streamlit re-arrangement of `nfl_page.py` and `nbadfs_app/views.py` with no behavior change. Matchups add `nbadfs/matchups.py` (ESPN player box scores → points allowed by each defense to guards/forwards/centers, last 10 games, ranked), called from the NBA build so the published pool carries matchup columns; the app renders them with the NFL color helpers.

**Tech Stack:** Python 3.14 local / 3.12 hosted, pandas, Streamlit 1.58 (AppTest), pytest via `./py -m pytest`.

**Spec:** No spec file — both designs were approved in chat on 2026-12-10 and are recorded verbatim below.

**Nathan's layout request (verbatim intent):** "put the title (NFL DFS Lineups) centered on the very top. next do last refreshed right below it, with the refresh button right next to it. put the dropdown with everything refreshed and the checklist right next to it on this same row as well. then change the single select slate selection to be either next to or on top of the contest type selections too." — on **both** tabs.

**Approved matchup design:** last 10 games per defense; ESPN position groups G/F/C; DK PG/SG→G, SF/PF→F, C→C, multi-position uses the first listed; rank 1–30 per group, 1st = allows the most = easiest; NFL labels/colors (Great/Good/Neutral/Tough/Very tough, green→red); shown in ⭐ Recommended, 🛠 My Lineup, the player pool (replaces the plain Opp column) and swap lines; refreshed once a day (2:00 PM build); a failed download shows plain "vs BOS" and never fails the build; display-only (projections unchanged); NBA player history picks up the tag for new slates.

## Global Constraints

- No behavior change beyond what is listed: same widgets, same session-state keys, same buttons and their actions, same messages — only positions change in Task 1.
- Hosted app is read-only (`data.is_hosted()`); hosted shows "🔄 Get latest" where the Mac shows the refresh button.
- New code runs on Python 3.12. NBA session keys start with `nba_`.
- No network calls in tests. Never read env.txt.
- NFL pages, NFL data and NFL matchup code (`nfldfs/matchups.py`) are not changed by Tasks 2–3 (reuse its `matchup_color` / `matchup_label` / `_ordinal` helpers by import).

## Review Focus

1. **Hosted copy** (no refresh button, "🔄 Get latest" instead) → header row still lays out with Get latest in the button spot → Task 1 `test_nba_header_hosted_get_latest` / `test_nfl_header_hosted_get_latest`.
2. **NBA page with no published slate** (off day) → centered title, refresh row and status still shown; My Results still shown → Task 1 `test_nba_header_without_slate`.
3. **ESPN and DraftKings team codes differ** (GS/GSW, NO/NOP, NY/NYK, SA/SAS, UTAH/UTA, WSH/WAS, PHX/PHO) → every DK team gets a rating → Task 2 `test_espn_codes_map_to_dk`.
4. **A pool built before this change** (no matchup columns) → app shows "vs OPP" with no color, no crash → Task 3 `test_old_pool_without_matchup_columns`.
5. **Box-score download fails** → build succeeds, pool has no rating, step message has a WARNING → Task 2 `test_build_without_boxscores_warns`.

---

### Task 1: Header layout on both pages

**Files:** Modify `nfl_page.py`, `nbadfs_app/views.py` (`render`, `_sidebar`); Test `tests/test_pages.py` (NFL), `tests/nba/test_app.py`.

**Layout, top to bottom, both pages:**
1. Title centered: `st.markdown("<h1 style='text-align:center'>NFL DFS Lineups</h1>", unsafe_allow_html=True)` (NBA: "NBA DFS Lineups"). Flash/success/error messages go directly under the title.
2. One row, `st.columns([5, 2, 4], vertical_alignment="center")`: (a) the existing "**Last refreshed: …** · age · next automatic refresh/build: …" line; (b) the refresh button — Mac: NFL "⟳ Refresh data now" (key `refresh`), NBA "⟳ Refresh NBA now" (key `nba_refresh`, moved out of the sidebar); hosted: "🔄 Get latest" (keys `get_latest` / `nba_get_latest`, moved out of the NBA sidebar); (c) `ui.refresh_status(...)` (the "✅ Everything refreshed" expander with the checklist).
3. One row: **Slate** selectbox next to **Classic contest type** selectbox (`st.columns([3, 3, 1])`, third column = the "ℹ️ Key" popover, moved out of the NBA sidebar). The slate control becomes `st.selectbox` with the same options, same key (`nfl_slate` / `nba_slate`), same default and the same slate-change logic. NFL shows the Slate selectbox only when other slates exist (as today); NBA always shows it (as today) and the "Not built yet: …" caption goes under it.
4. Then, unchanged in content: NFL's "Game style: Classic · … games · $50,000 cap" line; hosted info box; failed-run error; NBA games list, stale/rebuilt warnings, "previous day's slates" warning; then the tabs.
- NBA sidebar keeps "### 🏀 NBA DFS", the hosted caption and the slate stats caption; the refresh/Get latest button and Key popover move to the main page.
- NBA off-day branch (no published slate): title, then the refresh row (line (a) shows "Next automatic build: …"), then the existing info/warning, then 📒 My Results.

- [ ] **Step 1: Tests** — `test_nfl_header_order` (AppTest: first markdown element contains the centered title; the refresh button and the "Everything refreshed" expander exist; slate and contest selectboxes exist with keys `nfl_slate`, `contest_label` when other slates exist); `test_nfl_header_hosted_get_latest`; `test_nba_header_order` (keys `nba_slate`, `nba_contest_label` are selectboxes; `nba_refresh` button on the main page, not in the sidebar); `test_nba_header_hosted_get_latest`; `test_nba_header_without_slate`. Existing tests that select the slate via `st.radio` move to the selectbox (only change allowed to existing tests).
- [ ] **Step 2–4:** fail → implement → `./py -m pytest -q` all pass.
- [ ] **Step 5:** Commit `"Pages: centered title, refresh row, slate beside contest type (NFL and NBA)"`.

### Task 2: NBA defense-vs-position ratings in the build

**Files:** Create `nbadfs/matchups.py`, `tests/nba/test_matchups.py`; Modify `nbadfs/build.py` (`build_slate` gains `dvp: pd.DataFrame | None = None`), `run_pipeline.py` (`step_nba_stats_if_missing` downloads box scores; `step_nba_build` passes them), `nbadfs/results.py` (`player_day_rows` copies `mu_label`/`mu_color` when present).

**Interfaces — Produces:**
- `BOX_URL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_player_boxscores/player_box_{year}.parquet"`; `download_boxscores(year, dest_dir, session=None) -> Path` (same caching/age rules as `nbadfs.stats.download_season`, file `player_box_{year}.parquet`; season year = the year the season ends, same as season stats).
- `ESPN_TO_DK = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS", "PHX": "PHO"}` (others identical; must cover every value of `nbadfs.vegas.TEAM_ABBR`).
- `N_GAMES = 10`; `GROUP_OF = {"PG": "G", "SG": "G", "SF": "F", "PF": "F", "C": "C"}`.
- `defense_vs_position(box: pd.DataFrame, n_games: int = N_GAMES) -> pd.DataFrame[defense, group, allowed, ratio, rank]` — rows with `did_not_play` false and minutes > 0; DK points per player-game with `nbadfs.rules.dk_points` **plus** real DD/TD bonuses (+1.5 double-double, +3 triple-double); sum per (opponent, game, ESPN position); per defense keep its last `n_games` games; `allowed` = mean; `ratio` = allowed / league mean for that group; `rank` 1 = most allowed (`method="min"`).
- `add_matchups(pool, dvp) -> pd.DataFrame` — adds `mu_group` (first DK position → GROUP_OF), `mu_rank` (int, NaN if missing), `mu_ratio`, `mu_label` (`nfldfs.matchups.matchup_label`), `mu_color` (`matchup_color`), `mu_text` = `f"{label} · {ordinal(rank)}-easiest for {group}"`; missing rating → `mu_label = ""`, `mu_color = ""`, `mu_text = ""`.
- Box download failure or empty box → `dvp=None` → pool without ratings; step message gains `"; WARNING: matchup ratings unavailable (<ErrorType>)"`.

- [ ] **Step 1: Tests** — `test_dvp_ranks_most_allowed_first` (small synthetic box: defense A allows more to guards → rank 1 for G); `test_dvp_uses_last_n_games`; `test_dk_points_bonus` (a 10/10/10 line gets +3); `test_espn_codes_map_to_dk`; `test_add_matchups_text_and_colors` (PG/SG player → group G, text "Good · 8th-easiest for G" form); `test_build_without_boxscores_warns`; `test_player_day_rows_copy_matchup`.
- [ ] **Step 2–4:** fail → implement → full suite passes.
- [ ] **Step 5:** Commit `"NBA: defense-vs-position matchup ratings in the build"`.

### Task 3: Show NBA matchups in the app

**Files:** Modify `nbadfs_app/views.py` (`lineup_table`, `pool_table`, swap lines, `KEY_MARKDOWN`), Test `tests/nba/test_app.py`.

**Interfaces — Consumes:** Task 2 pool columns. **Produces:**
- `lineup_table`: a **Matchup** column right after Team: `"vs {opp} · {mu_text}"`, background from `mu_color` via `nfldfs_app.ui._matchup_css`; `"vs {opp}"` and no color when `mu_text` is empty or the columns are absent.
- `pool_table`: **Matchup** replaces **Opp**, same rendering.
- One-player swap lines show the same colored tag for the incoming player (as NFL `ui.swap_line`).
- `KEY_MARKDOWN` gains: "**Matchup** — DraftKings points the opponent allowed to that position group (guards / forwards / centers) over its last 10 games; 1st-easiest = allows the most."

- [ ] **Step 1: Tests** — `test_lineup_table_matchup_column`; `test_pool_table_matchup_replaces_opp`; `test_old_pool_without_matchup_columns`; `test_swap_line_matchup_tag`.
- [ ] **Step 2–4:** fail → implement → full suite passes.
- [ ] **Step 5:** Commit `"NBA page: colored matchup column with defense rank"`.

### Task 4: Docs, browser check, merge (controller)

- [ ] USER_MANUAL (header layout both pages; NBA Matchup column and how the rank works), claude-context dated section, README if it lists NBA features. Browser check both pages (Mac and hosted-style), rebuild today's NBA slate locally in the worktree without publishing to see real ratings. Ask Nathan before merge + push; remind him to reboot the hosted app.
