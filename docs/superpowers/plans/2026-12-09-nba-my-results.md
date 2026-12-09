# NBA My Results (NBA phase 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fill the 🏀 page's 📒 My Results tab from DraftKings entry-history downloads (money, finishes) and, when Nathan also downloads a contest's standings, his NBA lineups and player actuals — plus a slate filter there and a picker note for unbuilt slates.

**Architecture:** NBA results live in their own files under `data/history/nba/`. NFL helpers in `nfldfs/entries.py` stay NFL by default and gain optional parameters; NBA-specific lineup parsing lives in a new `nbadfs/results.py`. The single results step routes each downloaded file to NFL or NBA. The NFL results view (`nfldfs_app/view_results.py`) is parameterized by a sport profile and reused for NBA.

**Tech Stack:** Python 3.14 local / 3.12 hosted, pandas, Streamlit 1.58 (AppTest for UI tests), pytest via `./py -m pytest`.

**Spec:** `docs/superpowers/specs/2026-12-09-nba-my-results-design.md` (approved 2026-12-09). Nathan's additions at plan time: a **slate filter** in NBA My Results, and the NBA **Slate picker always visible** (it already is — lock with a test) with a note listing today's slates that aren't built.

## Global Constraints

- NFL behavior unchanged: NFL `entries.parquet`, `player_weeks.parquet`, report card, ownership model, NFL My Results screen and its session keys (`res_season`, `res_type`, `res_source`, `ph_player`, `ph_scope`, `fee_{id}`, `win_{id}`, `type_{id}`, `save_{id}`) behave exactly as before. Every existing test passes unmodified except where a task says otherwise.
- No DraftKings username in any published file (`data/published`, `data/history`). `DK_USERNAME` is read only via `config.dk_username()` from git-ignored `env.txt`; never read or print env.txt.
- No DraftKings login automation; files arrive only via Nathan's downloads (existing `~/Downloads` watcher / results step).
- Hosted app is read-only; editing (✏️ edit, ➕ add) is Mac-only, as NFL.
- Saves are atomic (`atomic_write_parquet` / `atomic_write_text`); publishing uses the existing publish step (it already publishes all of `data/history`).
- NBA files live under `nba/` subfolders. Dates are America/New_York game dates (`slate_date` = ISO date).
- New code must run on Python 3.12 (no 3.13+ syntax or stdlib).
- Session keys on the NBA page start with `nba_`.
- Money shown as full dollars (`$7,500`), "Classic" labels, as NFL.

## Review Focus

1. **An NBA standings file downloaded on a day an NFL slate also exists** (e.g. Sunday) must import as NBA, not be set aside as "wrong contest" by the NFL matcher → Task 3 `test_nba_standings_routed_even_when_nfl_snapshot_exists`.
2. **An entry-history file holding only NFL rows** must leave NFL results exactly as today's importer would → Task 3 `test_entry_history_nfl_only_unchanged`.
3. **Two same-night NBA slates both contain every player in the standings** (Main inside an all-day slate) → the smaller slate wins → Task 3 `test_pick_slate_prefers_smallest_full_match`.
4. **A lineup player isn't in the archived pool** (late DK addition / name mismatch) → the entry is still saved, `projected` NaN, source "Not from the app" → Task 1 `test_nba_entry_with_unknown_player_kept`.
5. **Hosted app before any NBA history exists** (no `data/history/nba/` folder) → NBA My Results shows the empty-state text, no exception → Task 4 `test_nba_results_empty_state_without_files`.

---

### Task 1: NBA entry helpers (entry history by sport, NBA lineups)

**Files:**
- Modify: `nfldfs/entries.py` (`TYPE_KEYWORDS`, `read_entry_history`, `lineup_source`, `type_label`, `summary_by_type`)
- Create: `nbadfs/results.py`
- Test: `tests/test_entry_history.py` (add), `tests/nba/test_results_nba.py` (new)

