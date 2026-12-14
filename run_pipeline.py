#!/usr/bin/env python3
"""Weekly pipeline runner.

  ./py run_pipeline.py --stage tuesday     salaries + nflverse stats (+ actual points) + publish
  ./py run_pipeline.py --stage thursday    (salaries/stats if missing) + Vegas + build
  ./py run_pipeline.py --stage sunday      fresh salaries/statuses + Vegas + build
  ./py run_pipeline.py --stage sunday_late fresh salaries + (stale) Vegas + build + publish
  ./py run_pipeline.py --stage refresh     salaries + (missing) stats + (stale) Vegas + build + publish
  ./py run_pipeline.py --stage results     import a DraftKings standings file, report card, publish
  ./py run_pipeline.py --stage nba         NBA: today's DraftKings Classic slates + Vegas + build + publish (daily)
  ./py run_pipeline.py --stage build       rebuild from what's already downloaded
  (thursday and sunday also publish when they finish)
  add --salary-csv PATH to use a manually downloaded DKSalaries.csv
  add --results-file PATH to import one specific standings or entry-history file
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import logging
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import nbadfs.build
import nbadfs.config as nba_config
from nbadfs import dk as nba_dk
from nbadfs import matchups as nba_matchups
from nbadfs import results as nba_results
from nbadfs import stats as nba_stats
from nbadfs import vegas as nba_vegas
from nfldfs import (build, config, dk_salaries, entries, injuries, nfl_stats, ownership, player_history, publish,
                    results, team_env, vegas)
from nfldfs.build import write_published
from nfldfs.status import RunStatus, atomic_write_parquet, atomic_write_text

log = logging.getLogger("pipeline")
LOCK_WAIT_SECONDS, LOCK_POLL_SECONDS = 15 * 60, 5
_RUN: dict = {}      # per-run shared objects (the injury-news session reused by the other-slates step)


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def step_salaries(today, args) -> str:
    if args.salary_csv:
        text = Path(args.salary_csv).read_text(encoding="utf-8-sig")
        slate = {"draft_group_id": None, "contest_type_id": None, "start": None, "source": "upload"}
    else:
        lobby = dk_salaries.fetch_lobby()
        slate = dk_salaries.find_main_slate(lobby, today)
        text = dk_salaries.fetch_salary_csv(slate)
        slate["source"] = "draftkings"
    pool = dk_salaries.parse_salary_csv(text)
    slate.update(game_count=int(pool.game_id.nunique()), players=len(pool), fetched_at=_now())
    atomic_write_text(config.RAW / "dk_salaries.csv", text)
    atomic_write_parquet(pool, config.PROCESSED / "pool_base.parquet")
    atomic_write_text(config.PROCESSED / "slate.json", json.dumps(slate, indent=2))
    msg = f"{len(pool)} players, {slate['game_count']} games ({slate['source']})"
    if not args.salary_csv:
        msg += _optional("saving the contest list",
                         lambda: _save_contests(dk_salaries.lobby_contests(lobby, slate["draft_group_id"])))
        msg += _optional("listing the other slates", lambda: atomic_write_text(
            config.PROCESSED / "other_slates.json",
            json.dumps(dk_salaries.other_slates(lobby, today, slate["draft_group_id"]), indent=2)))
    return msg


def _optional(what: str, fn) -> str:
    """Run a bookkeeping helper that must never stop a live stage; a failure becomes a warning on the step."""
    try:
        fn()
    except Exception as e:
        log.exception("%s failed", what)
        return f"; WARNING: {what} failed ({type(e).__name__})"
    return ""


def _save_contests(new: pd.DataFrame) -> None:
    if new is None or not len(new):
        return
    path = config.PROCESSED / "contests.parquet"
    cur = pd.read_parquet(path) if path.exists() else None
    merged = new if cur is None or not len(cur) else pd.concat([cur, new], ignore_index=True)
    atomic_write_parquet(merged.drop_duplicates("contest_id", keep="last").reset_index(drop=True), path)


def _archive_lineups(lineups: pd.DataFrame, path: Path, built_at: str) -> None:
    """Append this build's lineups (tagged built_at) to the slate's archive, skipping lineups already in it, so
    an entry made from any of the slate's builds (Thu, Sun 9:00, Sun 11:45) is still recognized."""
    def keyed(df):
        return {(str(k), int(r), frozenset(int(x) for x in g["dk_id"])): (b, k, r)
                for (b, k, r), g in df.groupby(["built_at", "contest_key", "rank"], sort=False)}

    new = lineups.assign(built_at=built_at)
    if path.exists():
        cur = pd.read_parquet(path)
        if "built_at" not in cur.columns:
            cur = cur.assign(built_at="")
        seen = keyed(cur)
        fresh = [grp for key, grp in keyed(new).items() if key not in seen]
        if not fresh:
            return
        idx = new.set_index(["built_at", "contest_key", "rank"]).index
        new = new[idx.isin(fresh)]
        new = pd.concat([cur, new], ignore_index=True)
    atomic_write_parquet(new.reset_index(drop=True), path)


def _salaries_current(today) -> bool:
    p = config.PROCESSED / "pool_base.parquet"
    return p.exists() and pd.read_parquet(p).kickoff.max().date() >= today


def step_salaries_if_stale(today, args) -> str:
    if not args.salary_csv and _salaries_current(today):
        return "skipped: this week's salaries are already downloaded"
    return step_salaries(today, args)


def step_stats(today, args) -> str:
    season = config.season_for(today)
    raw, sched = nfl_stats.load_raw(list(range(season - config.STATS_SEASONS_BACK, season + 1)))
    pw = nfl_stats.normalize_player_stats(raw)
    tw = nfl_stats.team_week_totals(pw)
    sched_rows = nfl_stats.normalize_schedules(sched)
    model = team_env.fit_team_model(team_env.build_training_frame(tw, sched_rows))
    atomic_write_parquet(pw, config.PROCESSED / "player_weeks.parquet")
    atomic_write_parquet(tw, config.PROCESSED / "team_weeks.parquet")
    atomic_write_parquet(sched_rows, config.PROCESSED / "schedule_rows.parquet")
    atomic_write_text(config.PROCESSED / "team_model.json", json.dumps(model, indent=2))
    latest = pw[pw.season == pw.season.max()].week.max()
    msg = f"{len(pw)} player-weeks through {pw.season.max()} week {latest}; model fit on {model['n_games']} team-games"
    filled = []

    def fill():
        wd = player_history.week_dates(sched)
        atomic_write_parquet(wd, config.PROCESSED / "week_dates.parquet")
        filled.append(fill_nflverse_actuals(pw, wd))
    warning = _optional("filling actual points", fill)
    return msg + (f"; actual points filled for {filled[0]} player-slates" if filled else "") + warning


