# NBA My Results (NBA phase 3) — Design

**Date:** 2026-12-09 · **Status:** Built 2026-12-09 (branch nba-phase3); first real NBA files pending (§6)
**Builds on:** `2026-10-23-nba-optimizer-design.md` (§6 phase 3), `2026-10-16-my-results-design.md` (NFL My Results — same rules, same look)

## 1. Intent

Nathan wants the 🏀 page's 📒 My Results tab (today a placeholder: "NBA results arrive in phase 3") to answer "how am I doing at NBA?" the same way the NFL tab does, without adding a nightly chore.

**Nathan decided:**
- **Level A + B:** money and finishes come from the one DraftKings entry-history download he already does (it lists every sport). Lineup detail (his players, actual vs. projected, "was this the app's lineup?") is added automatically on any night he *also* downloads a contest's standings. Neither download is required on any given night.
- **Approach 1:** NBA results live in their own files; NFL results files and NFL screens are not changed in behavior. The NFL results screen code is reused for NBA rather than rewritten.

**Success:**
- Dropping an entry-history CSV into Downloads (the existing watcher) fills both the NFL and NBA tabs from the same file.
- Dropping an NBA contest-standings ZIP/CSV into Downloads adds that contest's lineup detail to the NBA tab, even if downloaded a day or more later.
- NBA tab shows: totals (entries, cashes, cash rate, fees, winnings, profit, ROI), by-contest-type breakdown, season / contest-type / lineup-source filters, player history search, and the entry log — the NFL layout.
- Phone is read-only; Mac can edit / add by hand (same as NFL).

## 2. Goals, non-goals, anti-goals

- **Goals:** NBA entries from entry history; NBA lineups + player actuals from standings; NBA build archive so late standings still match; NBA tab rendering via the shared results view.
- **Non-goals (later):** a combined NFL+NBA total; NBA report card / ownership-model fitting from NBA results; charts over time; Showdown.
- **Anti-goals (failure even if it "works"):**
  - Any change to NFL entries, NFL player history, NFL report card, or the NFL My Results screen's behavior.
  - An NBA standings file being imported as NFL (or the reverse), or being silently thrown away.
  - Any DraftKings username in a published file (unchanged privacy rule; `DK_USERNAME` stays in git-ignored `env.txt`).
  - Requiring a download every night.

## 3. Constraints (unchanged from NFL My Results)

No DraftKings login automation — files arrive only through Nathan's downloads. Hosted app is read-only. Saves are atomic and published by the existing publish step. Python 3.12 on Streamlit Cloud. NBA files stay under `nba/` subfolders like the rest of NBA.

## 4. Approaches considered

1. **Separate NBA results files, shared code (chosen).** `data/history/nba/entries.parquet` and `data/history/nba/player_days.parquet`; the NFL results view is parameterized by sport. NFL data untouched; no combined total.
2. **One shared entries file with a `sport` column.** Easier combined total later, but migrates the live NFL season file and every NFL results screen must filter by sport — more risk for no gain now.
3. **A combined NFL+NBA results page.** Dropped: Nathan asked for NBA inside the 🏀 page, and it reworks a working screen.

## 5. Design

### 5.1 Data

- **`data/history/nba/entries.parquet`** (published): same columns and meaning as NFL `entries.parquet` (`nfldfs/entries.py` schema). `contest_type` is one of the NBA contest keys (`nbadfs.config.NBA_CONTEST_TYPES`) or `other`. `slate_date` is the ET game date.
- **`data/history/nba/player_days.parquet`** (published): NBA counterpart of `player_weeks.parquet` — one row per player per **archived build that a standings file was imported for** (not every build, to keep it small): `slate_date, draft_group_id, dk_id, name, position, team, opp, salary, median, floor, ceiling, own_pct, actual_pts, actual_own`. Actuals come only from standings imports (there is no nflverse equivalent; my call — an NBA box-score feed can come later).
- **NBA build archive** (local, git-ignored, `data/processed/nba/archive/`), written by every NBA build:
  - `<date>_<dg>_lineups.parquet` **accumulates** every build's lineups for that slate, tagged `built_at` and de-duplicated — the same rule as NFL's `_archive_lineups` (reuse it), so an entry made from the 2:00 PM *or* 6:30 PM build is still recognized.
  - `<date>_<dg>_pool.parquet` holds the pool from the **latest build made before the slate's first tip** (what Nathan saw when he entered); a build made after the first tip does not overwrite it. If no build happened before the tip, the first build is kept. (My call.)
  - Files older than 60 days are deleted by the build step (my call: covers a late download; about 1 MB a day).