**Interfaces — Produces:**
- `entries.read_entry_history(path, sport: str = "NFL") -> tuple[pd.DataFrame, int]` — keeps `Sport == sport` and `Game_Type == Classic`; the int counts rows that are neither NFL nor NBA Classic (`ENTRY_HISTORY_SPORTS = ("NFL", "NBA")`). Same columns as today.
- `TYPE_KEYWORDS` gains `("splash", "single_entry")`, `("fadeaway", "tournament")`, `("box out", "tournament")`, `("mega 8", "large_tournament")`.
- `entries.lineup_source(ids, slate_lineups, my_builds=None, prefer="", types: dict | None = None) -> str` — `types` defaults to NFL `CONTEST_TYPES` (labels). If `my_builds` has a `kind` column and the matching row's kind is `"repick"`, return `"Late-swap re-pick"`; otherwise `"My Lineup build"` as today.
- `entries.type_label(key, types: dict | None = None)`, `entries.summary_by_type(entries, types: dict | None = None)` — `types` defaults to NFL.
- `nbadfs/results.py`:
  - `NBA_SLOT_RE` matching slots `PG|SG|SF|PF|C|G|F|UTIL`; `parse_lineup(text) -> list[tuple[str, str]]` (slot, name) for DK's NBA standings `Lineup` string, e.g. `"C Nikola Jokic F Jayson Tatum G ... PF ... PG ... SF ... SG ... UTIL ..."`.
  - `match_lineup_ids(pairs, pool) -> list[int | None]` — name match via `normalize_name` and slot eligibility from `nbadfs.rules.SLOT_POSITIONS[slot] & set(pool.positions.split("/"))`.
  - `build_entry_rows(mine, pool, slate_lineups, my_builds, slate_date, contest_id, contest=None) -> pd.DataFrame` — the NBA twin of `entries.build_entry_rows`: 8 slots, `projected` = sum of `median` only when all 8 matched, `lineup_source(..., types=NBA_CONTEST_TYPES)`; returns `ENTRY_COLUMNS` frame via `entries._coerce`.

- [ ] **Step 1: Tests** (`tests/test_entry_history.py`): `test_entry_history_by_sport` — a CSV with 2 NFL Classic, 3 NBA Classic, 1 NBA Showdown, 1 NHL row → `read_entry_history(p)` returns 2 rows and other=2; `read_entry_history(p, "NBA")` returns 3 rows and other=2. `test_nba_contest_keywords` — `guess_contest_type("NBA $5 Splash [Single Entry]")=="single_entry"`, `"NBA $20K Fadeaway"`→`"tournament"`, `"NBA $1M Mega 8's"`→`"large_tournament"`.
  (`tests/nba/test_results_nba.py`): `test_parse_nba_lineup` (8 pairs in DK order, names with spaces and suffixes like "Jr." kept); `test_match_lineup_ids_uses_slot_eligibility` (two players named alike, only the one eligible for the slot is chosen); `test_nba_build_entry_rows_projected_and_source` (lineup equal to archived rank-0 of `single_entry` → `"Recommended Single Entry / 3-Max Tournament (e.g. Splash)"`, `projected` = sum of 8 medians); `test_nba_entry_with_unknown_player_kept` (one name absent → row kept, `projected` NaN, `"Not from the app"`); `test_repick_build_labeled` (my_builds row kind `"repick"` matching → `"Late-swap re-pick"`; kind `"my_lineup"` → `"My Lineup build"`).
- [ ] **Step 2:** Run `./py -m pytest tests/test_entry_history.py tests/nba/test_results_nba.py -q` → new tests FAIL.
- [ ] **Step 3:** Implement as in Interfaces. Use the NBA fixture pool from `tests/nba/slate_fixture.py` where possible.
- [ ] **Step 4:** Run `./py -m pytest -q` → all pass (baseline 557 + new).
- [ ] **Step 5:** Commit `"NBA results: entry history by sport, NBA lineup parsing and entry rows"`.

### Task 2: NBA build archive and contest → slate map

**Files:**
- Modify: `run_pipeline.py` (`step_nba_salaries`, `step_nba_build`), `nbadfs/config.py`
- Test: `tests/test_run_pipeline.py` (add, NBA section)