def fill_nflverse_actuals(stats: pd.DataFrame, wd: pd.DataFrame) -> int:
    """Fill actual DK points (offense) for every archived slate whose NFL week is in the stats."""
    path = config.HISTORY / "player_weeks.parquet"
    pw = player_history.load(path)
    total = 0
    for slate_date in sorted(pw["slate_date"].unique()):
        week = player_history.week_for(wd, slate_date)
        if week is None:
            continue
        stats_week = stats[(stats["season"] == week[0]) & (stats["week"] == week[1])]
        if stats_week.empty:
            continue
        actuals = player_history.nflverse_actuals(pw[pw["slate_date"] == slate_date], stats_week)
        if len(actuals):
            total += player_history.set_actuals(path, slate_date, actuals)
    return total


def step_stats_if_missing(today, args) -> str:
    needed = [config.PROCESSED / f for f in ("player_weeks.parquet", "team_weeks.parquet", "team_model.json",
                                                    "schedule_rows.parquet")]
    pw_path = config.PROCESSED / "player_weeks.parquet"
    if all(p.exists() for p in needed):
        # Tuesday is when the week's games are complete and the scheduled refresh runs.
        last_tuesday = today - dt.timedelta(days=(today.weekday() - 1) % 7)
        cutoff = dt.datetime.combine(last_tuesday, dt.time.min).timestamp()
        if pw_path.stat().st_mtime >= cutoff:
            pw = pd.read_parquet(pw_path, columns=["season", "week"])
            season = int(pw.season.max())
            return f"skipped: stats current through {season} week {int(pw[pw.season == season].week.max())}"
    return step_stats(today, args)


def _odds_age_hours() -> float | None:
    p = config.PROCESSED / "odds_meta.json"
    if not p.exists():
        return None
    fetched = json.loads(p.read_text()).get("fetched_at")
    if not fetched:
        return None
    return (dt.datetime.now() - dt.datetime.fromisoformat(fetched)).total_seconds() / 3600


def step_vegas(today, args) -> str:
    try:
        events, remaining = vegas.fetch_odds(config.odds_api_key())
    except RuntimeError as e:
        age = _odds_age_hours()
        if age is not None and age <= config.VEGAS_FALLBACK_HOURS and \
                (config.PROCESSED / "vegas_games.parquet").exists():
            return f"WARNING: {e} Reusing lines fetched {age:.0f}h ago."
        raise
    games = vegas.parse_odds(events)
    atomic_write_parquet(games, config.PROCESSED / "vegas_games.parquet")
    atomic_write_text(config.PROCESSED / "odds_meta.json",
                      json.dumps({"fetched_at": _now(), "requests_remaining": remaining}, indent=2))
    return f"{len(games)} games with lines; Odds API requests remaining: {remaining}"


def step_vegas_if_stale(today, args) -> str:
    age = _odds_age_hours()
    if age is not None and age < config.VEGAS_REUSE_HOURS and (config.PROCESSED / "vegas_games.parquet").exists():
        return f"skipped: lines fetched {age * 60:.0f} min ago"
    return step_vegas(today, args)


def _injury_session():
    import requests
    return requests.Session()


def _news_sleep(seconds: float) -> None:
    time.sleep(seconds)


def _injury_warning(exc: Exception) -> str:
    return f"; WARNING: injury news unavailable ({type(exc).__name__})"


class _RunCache:
    """One run's injury requests, shared across slates (and the NFL build's before/after passes): Sleeper is
    fetched once and each ESPN blurb once (failures are remembered too). After MAX_NEWS_FAILURES consecutive
    failures, or once INJURY_TIME_BUDGET_S seconds have gone into injury requests this run, every new request
    fails at once (counted as a failure, so callers keep the tags and add a WARNING). A source that is down
    or slow costs at most a few timeouts / the time budget per run."""

    def __init__(self, session, clock=time.monotonic):
        self.session, self.seen, self.failures = session, {}, 0
        self.clock, self.spent = clock, 0.0

    def is_cached(self, url) -> bool:
        return url in self.seen

    def get(self, url, timeout=None):
        if url in self.seen:
            hit = self.seen[url]
            if isinstance(hit, Exception):
                raise hit
            return hit
        if self.failures >= injuries.MAX_NEWS_FAILURES:
            raise ConnectionError("injury sources unavailable for the rest of this run")
        if self.spent >= config.INJURY_TIME_BUDGET_S:
            self.failures += 1
            raise TimeoutError("injury time budget used up for this run")
        start = self.clock()
        try:
            resp = self.session.get(url, timeout=timeout)
        except Exception as exc:
            self.failures += 1
            self.seen[url] = exc
            raise
        finally:
            self.spent += max(0.0, self.clock() - start)
        bad = getattr(resp, "status_code", 200) >= 400 and getattr(resp, "status_code", 200) != 404
        self.failures = self.failures + 1 if bad else 0
        self.seen[url] = resp
        return resp


def _nfl_model() -> dict | None:
    path = config.PROCESSED / "ownership_model.json"
    return json.loads(path.read_text()) if path.exists() else None


