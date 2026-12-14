"""NBA My Results helpers: parse DK NBA standings lineups, build entry rows, match standings to archived slates."""
from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd

from nfldfs import entries as _e
from nfldfs import player_history as _ph
from nfldfs.results import match_share
from nfldfs.teams import normalize_name

from .config import NBA_CONTEST_TYPES
from .rules import ROSTER_SLOTS, SLOT_POSITIONS

log = logging.getLogger(__name__)
_ARCHIVED_POOL = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d+)_pool\.parquet$")
NBA_SLOT_RE = re.compile(r"(?:^|\s)(PG|SG|SF|PF|C|G|F|UTIL)\s+")


def parse_lineup(text) -> list[tuple[str, str]]:
    parts = NBA_SLOT_RE.split(" " + str(text or "").strip())
    it = iter(parts[1:])
    return [(slot, name.strip()) for slot, name in zip(it, it)]


def match_lineup_ids(pairs, pool: pd.DataFrame) -> list[int | None]:
    keys = pool["name"].map(normalize_name)
    pos = pool["positions"].fillna("").map(lambda p: set(p.split("/")))
    ids = []
    for slot, name in pairs:
        ok = SLOT_POSITIONS.get(slot, set())
        hit = pool[(keys == normalize_name(name)) & pos.map(lambda s: bool(ok & s))]
        ids.append(int(hit["dk_id"].iloc[0]) if len(hit) else None)
    return ids


def build_entry_rows(mine: pd.DataFrame, pool: pd.DataFrame, slate_lineups, my_builds, slate_date: str,
                     contest_id: str, contest: dict | None = None) -> pd.DataFrame:
    contest = contest or {}
    name = str(contest.get("contest_name") or "")
    fee = contest.get("entry_fee")
    medians = pool.set_index("dk_id")["median"]
    rows = []
    for r in mine.itertuples(index=False):
        ids = match_lineup_ids(parse_lineup(r.lineup), pool)
        complete = len(ids) == len(ROSTER_SLOTS) and all(i is not None for i in ids)
        ctype = _e.guess_contest_type(name, r.field_size)
        rows.append({
            "entry_id": str(r.entry_id), "contest_id": str(contest_id), "slate_date": str(slate_date),
            "contest_name": name, "contest_type": ctype,
            "entry_fee": float(fee) if fee is not None and not pd.isna(fee) else np.nan, "winnings": np.nan,
            "place": float(r.place), "field_size": float(r.field_size), "points": float(r.points),
            "players": ",".join(str(i) for i in ids if i is not None),
            "projected": float(medians.reindex(ids).sum()) if complete else np.nan,
            "lineup_source": _e.lineup_source(ids, slate_lineups, my_builds, prefer=ctype,
                                              types=NBA_CONTEST_TYPES),
            "typed_fields": ""})
    return _e._coerce(pd.DataFrame(rows, columns=_e.ENTRY_COLUMNS)) if rows else _e.empty_entries()


def archived_candidates(archive_dir, as_of: dt.date, days: int = 7) -> list[tuple[str, int, Path]]:
    """(slate_date, draft_group_id, pool_path) for archived NBA pools dated as_of - days … as_of, oldest first."""
    root = Path(archive_dir)
    if not root.is_dir():
        return []
    lo = as_of - dt.timedelta(days=days)
    out = []
    for p in root.iterdir():
        m = _ARCHIVED_POOL.match(p.name)
        if not m:
            continue
        try:
            day = dt.date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if lo <= day <= as_of:
            out.append((m.group(1), int(m.group(2)), p))
    return sorted(out)


def pick_slate(standings: pd.DataFrame, candidates) -> tuple[str, int, float] | None:
    """The archived slate the standings belong to: highest match share; at a tie, the slate with the fewest
    playable players (a Main slate inside an all-day slate), then the latest date."""
    best = None
    for slate_date, dg, path in candidates:
        try:
            pool = pd.read_parquet(path)
        except Exception:
            log.exception("archived NBA pool %s unreadable", path)
            continue
        share = match_share(standings, pool)
        size = int(pool["playable"].astype(bool).sum()) if "playable" in pool.columns else len(pool)
        key = (share, -size, str(slate_date))
        if best is None or key > best[0]:
            best = (key, (str(slate_date), int(dg), share))
    return best[1] if best else None


def player_day_rows(pool: pd.DataFrame, slate_date: str) -> pd.DataFrame:
    """The slate's projected players in the NFL player-history schema (position = DK positions; matchup label/color when the pool has them)."""
    p = pool[_ph.projected(pool)].copy()
    p["position"] = p["positions"]
    for c in ("mu_label", "mu_color"):     # pools built before matchup ratings have neither column
        p[c] = p[c].fillna("").astype(str) if c in p.columns else ""
    p["slate_date"] = str(slate_date)
    p["actual_pts"] = np.nan
    p["actual_own"] = np.nan
    return _ph._coerce(p.reset_index(drop=True))


def standings_actuals(standings: pd.DataFrame, pool: pd.DataFrame) -> pd.DataFrame:
    """dk_id, actual_pts, actual_own for the pool's players (by name; unlisted players were 0% drafted)."""
    actual = standings.assign(k=standings["name"].map(normalize_name)).drop_duplicates("k").set_index("k")
    k = pool["name"].map(normalize_name)
    return pd.DataFrame({"dk_id": pool["dk_id"].astype("int64").to_numpy(),
                         "actual_pts": k.map(actual["actual_pts"]).to_numpy(),
                         "actual_own": k.map(actual["actual_own"]).fillna(0.0).to_numpy()})