- **NBA downloads on the Mac** are recorded to `data/processed/nba/my_builds.parquet` with `saved_at, slate_date, draft_group_id, players` (NFL's recorder plus the draft group, since NBA has several slates a night). Recorded: 🛠 My Lineup downloads → lineup source "My Lineup build"; ⭐ Recommended downloads of a **re-picked** lineup → "Late-swap re-pick" (re-picks are computed in the app and never archived, so this is the only way to recognize them). Matching uses the player set within the same slate date and draft group. Phone downloads can't be recorded; those entries show "Not from the app" (as NFL). (My call.)

### 5.2 Entry-history import (level A)

- `read_entry_history` gains a `sport` argument (default `"NFL"`, so NFL callers are unchanged) and keeps `Sport == sport` and `Game_Type == Classic`.
- The results step reads each entry-history file once per sport and merges NFL rows into the NFL file and NBA rows into the NBA file. The "skipped N rows" note counts only rows that are neither NFL nor NBA Classic.
- NBA contest types use the same keys as NFL (`NBA_CONTEST_TYPES` shares the NFL keys, with NBA labels such as "Tournament (e.g. Fadeaway, Box Out)"). They are guessed from the contest name with the existing `guess_contest_type` rules, extended with NBA names: Splash → `single_entry`, Fadeaway / Box Out → `tournament`, Mega 8's → `large_tournament`. An unrecognized name gets the same result as NFL does today (blank, editable on the Mac). (My call.)
- Rows without standings show lineup source "No standings imported" (as NFL).

### 5.3 Standings import (level B)

- **Which sport and which slate:** for each standings file, compare its players against (a) the NFL candidate snapshot (today's logic, unchanged) and (b) every NBA archived pool from the 7 days up to the download date. Take the candidate with the highest match share; it must clear the existing `MIN_STANDINGS_MATCH`. Among NBA candidates tied at the top share, pick the **smallest slate** (fewest rows with `playable` true in the archived pool — the NBA pool has this column) — e.g. a Main-slate contest matches both "Main" and a bigger all-day slate 100%, and the tighter fit is the real one; ties after that go to the latest date (my call).
- If the winner is NFL, the existing NFL path runs exactly as today. If NBA: write player actuals into `player_days.parquet`, then read Nathan's entries (rows whose `EntryName` starts with `DK_USERNAME`), match each lineup to the archived pool, set `projected`, and label `lineup_source` against the archived lineups and NBA `my_builds` — reusing `entries.build_entry_rows` / `lineup_source`. Upsert into the NBA entries file keyed by `entry_id`, so a later entry-history file fills money without duplicating.
- If no candidate clears the threshold, the file is set aside in `data/raw/standings/skipped/` with a message naming the best match found (as today), not deleted.
- NBA report card and ownership model are **not** updated (non-goal).

### 5.4 The NBA tab

- `nfldfs_app/view_results.py` `render` is parameterized by a small sport profile: entries frame, player-history frame, contest types and labels, season function, lineup-source list, session-key prefix (`res_` for NFL — unchanged — and `nba_res_` for NBA), and the empty-state text.
- **NBA season** label is the season the date falls in, Oct–Jun, shown as "2026-27" (my call: October 1 starts a season).
- Player history search works the same; for NBA a row is a slate day, and "actual" shows "—" until a standings file for that slate is imported.
- Empty state: "No NBA entries yet. Download your DraftKings entry history (any sport) and your NBA contests appear here. For lineup detail, also download a contest's standings."
- The NBA page's sidebar import status reuses the existing results status line (one results step serves both sports).

### 5.5 Errors and status

- One bad file never blocks others (as today). The refresh checklist (`ui.refresh_items`) reports NBA imports in the same results line, e.g. "imported 1 file(s): NBA 2026-12-08 Main (96% matched)".
- If `DK_USERNAME` is missing, NBA entries still come from entry history; standings add only player actuals (same message as NFL).

## 6. Checked when the first real NBA files arrive

Nathan has no NBA entries yet, so two format facts are assumed from NFL and checked by the builder against the first real files (and noted in the plan's live check): the entry-history `Sport` value is exactly `NBA`, and an NBA standings `EntryId` equals the entry-history `Entry_Key` (as it does for NFL), so the two merge into one row. If either differs, the importer is adjusted then.

## 7. Testing

- Entry history with mixed NFL / NBA / other rows → NFL file gets only NFL rows (byte-identical result to today's NFL-only import for an NFL-only file), NBA file gets NBA rows, skipped count correct.
- Standings routing: an NFL standings file still imports to NFL; an NBA file matches the right day and the smaller of two 100%-matching slates; a file matching neither is set aside with a message.
- Late download: an NBA standings file downloaded 2 days after the slate still matches the archived build; archive pruning keeps 60 days.
- Entry from standings then entry history (and the reverse) merges into one row.
- NBA tab renders totals/filters/entries via AppTest with NBA fixtures; NFL My Results tests pass unchanged.
- Published NBA files contain no username.

## 8. Left to the builder

File/function names beyond those above; how the sport profile is shaped; exact tie-break code; status-message wording within the patterns shown.