def _build_nfl_pool(pool_base: pd.DataFrame, session, model, *, n_sims: int | None = None,
                    n_candidates: int | None = None) -> tuple[dict, str]:
    """Injury tags + news, the build, then news for every lineup player. Returns (build result, injury warning).
    Network lives here, not in build_slate; no news problem may fail the build."""
    P = config.PROCESSED
    sched_path = P / "schedule_rows.parquet"
    inj_warn = ""
    try:   # tags before the build: they decide who may be suggested and who sits in some sims
        if session is None:
            raise RuntimeError("no injury session")
        pool_base, inj_warn = injuries.add_injury_columns(pool_base, "nfl", now=dt.datetime.now(dt.timezone.utc),
                                                          session=session, sleep=_news_sleep)
    except Exception as exc:  # noqa: BLE001
        inj_warn = _injury_warning(exc)
        try:   # still apply DraftKings tags: exclusions, the questionable discount and sitting
            pool_base = injuries.classify(pool_base)
        except Exception:  # noqa: BLE001
            pass
    res = build.build_slate(
        pool_base, pd.read_parquet(P / "player_weeks.parquet"),
        pd.read_parquet(P / "team_weeks.parquet"), json.loads((P / "team_model.json").read_text()),
        pd.read_parquet(P / "vegas_games.parquet"), n_sims=n_sims or config.N_SIMS, seed=config.SEED,
        n_candidates=n_candidates or config.N_CANDIDATES, field_size=config.FIELD_SIZE,
        schedule_rows=pd.read_parquet(sched_path) if sched_path.exists() else None,
        ownership_model=model)
    try:   # news for everyone in a recommended lineup or alternate who wasn't fetched before the build
        res["pool"], w = injuries.add_news(res["pool"], "nfl", res["lineups"]["dk_id"], session=session,
                                           sleep=_news_sleep)
        inj_warn = inj_warn or w
    except Exception as exc:  # noqa: BLE001
        inj_warn = inj_warn or _injury_warning(exc)
    return res, inj_warn


def _new_injury_session():
    try:
        return _RunCache(_injury_session())   # Sleeper once, each blurb once, capped run-wide
    except Exception:  # noqa: BLE001
        return None


def step_build(today, args) -> str:
    P = config.PROCESSED
    model = _nfl_model()
    _RUN["injury_session"] = session = _new_injury_session()
    res, inj_warn = _build_nfl_pool(pd.read_parquet(P / "pool_base.parquet"), session, model)
    slate = json.loads((P / "slate.json").read_text())
    slate_date = str(pd.read_parquet(P / "pool_base.parquet", columns=["kickoff"]).kickoff.min().date())
    dg_tag = slate.get("draft_group_id") or "upload"
    atomic_write_parquet(res["pool"], config.SLATES / f"{slate_date}_{dg_tag}.parquet")
    odds = json.loads((P / "odds_meta.json").read_text()) if (P / "odds_meta.json").exists() else {}
    built_at = _now()
    meta = {**slate, "built_at": built_at,
            "built_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "n_sims": config.N_SIMS, "match_rate": res["match_rate"],
            "unmatched": res["unmatched"], "vegas_fetched_at": odds.get("fetched_at"),
            "odds_requests_remaining": odds.get("requests_remaining"),
            "slate_date": slate_date, "ownership_model_weeks": (model or {}).get("weeks")}
    write_published(res, config.PUBLISHED, meta)
    rec = res["lineups"][res["lineups"]["rank"] == 0]
    msg = (f"{rec.contest_key.nunique()} contest types built; name match rate {res['match_rate']:.0%}"
           + (f"; unmatched: {', '.join(res['unmatched'][:10])}" if res["unmatched"] else "") + inj_warn)
    msg += _optional("saving player history", lambda: player_history.upsert_slate(
        config.HISTORY / "player_weeks.parquet", player_history.slate_rows(res["pool"], slate_date)))
    msg += _optional("archiving lineups", lambda: _archive_lineups(
        res["lineups"], P / "slate_lineups" / f"{slate_date}_{dg_tag}.parquet", built_at))
    return msg


OTHER_SLATES = "nfl_slates"      # data/published/nfl_slates/<draft_group_id>/ + slates.json


def step_other_slates(today, args) -> str:
    from nfldfs_app.data import missing_files
    """Build every other upcoming NFL Classic slate (Thanksgiving, Early Only, Sun-Mon …) into its own published
    folder. Never fails the run: one slate's problem is a warning, and the main slate is already built."""
    root = config.PUBLISHED / OTHER_SLATES
    try:
        listed = config.PROCESSED / "other_slates.json"
        slates = [s for s in (json.loads(listed.read_text()) if listed.exists() else [])
                  if dt.date.fromisoformat(s["start"][:10]) >= today]
        session = _RUN.get("injury_session") or _new_injury_session()
        model = _nfl_model()
        built, notes = [], ""
        for s in slates:
            dg = int(s["draft_group_id"])
            try:
                pool_base = dk_salaries.parse_salary_csv(dk_salaries.fetch_salary_csv(s))
                res, inj_warn = _build_nfl_pool(pool_base, session, model, n_sims=config.N_SIMS_OTHER,
                                                n_candidates=config.N_CANDIDATES_OTHER)
                meta = {**s, "source": "draftkings", "players": len(pool_base),
                        "game_count": int(pool_base.game_id.nunique()), "built_at": _now(),
                        "built_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                        "n_sims": config.N_SIMS_OTHER, "match_rate": res["match_rate"], "unmatched": res["unmatched"],
                        "slate_date": str(pool_base.kickoff.min().date()), "slate_name": f"{s['name']} slate"}
                write_published(res, root / str(dg), meta, n_published_sims=config.N_SIMS_PUBLISHED_OTHER)
                s["published"] = True
                built.append(s["name"])
                notes = notes or inj_warn
            except Exception as exc:  # noqa: BLE001
                log.exception("other slate %s failed", s.get("name"))
                s["published"] = not missing_files(root / str(dg))     # keep its last good build, if any
                notes += f"; WARNING: {s.get('name')} slate not rebuilt ({type(exc).__name__})"
        atomic_write_text(root / "slates.json", json.dumps(slates, indent=2))
        _prune_other_slates(root, {str(s["draft_group_id"]) for s in slates})   # only slates no longer listed
        if not slates:
            return "skipped: no other NFL slates this week"
        return f"{len(built)} of {len(slates)} other slate(s) built: {', '.join(built) or 'none'}" + notes
    except Exception as exc:  # noqa: BLE001
        log.exception("other slates failed")
        return f"WARNING: other slates not built ({type(exc).__name__})"


def _prune_other_slates(root: Path, keep: set[str]) -> None:
    if not root.is_dir():
        return
    for d in root.iterdir():
        if d.is_dir() and d.name.isdigit() and d.name not in keep:
            shutil.rmtree(d, ignore_errors=True)


def _set_aside(f: Path, folder: Path) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), str(folder / f.name))
    except OSError:
        log.exception("couldn't move %s to %s", f, folder)