**Interfaces — Produces:**
- `nba_config.ARCHIVE_NBA = PROCESSED_NBA / "archive"`; `nba_config.HISTORY_NBA = <nfl HISTORY> / "nba"`; `nba_config.ARCHIVE_DAYS = 60`.
- Per build of slate `dg` on `day`, in `ARCHIVE_NBA`:
  - `<day>_<dg>_lineups.parquet` — appended with `built_at` via the existing `_archive_lineups(lineups, path, built_at)`.
  - `<day>_<dg>_pool.parquet` — written when no pool file exists yet, or when this build's `built_at_utc` (ET) is **before** the slate's first tip (earliest `tip` in meta `games`); a post-tip build never replaces an existing file.
  - `<day>_<dg>_meta.json` — `{"slate_date", "draft_group_id", "name", "start"}`.
  - Files whose `<day>` is more than `ARCHIVE_DAYS` before `day` are deleted at the end of `step_nba_build`.
- `step_nba_salaries` appends lobby contests for each slate (`nfldfs.dk_salaries.lobby_contests(lobby, dg)`) to `HISTORY_NBA / "contests.parquet"` with columns `contest_id, draft_group_id, slate_date, slate_name, contest_name, entry_fee`, de-duplicated on `contest_id` (keep last). Public lobby data only — no usernames. A failure here is a warning in the step message, never a failed step.