def _import_my_entries(f: Path, snap_df: pd.DataFrame, slate_date: str, dg: str) -> str:
    user = config.dk_username()
    if not user:
        return "add DK_USERNAME to env.txt to track your entries"
    mine = entries.read_my_entries(results.standings_text(f), user)
    if not len(mine):
        return "no entries of yours in this contest"
    lu_path = config.PROCESSED / "slate_lineups" / f"{slate_date}_{dg}.parquet"
    builds_path = config.PROCESSED / "my_builds.parquet"
    contests_path = config.PROCESSED / "contests.parquet"
    cid = entries.contest_id_from(f)
    contest = None
    if contests_path.exists():
        c = pd.read_parquet(contests_path)
        c = c[c["contest_id"].astype(str) == cid]
        contest = c.iloc[0].to_dict() if len(c) else None
    rows = entries.build_entry_rows(
        mine, snap_df, pd.read_parquet(lu_path) if lu_path.exists() else None,
        pd.read_parquet(builds_path) if builds_path.exists() else None, slate_date, cid, contest)
    entries.upsert_entries(config.HISTORY / "entries.parquet", rows)
    return f"{len(rows)} of your entries"


def _file_entry_history(f: Path) -> None:
    """Move an imported entry-history file to a unique name (DraftKings reuses the same file name)."""
    folder = config.RAW / "entry_history"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target, n = folder / f"entry-history-{stamp}.csv", 1
    while target.exists():
        n += 1
        target = folder / f"entry-history-{stamp}-{n}.csv"
    shutil.move(str(f), str(target))


def _import_entry_history(files: list[Path]) -> tuple[str, list[str]]:
    """Import DraftKings entry-history files (fees, winnings, place): NFL rows into entries.parquet, NBA rows into
    history/nba/entries.parquet. No username needed."""
    paths = {"NFL": config.HISTORY / "entries.parquet", "NBA": nba_config.HISTORY_NBA / "entries.parquet"}
    counts = {sport: [0, 0] for sport in paths}            # updated, new
    other, saw_nba = 0, False
    skipped = []
    for f in files:                           # one bad file must not block the others
        try:
            rows, ignored = entries.read_entry_history(f)
            nba_rows, _ = entries.read_entry_history(f, sport="NBA")
            for sport, r in (("NFL", rows), ("NBA", nba_rows)):
                if sport == "NBA" and not len(r):
                    continue                  # no NBA rows: the NBA file is not created
                known = set(entries.load_entries(paths[sport])["entry_id"])
                ids = set(r["entry_id"])
                entries.merge_entry_history(paths[sport], r)
                counts[sport][0] += len(ids & known)
                counts[sport][1] += len(ids - known)
            saw_nba = saw_nba or bool(len(nba_rows))
            other += ignored
            _file_entry_history(f)
        except Exception as e:
            log.exception("entry-history file %s failed", f)
            skipped.append(f"skipped {f.name}: {type(e).__name__}: {e}")
            _set_aside(f, config.RAW / "entry_history" / "skipped")
    (updated, new) = counts["NFL"]
    if not saw_nba:                           # NFL-only files: the message is exactly as before NBA existed
        msg = f"entry history: {updated} entries updated, {new} new"
        if other:
            msg += f" ({other} non-Classic rows skipped)"
        return msg, skipped
    msg = "entry history: " + "; ".join(f"{sport} {u} updated, {n} new" for sport, (u, n) in counts.items())
    if other:
        msg += f" ({other} other row{'' if other == 1 else 's'} skipped)"
    return msg, skipped


def step_results(today, args) -> str:
    done = config.RAW / "standings"
    if getattr(args, "results_file", None):
        f = Path(args.results_file)
        history_files, files = ([f], []) if entries.is_entry_history(f) else ([], [f])
    else:
        files, history_files = (results.find_new_standings(config.DOWNLOADS, done),
                                entries.find_entry_history(config.DOWNLOADS))
    if not files and not history_files:
        return "skipped: no new contest-standings or entry-history file"
    msgs, problems = [], []
    if files:
        try:
            msgs.append(_import_standings(files, today, done))
        except _StandingsProblem as e:
            msgs.append(e.msg)
            problems += e.skipped
    if history_files:                         # after standings, so players exist before money fills in
        msg, skipped = _import_entry_history(history_files)
        msgs.append(msg)
        problems += skipped
    msg = "; ".join(msgs)
    if problems:
        raise RuntimeError(f"{msg}; " + "; ".join(problems))
    return msg


class _StandingsProblem(Exception):
    def __init__(self, msg, skipped):
        super().__init__(msg)
        self.msg, self.skipped = msg, skipped


def _nba_slate_name(slate_date: str, dg) -> str:
    try:
        meta = json.loads((nba_config.ARCHIVE_NBA / f"{slate_date}_{dg}_meta.json").read_text())
        return str(meta.get("name") or "")
    except (OSError, ValueError):
        return ""


def _nba_label(slate_date: str, dg) -> str:
    return " ".join(x for x in ("NBA", slate_date, _nba_slate_name(slate_date, dg)) if x)


def _route_standings(f: Path, today):
    """("NFL", snap_path, snap_df, standings, share) or ("NBA", (slate_date, dg), pool, standings, share) for the
    best-matching built slate; raises when neither clears MIN_STANDINGS_MATCH."""
    downloaded = dt.date.fromtimestamp(f.stat().st_mtime)
    as_of = min(today, downloaded)
    snap = results.latest_slate_snapshot(config.SLATES, as_of)
    no_slate = RuntimeError(f"No built slate on or before {as_of} to match {f.name} to — "
                            "results can only be imported for slates this app built.")
    try:
        nba_cands = nba_results.archived_candidates(nba_config.ARCHIVE_NBA, as_of)
    except Exception:
        log.exception("NBA archive lookup failed; treating %s as having no NBA candidate", f)
        nba_cands = []
    if snap is None and not nba_cands:
        raise no_slate
    standings = results.read_standings(f)
    nfl = nba = None
    if snap is not None:
        snap_df = pd.read_parquet(snap)
        nfl = ("NFL", snap, snap_df, standings, results.match_share(standings, snap_df))
    try:                                      # an NBA archive problem must never block an NFL import
        pick = nba_results.pick_slate(standings, nba_cands)
        if pick is not None:
            slate_date, dg, share = pick
            pool = pd.read_parquet(nba_config.ARCHIVE_NBA / f"{slate_date}_{dg}_pool.parquet")
            nba = ("NBA", (slate_date, dg), pool, standings, share)
    except Exception:
        log.exception("NBA slate matching for %s failed; treating it as having no NBA candidate", f)
        nba = None
    if nfl is None and nba is None:
        raise no_slate
    best = max((c for c in (nfl, nba) if c is not None), key=lambda c: c[4])     # NFL first: it wins a tie
    if best[4] >= results.MIN_STANDINGS_MATCH:
        return best
    if best[0] == "NFL":
        label = f"NFL {results.snapshot_key(best[1])[0]}"
    else:
        label = _nba_label(*best[1])
    raise _NoSlateMatch(f"only {best[4]:.0%} of its players are on a slate this app built (wrong contest?) — "
                        f"best match: {label} {best[4]:.0%}")


class _NoSlateMatch(Exception):
    pass


def _import_standings(files: list[Path], today, done: Path) -> str:
    done.mkdir(parents=True, exist_ok=True)
    hist, slates, imported, nba_imported, skipped, entry_notes = None, [], [], [], [], []
    for f in files:                           # one bad file must not block the others
        try:
            try:
                sport, key, df, standings, share = _route_standings(f, today)
            except _NoSlateMatch as e:
                skipped.append(f"skipped {f.name}: {e}")
                _set_aside(f, done / "skipped")
                continue
            if sport == "NBA":
                slate_date, dg = key
                entry_notes += _import_nba_standings(f, df, standings, slate_date, dg)
                shutil.move(str(f), str(done / f.name))
                nba_imported.append(f"{_nba_label(slate_date, dg)} ({share:.0%} matched)")
                continue
            snap_df = df
            slate_date, dg = results.snapshot_key(key)
            matched = results.match_to_slate(standings, snap_df, slate_date, dg)
            hist = results.append_history(config.HISTORY / "results.parquet", matched)
            try:
                player_history.set_actuals(config.HISTORY / "player_weeks.parquet", slate_date,
                                           matched[["dk_id", "actual_pts", "actual_own"]])
            except Exception as e:
                log.exception("player history actuals for %s failed", f)
                entry_notes.append(f"WARNING: actual points not saved to player history ({type(e).__name__})")
            try:
                entry_notes.append(_import_my_entries(f, snap_df, slate_date, dg))
            except Exception as e:
                log.exception("reading your entries from %s failed", f)
                entry_notes.append(f"entries not read ({type(e).__name__})")
            shutil.move(str(f), str(done / f.name))
            slates.append(slate_date)
            imported.append(f"{f.name} ({share:.0%} matched)")
        except Exception as e:
            log.exception("results file %s failed", f)
            skipped.append(f"skipped {f.name}: {type(e).__name__}: {e}")
            _set_aside(f, done / "skipped")
    msg = f"imported {len(imported) + len(nba_imported)} file(s)"
    if hist is not None:
        card = results.report_card(hist)
        atomic_write_text(config.PUBLISHED / "report_card.json", json.dumps(card, indent=2))
        model = ownership.fit_ownership_model(hist)
        if model:
            atomic_write_text(config.PROCESSED / "ownership_model.json", json.dumps(model, indent=2))
        msg += (f" for the {', '.join(sorted(set(slates)))} slate ({', '.join(imported)}); "
                f"{card['weeks']} week(s) of results" + ("; ownership model updated" if model else ""))
    if nba_imported:
        msg += ("; " if hist is not None else ": ") + ", ".join(nba_imported)
    if entry_notes:
        msg += "; " + "; ".join(sorted(set(entry_notes)))
    if skipped:
        raise _StandingsProblem(msg, skipped)
    return msg


def _import_nba_standings(f: Path, pool: pd.DataFrame, standings: pd.DataFrame, slate_date: str, dg) -> list[str]:
    """NBA standings → history/nba/player_days.parquet (projections + actuals) and your NBA entries. Never touches
    the NFL results, report card or ownership model."""
    notes = []
    try:
        path = nba_config.HISTORY_NBA / "player_days.parquet"
        rows = nba_results.player_day_rows(pool, slate_date)
        cur = player_history.load(path)
        # another slate on the same date (e.g. Night next to Main) keeps its rows: dk_ids differ per draft group
        same_day = cur[(cur["slate_date"] == str(slate_date)) & ~cur["dk_id"].isin(rows["dk_id"])]
        player_history.upsert_slate(path, pd.concat([same_day, rows], ignore_index=True) if len(same_day) else rows)
        player_history.set_actuals(path, slate_date, nba_results.standings_actuals(standings, pool))
    except Exception as e:
        log.exception("NBA player history for %s failed", f)
        notes.append(f"WARNING: actual points not saved to NBA player history ({type(e).__name__})")
    try:
        notes.append(_import_my_nba_entries(f, pool, slate_date, dg))
    except Exception as e:
        log.exception("reading your NBA entries from %s failed", f)
        notes.append(f"entries not read ({type(e).__name__})")
    return notes


def _nba_my_builds(slate_date: str, dg):
    """This slate's NBA My Lineup / re-pick builds; a missing file or one without slate columns counts as none."""
    path = nba_config.PROCESSED_NBA / "my_builds.parquet"
    if not path.exists():
        return None
    mb = pd.read_parquet(path)
    if not {"slate_date", "draft_group_id", "kind", "players"} <= set(mb.columns):
        return None
    keep = (mb["slate_date"].astype(str) == str(slate_date)) & \
        (pd.to_numeric(mb["draft_group_id"], errors="coerce") == int(dg))
    return mb[keep].reset_index(drop=True)


def _nba_save_contest_slate(cid: str, slate_date: str, dg) -> dict | None:
    """Record contest → slate in history/nba/contests.parquet (keeping any lobby name/fee); returns the row."""
    if not cid:
        return None
    path = nba_config.HISTORY_NBA / "contests.parquet"
    cur = pd.read_parquet(path) if path.exists() else pd.DataFrame(
        columns=["contest_id", "draft_group_id", "slate_date", "slate_name", "contest_name", "entry_fee"])
    hit = cur["contest_id"].astype(str) == cid
    row = cur[hit].iloc[0].to_dict() if hit.any() else {"contest_id": cid, "contest_name": "", "entry_fee": np.nan}
    row.update({"draft_group_id": int(dg), "slate_date": str(slate_date), "slate_name": _nba_slate_name(slate_date, dg)})
    new = pd.DataFrame([row], columns=list(cur.columns))
    out = new if not len(cur) else pd.concat([cur[~hit], new], ignore_index=True)
    atomic_write_parquet(out.reset_index(drop=True), path)
    return row