- [ ] **Step 1: Tests:** `test_nba_build_archives_lineups_and_pool` (two builds before tip → lineups has both `built_at`s, pool is the second); `test_nba_post_tip_build_keeps_pre_tip_pool` (third build after first tip → pool unchanged, lineups appended); `test_nba_archive_prunes_old_days` (a 61-day-old archive file is deleted, a 59-day-old one kept); `test_nba_salaries_saves_contest_slate_map` (fake lobby with contests on two dgs → rows with right `slate_name`, re-run doesn't duplicate). Use the existing NBA pipeline test fakes in `tests/test_run_pipeline.py`.
- [ ] **Step 2:** Run them → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `./py -m pytest -q` → all pass.
- [ ] **Step 5:** Commit `"NBA: archive each build for results matching; save contest → slate map"`.

### Task 3: Results step routes files to NFL or NBA

**Files:**
- Modify: `run_pipeline.py` (`_import_entry_history`, `_import_standings`, new `_import_nba_standings`, `_import_my_nba_entries`), `nbadfs/results.py`
- Test: `tests/test_run_pipeline.py`, `tests/nba/test_results_nba.py`

**Interfaces — Consumes:** Task 1 helpers; Task 2 archive layout and `contests.parquet`. **Produces:**
- `nbadfs/results.py`:
  - `archived_candidates(archive_dir, as_of: dt.date, days: int = 7) -> list[tuple[str, int, Path]]` — `(slate_date, dg, pool_path)` for archived pools dated `as_of - days … as_of`.
  - `pick_slate(standings, candidates) -> tuple[str, int, float] | None` — highest `nfldfs.results.match_share`; ties at the top share → fewest `playable` rows, then latest date; `None` if no candidates.
  - `player_day_rows(pool, slate_date) -> pd.DataFrame` in `nfldfs.player_history.PW_COLUMNS` with `position` = `positions`, `mu_label = ""`, `mu_color = ""`, only rows where `nfldfs.player_history.projected(pool)` is true.
- `data/history/nba/player_days.parquet` (PW_COLUMNS) — rows for the matched slate upserted with `player_history.upsert_slate`, actuals via `player_history.set_actuals`. (Plan decision: reuse the NFL schema so `ph.search` works unchanged; dk_ids are unique per draft group, so no draft-group column is needed.)
- `data/history/nba/entries.parquet` — `ENTRY_COLUMNS`; entry-history NBA rows via `entries.merge_entry_history`, standings entries via `entries.upsert_entries`.
- Routing in `_import_standings` for each file: NFL candidate = today's `latest_slate_snapshot` (may be None) and its share; NBA candidate = `pick_slate(standings, archived_candidates(ARCHIVE_NBA, min(today, downloaded)))`. The higher share wins if ≥ `results.MIN_STANDINGS_MATCH`; the NFL path then runs exactly as today. Neither clears → set aside in `data/raw/standings/skipped/` with "best match: NBA 2026-12-08 Main 41%" (or NFL) in the message. The NBA path does not touch `results.parquet`, `report_card.json` or the ownership model.
- NBA entries from standings: `_import_my_nba_entries(f, pool, slate_date, dg)` — same username handling and messages as `_import_my_entries`; contest name/fee from `HISTORY_NBA/contests.parquet`; archived lineups from Task 2; my_builds from `PROCESSED_NBA / "my_builds.parquet"` filtered to the same `slate_date` and `draft_group_id`. It also upserts `contest_id → draft_group_id, slate_date, slate_name` into `contests.parquet` (name from the archived `_meta.json`).
- `_import_entry_history` reads each file for NFL into the NFL path and for NBA into `HISTORY_NBA / "entries.parquet"`; message `"entry history: NFL 3 updated, 1 new; NBA 0 updated, 2 new (1 other row skipped)"`. If a file has no NBA rows, the NBA file is not created.
- Results message for an NBA standings import: `"imported 1 file(s): NBA 2026-12-08 Main (96% matched); 2 of your entries"`.

- [ ] **Step 1: Tests:** `test_pick_slate_prefers_smallest_full_match`; `test_pick_slate_none_without_candidates`; `test_entry_history_nfl_only_unchanged` (NFL-only CSV → NFL entries.parquet equal to what the pre-change importer produced (build the expected frame with `read_entry_history(p)` + `merge_entry_history`), no NBA file created); `test_entry_history_splits_sports` (mixed CSV → NFL and NBA files each get their rows; message counts); `test_nba_standings_imported_with_entries` (archived slate + standings with a `DK_USERNAME` entry via monkeypatched `config.dk_username` → NBA entries row with players/projected/source, player_days actuals filled, NFL files untouched, standings moved to `data/raw/standings/`); `test_nba_standings_routed_even_when_nfl_snapshot_exists`; `test_standings_matching_neither_set_aside` (message names the best match); `test_nba_standings_then_entry_history_merge_one_row` (same `entry_id`: one row with lineup fields and money).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `./py -m pytest -q` → all pass; NFL results tests unchanged.
- [ ] **Step 5:** Commit `"Results: route entry history and standings to NFL or NBA"`.

### Task 4: NBA My Results tab (shared results view + slate filter)

**Files:**
- Modify: `nfldfs_app/view_results.py`, `nfldfs_app/actions.py` (`add_entry`, `save_entry_edit`), `nbadfs_app/data.py`, `nbadfs_app/views.py` (tab 4)
- Test: `tests/test_view_results.py` (NFL unchanged), `tests/nba/test_app.py`

**Interfaces — Consumes:** Task 3 files. **Produces:**
- `view_results.ResultsProfile` (frozen dataclass): `types: dict`, `season_of: Callable[[str], str]`, `current_season: str`, `key_prefix: str` (`""` NFL, `"nba_"` NBA), `empty_text: str`, `entries_path: Path`, `slate_of: Callable[[pd.DataFrame], pd.Series] | None` (None → no slate filter). `view_results.NFL_PROFILE` reproduces today's behavior and keys exactly; `render(d, hosted, profile=NFL_PROFILE)` and `render_frames(entries, player_weeks, hosted, profile)` (render delegates to it). All widget keys become `f"{profile.key_prefix}{old_key}"`.
- `actions.add_entry(path=None, **fields)`, `actions.save_entry_edit(entry_id, path=None, **fields)` — `None` = NFL path (unchanged callers).
- `nbadfs_app/data.py`: `nba_season(slate_date) -> str` ("2026-27" for 2026-10-01 … 2027-09-30); `results_stamp(history_dir) -> tuple` (mtimes of the three files); `load_results(history_dir) -> NbaResults(entries, player_days, contests)` cached on the stamp, empty frames when files are missing; `slate_names(entries, contests) -> pd.Series` (slate name by `contest_id`, `"Unknown slate"` when absent).
- NBA tab 4 renders `view_results.render_frames(...)` with the NBA profile: types `NBA_CONTEST_TYPES`, season `nba_season`, slate filter `"Slate"` selectbox (`"All slates"` + sorted names) placed after the contest-type filter, empty text exactly: "No NBA entries yet. Download your DraftKings entry history (any sport) and your NBA contests appear here. For lineup detail, also download a contest's standings."

- [ ] **Step 1: Tests:** NFL: existing `tests/test_view_results.py` passes unchanged (proves keys/behavior). NBA (`tests/nba/test_app.py`, AppTest with a temp `data/history/nba/`): `test_nba_results_empty_state_without_files`; `test_nba_results_totals_and_types` (3 entries → totals and NBA type labels shown); `test_nba_results_slate_filter` (entries on "Main" and "Early" contests → choosing "Early" shows only that entry; an entry with no contest map shows under "Unknown slate"); `test_nba_season_label` (2026-10-01→"2026-27", 2027-06-15→"2026-27", 2026-09-30→"2025-26"); `test_nba_edit_writes_nba_file` (Mac edit on NBA tab writes `data/history/nba/entries.parquet`, NFL file untouched).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `./py -m pytest -q` → all pass.
- [ ] **Step 5:** Commit `"NBA page: My Results tab with season, contest-type and slate filters"`.

### Task 5: Record NBA downloads; slate picker note

**Files:**
- Modify: `nfldfs_app/actions.py` (`record_my_build`), `nbadfs_app/views.py` (Recommended download ~l.552, My Lineup download ~l.652, slate picker ~l.421)
- Test: `tests/test_actions.py`, `tests/nba/test_app.py`

**Interfaces — Produces:**
- `actions.record_my_build(ids, slate_date, path=None, *, draft_group_id=None, kind="my_lineup")` — when `draft_group_id` is given, the row also stores `draft_group_id` and `kind`; NFL callers unchanged (columns `saved_at, slate_date, players` only). De-dup on (slate_date, draft_group_id, players, kind).
- NBA page (Mac only, `not hosted`): 🛠 My Lineup download → `record_my_build(ids, slate_date, PROCESSED_NBA/"my_builds.parquet", draft_group_id=dg, kind="my_lineup")`; ⭐ Recommended download **while a re-pick is shown** → same with `kind="repick"`. Plain Recommended downloads aren't recorded (the archive already recognizes them).
- Slate picker: unchanged radio (shown even with one slate). Under it, when today's `slates.json` lists slates with `published` false: `st.caption("Not built yet: Late · 10:00 PM ET")` (labels via `data.slate_label`, joined with " · ").

- [ ] **Step 1: Tests:** `test_record_my_build_nba_fields` and `test_record_my_build_nfl_unchanged` (`tests/test_actions.py`); `test_nba_download_records_my_lineup_and_repick` (AppTest: on_click callbacks write rows with the right kind and dg; hosted → nothing written); `test_slate_picker_shown_with_one_slate`; `test_unbuilt_slates_caption`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `./py -m pytest -q` → all pass.
- [ ] **Step 5:** Commit `"NBA page: remember Mac downloads for results; note unbuilt slates"`.

### Task 6: Docs, merge, first real files (controller)

- [ ] **Step 1:** USER_MANUAL.md 🏀 NBA → 📒 My Results: what the entry-history download fills (both sports), what a standings download adds, the slate filter, "Late-swap re-pick" / "My Lineup build" labels (Mac downloads only), NBA season label. README status line; claude-context.txt dated section (files, routing rule, archive, profile). Spec status → built. Commit.
- [ ] **Step 2:** Merge, push; remind Nathan to reboot the hosted app.
- [ ] **Step 3:** First real NBA entry-history and standings files: confirm `Sport == "NBA"` and that standings `EntryId` equals entry-history `Entry_Key` (spec §6); adjust the importer if not.