def _import_my_nba_entries(f: Path, pool: pd.DataFrame, slate_date: str, dg) -> str:
    cid = entries.contest_id_from(f)
    contest = _nba_save_contest_slate(cid, slate_date, dg)
    user = config.dk_username()
    if not user:
        return "add DK_USERNAME to env.txt to track your entries"
    mine = entries.read_my_entries(results.standings_text(f), user)
    if not len(mine):
        return "no entries of yours in this contest"
    lu_path = nba_config.ARCHIVE_NBA / f"{slate_date}_{dg}_lineups.parquet"
    rows = nba_results.build_entry_rows(
        mine, pool, pd.read_parquet(lu_path) if lu_path.exists() else None, _nba_my_builds(slate_date, dg),
        slate_date, cid, contest)
    entries.upsert_entries(nba_config.HISTORY_NBA / "entries.parquet", rows)
    return f"{len(rows)} of your entries"


def _new_results_waiting() -> bool:
    try:
        return bool(results.find_new_standings(config.DOWNLOADS, config.RAW / "standings")
                    or entries.find_entry_history(config.DOWNLOADS))
    except Exception:
        return True                           # let step_results record the error (e.g. PermissionError) loudly


# ── NBA (separate files under data/*/nba; shares the pipeline lock) ──────────────────────────────────────
NO_NBA_SLATE = "skipped: no NBA Classic slate today"


def _nba_today(args, today) -> dt.date:
    """The slate date is the America/New_York date (the machine clock may be elsewhere)."""
    if args.today:
        return today
    return dt.datetime.now(nba_vegas.ET).date()


def nba_season_years(day: dt.date) -> tuple[int, int]:
    """(current, last) season end years: the season ending next calendar year from July on."""
    cur = day.year + 1 if day.month >= 7 else day.year
    return cur, cur - 1


def _nba_slates() -> list[dict]:
    p = nba_config.PROCESSED_NBA / "slates.json"
    return json.loads(p.read_text()) if p.exists() else []


def _nba_salary_path(day: dt.date, dg) -> Path:
    return nba_config.RAW_NBA / day.isoformat() / f"salaries_{dg}.csv"


_NBA_RUN = {"idle_off_day": False}     # set by the salaries step: no slate today AND none yesterday's run either


def _nba_merge_slates(lobby_slates: list[dict], day: dt.date) -> list[dict]:
    """Today's lobby slates plus earlier same-day entries DraftKings has since dropped (a started slate)."""
    merged = {}
    try:
        for s in _nba_slates():
            if s.get("day") == day.isoformat():
                merged[s["draft_group_id"]] = {k: v for k, v in s.items() if k != "downloaded"}
    except (ValueError, TypeError, AttributeError, KeyError):
        merged = {}
    for s in lobby_slates:
        merged[s["draft_group_id"]] = {**s, "day": day.isoformat()}
    return sorted(merged.values(), key=lambda s: (s["start"], s["draft_group_id"]))


def step_nba_salaries(today, args) -> str:
    day = _nba_today(args, today)
    _NBA_RUN["idle_off_day"] = False
    lobby = nba_dk.fetch_lobby()
    slates = _nba_merge_slates(nba_dk.classic_slates(lobby, day), day)
    warnings, ok = "", []
    for s in slates:
        try:       # by draft-group id: DraftKings still serves a started slate's CSV after dropping it from the lobby
            atomic_write_text(_nba_salary_path(day, s["draft_group_id"]), nba_dk.fetch_salary_csv(s["draft_group_id"]))
            ok.append(s)
        except Exception as e:
            s["downloaded"] = False               # stays listed (published false) so the app knows it exists
            warnings += f"; WARNING: {s['name']} salaries not downloaded ({type(e).__name__})"
    atomic_write_text(nba_config.PROCESSED_NBA / "slates.json", json.dumps(slates, indent=2))
    try:
        _nba_save_contests(lobby, slates, day)
    except Exception as e:  # noqa: BLE001 - the contest map is a bonus; never fail the step for it
        log.exception("NBA contest map not saved")
        warnings += f"; WARNING: contest map not saved ({type(e).__name__})"
    if not slates:
        pub = nba_config.PUBLISHED_NBA / "slates.json"
        _NBA_RUN["idle_off_day"] = pub.exists() and pub.read_text().strip() in ("[]", "")
        atomic_write_text(pub, "[]")
        return NO_NBA_SLATE
    if slates and not ok:
        raise RuntimeError("no NBA salary file could be downloaded" + warnings)
    return (f"{len(slates)} NBA Classic slate(s): " + ", ".join(f"{s['name']} ({s['games']} games)" for s in slates)
            + warnings)


def _nba_save_contests(lobby: dict, slates: list[dict], day: dt.date) -> None:
    """Append today's lobby contests (public data only) to history/nba/contests.parquet, keyed by contest_id."""
    frames = []
    for s in slates:
        c = dk_salaries.lobby_contests(lobby, s["draft_group_id"])
        if len(c):
            frames.append(pd.DataFrame({
                "contest_id": c["contest_id"].astype(str), "draft_group_id": int(s["draft_group_id"]),
                "slate_date": day.isoformat(), "slate_name": s["name"],
                "contest_name": c["contest_name"], "entry_fee": c["entry_fee"]}))
    if not frames:
        return
    path = nba_config.HISTORY_NBA / "contests.parquet"
    new = pd.concat(frames, ignore_index=True)
    cur = pd.read_parquet(path) if path.exists() else None
    merged = new if cur is None or not len(cur) else pd.concat([cur, new], ignore_index=True)
    atomic_write_parquet(merged.drop_duplicates("contest_id", keep="last").reset_index(drop=True), path)


def _nba_archive_build(res: dict, day: dt.date, dg) -> None:
    """Keep this build's lineups (appended) and pool (until the first tip) so a later contest import can be matched."""
    meta = res["meta"]
    root = nba_config.ARCHIVE_NBA
    stem = f"{day.isoformat()}_{dg}"
    built_at = meta["built_at_utc"]
    _archive_lineups(res["lineups"], root / f"{stem}_lineups.parquet", built_at)
    pool_p = root / f"{stem}_pool.parquet"
    tips = [g["tip"] for g in meta.get("games", []) if g.get("tip")]
    pre_tip = True
    if tips:
        built_et = dt.datetime.fromisoformat(built_at).astimezone(nba_vegas.ET).replace(tzinfo=None)
        pre_tip = built_et < min(dt.datetime.fromisoformat(t) for t in tips)
    if pre_tip or not pool_p.exists():
        atomic_write_parquet(res["pool"], pool_p)
    atomic_write_text(root / f"{stem}_meta.json", json.dumps(
        {"slate_date": day.isoformat(), "draft_group_id": int(dg), "name": meta.get("name"),
         "start": meta.get("start")}, indent=2))


def _prune_nba_archive(day: dt.date) -> None:
    root = nba_config.ARCHIVE_NBA
    if not root.is_dir():
        return
    cutoff = day - dt.timedelta(days=nba_config.ARCHIVE_DAYS)
    for f in root.iterdir():
        try:
            old = dt.date.fromisoformat(f.name[:10]) < cutoff
        except ValueError:
            continue
        if old:
            try:
                f.unlink()
            except OSError:
                log.warning("could not delete old NBA archive file %s", f, exc_info=True)


def _nba_odds_path() -> Path:
    return nba_config.PROCESSED_NBA / "odds.json"


def step_nba_vegas_if_stale(today, args) -> str:
    if not _nba_slates():
        return NO_NBA_SLATE
    path = _nba_odds_path()
    now = dt.datetime.now()
    if nba_vegas.lines_fresh(path, now, nba_config.ODDS_MAX_AGE_MIN):
        age = (now.timestamp() - path.stat().st_mtime) / 60
        return f"skipped: lines fetched {age:.0f} min ago"
    try:
        events, remaining = nba_vegas.fetch_odds(config.odds_api_key())
    except Exception as e:                        # lines are optional: build with cached odds, or league-average
        return f"WARNING: NBA lines not refreshed ({type(e).__name__})"
    atomic_write_text(path, json.dumps({"fetched_at": _now(), "requests_remaining": remaining, "events": events}))
    return f"{len(events)} NBA games listed; Odds API requests remaining: {remaining}"


def step_nba_stats_if_missing(today, args) -> str:
    if not _nba_slates():
        return NO_NBA_SLATE
    cur, last = nba_season_years(_nba_today(args, today))
    stale = []
    for y in (cur, last):
        p = nba_stats.download_season(y, nba_config.RAW_NBA / "stats")
        if isinstance(p, Path) and time.time() - p.stat().st_mtime >= nba_stats.MAX_AGE_H * 3600:
            stale.append(y)
    msg = f"season stats {last} and {cur} ready"
    if stale:
        log.warning("NBA season stats %s could not be refreshed; using cached copies", stale)
        msg += f"; WARNING: season stats {', '.join(map(str, stale))} not refreshed (using the cached copy)"
    try:     # box scores feed the display-only matchup ratings: never fail the step for them
        p = nba_matchups.download_boxscores(cur, nba_config.RAW_NBA / "stats")
        if isinstance(p, Path) and time.time() - p.stat().st_mtime >= nba_stats.MAX_AGE_H * 3600:
            log.warning("NBA box scores %s could not be refreshed; using the cached copy", cur)
            msg += f"; WARNING: box scores {cur} not refreshed (using the cached copy)"
    except Exception as e:  # noqa: BLE001
        log.warning("NBA box scores %s not downloaded (%s)", cur, type(e).__name__)
        msg += f"; WARNING: matchup ratings unavailable ({type(e).__name__})"
    return msg


def _nba_dvp(year: int) -> tuple[pd.DataFrame | None, str]:
    """Defense-vs-position ratings from this season's box scores, or (None, warning) when they can't be made."""
    try:
        box = pd.read_parquet(nba_config.RAW_NBA / "stats" / f"player_box_{year}.parquet")
        dvp = nba_matchups.defense_vs_position(box)
        if dvp.empty:
            raise ValueError("no box-score rows to rate defenses")
        return dvp, ""
    except Exception as e:  # noqa: BLE001 - ratings are display-only; build without them
        log.warning("NBA matchup ratings unavailable (%s)", type(e).__name__)
        return None, f"; WARNING: matchup ratings unavailable ({type(e).__name__})"


def _nba_rates(year: int) -> pd.DataFrame:
    return nba_stats.player_rates(pd.read_parquet(nba_config.RAW_NBA / "stats" / f"player_season_stats_{year}.parquet"))


def _prune_nba_published(keep) -> None:
    """Delete per-slate folders (all-digit names) whose draft-group id isn't in `keep`; DK ids change daily."""
    keep = {str(k) for k in keep}
    root = nba_config.PUBLISHED_NBA
    if not root.is_dir():
        return
    for d in root.iterdir():
        if d.is_dir() and d.name.isdigit() and d.name not in keep:
            shutil.rmtree(d, ignore_errors=True)


def _built_today(dg, day: dt.date) -> bool:
    """True when this slate's published folder already holds a build made for `day` (e.g. this afternoon's)."""
    p = nba_config.PUBLISHED_NBA / str(dg) / "build_meta.json"
    try:
        return json.loads(p.read_text()).get("slate_date") == day.isoformat()
    except (OSError, ValueError):
        return False


def step_nba_build(today, args) -> str:
    slates = _nba_slates()
    if not slates:
        _prune_nba_published(())
        return NO_NBA_SLATE
    day = _nba_today(args, today)
    odds_p = _nba_odds_path()
    odds = json.loads(odds_p.read_text()) if odds_p.exists() else {"events": [], "requests_remaining": None}
    lines = nba_vegas.team_lines(odds["events"], day)
    cur, last = nba_season_years(day)
    rates_cur, rates_last = _nba_rates(cur), _nba_rates(last)
    dvp, mu_warn = _nba_dvp(cur)                          # box scores read once per run, shared by every slate
    flags, warnings, built = [], "", 0
    cache, inj_warn, now = None, "", dt.datetime.now(dt.timezone.utc)    # one Sleeper call per run, shared
    for s in slates:
        dg = s["draft_group_id"]
        if s.get("downloaded") is False:
            flags.append({**s, "published": _built_today(dg, day)})
            continue
        try:
            text = _nba_salary_path(day, dg).read_text(encoding="utf-8-sig")
            # Injury tags + news before the build (they decide who may be suggested and who sits in some sims);
            # network lives here, not in build_slate, and no news problem may fail a slate.
            info, w = None, ""
            try:
                cache = cache or _RunCache(_injury_session())
                info, w = injuries.add_injury_columns(nba_dk.parse_salaries(text), "nba", now=now, session=cache,
                                                      sleep=_news_sleep)
            except Exception as exc:  # noqa: BLE001
                w = _injury_warning(exc)
            inj_warn = inj_warn or w
            res = nbadfs.build.build_slate(text, lines, rates_last, rates_cur, injury_info=info, dvp=dvp)
            try:   # news for everyone in a recommended lineup or alternate who wasn't fetched before the build
                res["pool"], w = injuries.add_news(res["pool"], "nba", res["lineups"]["dk_id"], session=cache,
                                                   sleep=_news_sleep)
                inj_warn = inj_warn or w
            except Exception as exc:  # noqa: BLE001
                inj_warn = inj_warn or _injury_warning(exc)
            res["meta"].update(draft_group_id=dg, name=s["name"], start=s["start"], n_games=s["games"],
                               odds_remaining=odds.get("requests_remaining"), slate_date=day.isoformat())
            nbadfs.build.write_published(res, nba_config.PUBLISHED_NBA / str(dg))
            try:
                _nba_archive_build(res, day, dg)
            except Exception as exc:  # noqa: BLE001 - archiving must never fail a build
                log.exception("NBA archive failed for %s", s["name"])
                warnings += f"; WARNING: {s['name']} archive not saved ({type(exc).__name__})"
            flags.append({**s, "published": True})
            built += 1
        except Exception as e:
            log.exception("NBA slate %s failed", s["name"])
            warnings += f"; WARNING: {s['name']} not built ({type(e).__name__})"
            flags.append({**s, "published": _built_today(dg, day)})
    atomic_write_text(nba_config.PUBLISHED_NBA / "slates.json", json.dumps(flags, indent=2))
    _prune_nba_published(s["draft_group_id"] for s in slates)
    try:
        _prune_nba_archive(day)
    except Exception as exc:  # noqa: BLE001
        warnings += f"; WARNING: archive prune failed ({type(exc).__name__})"
    return f"{built} of {len(slates)} NBA slate(s) built{warnings}{inj_warn}{mu_warn}"


def step_publish(today, args) -> str:
    if args.stage == "nba" and _NBA_RUN["idle_off_day"]:
        return "skipped: nothing new to publish"      # still no NBA slate: don't commit run_status.json churn
    return publish.publish(config.ROOT, ["data/published", "data/history"], f"Slate update: {args.stage} {today}")


STAGES = {
    "tuesday": ["salaries", "stats", "publish"],
    "thursday": ["salaries_if_stale", "stats_if_missing", "vegas", "build", "publish", "other_slates", "publish"],
    "sunday": ["salaries", "stats_if_missing", "vegas", "build", "publish", "other_slates", "publish"],
    "sunday_late": ["salaries", "vegas_if_stale", "build", "publish", "other_slates", "publish"],
    "refresh": ["salaries", "stats_if_missing", "vegas_if_stale", "build", "publish", "other_slates", "publish"],
    "results": ["results", "publish"],
    "build": ["build"],
    "nba": ["nba_salaries", "nba_vegas_if_stale", "nba_stats_if_missing", "nba_build", "publish"],
}
STEP_FUNCS = {
    "salaries": step_salaries, "salaries_if_stale": step_salaries_if_stale,
    "stats": step_stats, "stats_if_missing": step_stats_if_missing,
    "vegas": step_vegas, "vegas_if_stale": step_vegas_if_stale, "build": step_build, "other_slates": step_other_slates,
    "results": step_results, "publish": step_publish,
    "nba_salaries": step_nba_salaries, "nba_vegas_if_stale": step_nba_vegas_if_stale,
    "nba_stats_if_missing": step_nba_stats_if_missing, "nba_build": step_nba_build,
}


def _acquire_lock(wait: bool):
    """Exclusive lock on data/.pipeline.lock so two runs never write the same files at once."""
    config.DATA.mkdir(parents=True, exist_ok=True)
    f = open(config.DATA / ".pipeline.lock", "w")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            if not wait or time.monotonic() >= deadline:
                f.close()
                return None
            time.sleep(LOCK_POLL_SECONDS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", required=True)
    ap.add_argument("--salary-csv", help="use a manually downloaded DKSalaries.csv")
    ap.add_argument("--results-file", help="import one DraftKings contest-standings or entry-history file")
    ap.add_argument("--today", help="override today's date (YYYY-MM-DD), for testing")
    args = ap.parse_args(argv)
    if args.stage not in STAGES:
        ap.error(f"--stage must be one of {sorted(STAGES)}")
    config.LOGS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", force=True,
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(config.LOGS / "pipeline.log")])
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    lock = _acquire_lock(wait=args.stage != "results")
    if lock is None:
        if args.stage == "results":
            log.info("results: another pipeline run is in progress — will retry on the next Downloads change")
            return 0
        log.error("Another pipeline run has been going for over %d minutes, so the %s run was not started. "
                  "Try again later.", LOCK_WAIT_SECONDS // 60, args.stage)
        return 1
    try:
        return _run(args, today)
    finally:
        lock.close()


def _run(args, today) -> int:
    if args.stage == "results" and not args.results_file and not _new_results_waiting():
        log.info("results: no new contest-standings or entry-history file — nothing to do")   # keep the last import's status
        return 0
    if args.stage == "nba":                   # NBA never touches the NFL run_status.json
        status_path = nba_config.PUBLISHED_NBA / "run_status.json"
    else:
        status_path = config.PUBLISHED / ("results_status.json" if args.stage == "results" else "run_status.json")
    status = RunStatus(status_path, args.stage)
    ok = True
    steps = STAGES[args.stage]
    for name in [n for n in steps if n != "publish"]:
        log.info("── %s ──", name)
        try:
            with status.step(name) as rec:
                rec["message"] = STEP_FUNCS[name](today, args) or ""
            log.info("%s ok: %s", name, rec["message"])
        except Exception:
            log.exception("%s failed — stopping this run", name)
            ok = False
            break
    status.finish(ok)
    if "publish" in steps:                    # after finish, so the committed status is final (even on failure)
        try:
            msg = STEP_FUNCS["publish"](today, args) or ""
        except Exception as e:
            msg = f"WARNING: publishing failed — {type(e).__name__}"
        log.info("publish: %s", msg)
        status.data["publish"] = msg
        status._write()                       # local-only record of the publish outcome
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
