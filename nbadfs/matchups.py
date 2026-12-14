"""NBA matchup ratings: DraftKings points each defense allowed to guards, forwards and centers (display-only)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from nfldfs.matchups import _ordinal, matchup_color, matchup_label
from nfldfs.status import atomic_write_bytes

from .rules import dk_points
from .stats import MAX_AGE_H

BOX_URL = ("https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
           "espn_nba_player_boxscores/player_box_{year}.parquet")
ESPN_TO_DK = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS", "PHX": "PHO"}
N_GAMES = 10
GROUP_OF = {"PG": "G", "SG": "G", "SF": "F", "PF": "F", "C": "C"}
MATCHUP_COLUMNS = ["mu_group", "mu_rank", "mu_ratio", "mu_label", "mu_color", "mu_text"]
_STATS = ["points", "three_point_field_goals_made", "rebounds", "assists", "steals", "blocks", "turnovers"]
log = logging.getLogger(__name__)


def download_boxscores(year: int, dest_dir, session=None) -> Path:
    """Fetch player_box_{year}.parquet (year = season end year); reuse a copy under MAX_AGE_H hours old."""
    dest = Path(dest_dir) / f"player_box_{year}.parquet"
    if dest.exists() and time.time() - dest.stat().st_mtime < MAX_AGE_H * 3600:
        return dest
    s = session or requests.Session()
    try:
        r = s.get(BOX_URL.format(year=year), timeout=60)
        r.raise_for_status()
    except requests.RequestException as e:
        if dest.exists():                         # a stale copy beats no ratings; the caller warns
            log.warning("NBA box scores %s not refreshed (%s); using the cached copy", year, type(e).__name__)
            return dest
        raise
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(dest, r.content)
    return dest


def defense_vs_position(box: pd.DataFrame, n_games: int = N_GAMES) -> pd.DataFrame:
    """One row per (defense, group): mean DK points allowed per game over the defense's last `n_games` games,
    ratio to the league mean for that group, rank (1 = most allowed). Defense = DraftKings team code."""
    played = ~box["did_not_play"].fillna(False).astype(bool)
    mins = pd.to_numeric(box["minutes"], errors="coerce").fillna(0.0)
    b = box[played & (mins > 0)].copy()
    stats = [pd.to_numeric(b[c], errors="coerce").fillna(0.0).to_numpy() for c in _STATS]
    b["dk_pts"] = dk_points(*stats) if len(b) else np.zeros(0)     # dk_points includes the DD/TD bonuses
    b["defense"] = b["opponent_team_abbreviation"].map(lambda t: ESPN_TO_DK.get(t, t))
    b["group"] = b["athlete_position_abbreviation"].map(lambda p: GROUP_OF.get(p, p))
    b = b[b["group"].isin(["G", "F", "C"])]
    games = b[["defense", "game_id", "game_date"]].drop_duplicates(["defense", "game_id"])
    games = games.sort_values(["game_date", "game_id"], kind="stable")
    games = games[games.groupby("defense").cumcount(ascending=False) < n_games]
    b = b.merge(games[["defense", "game_id"]], on=["defense", "game_id"], how="inner")
    g = b.groupby(["defense", "game_id", "group"], as_index=False)["dk_pts"].sum()
    g = g.groupby(["defense", "group"], as_index=False)["dk_pts"].mean().rename(columns={"dk_pts": "allowed"})
    g["ratio"] = g["allowed"] / g.groupby("group")["allowed"].transform("mean")
    g["rank"] = g.groupby("group")["allowed"].rank(ascending=False, method="min").astype(int)
    return g[["defense", "group", "allowed", "ratio", "rank"]].reset_index(drop=True)


def add_matchups(pool: pd.DataFrame, dvp: pd.DataFrame | None) -> pd.DataFrame:
    """The pool plus mu_* columns for each player's opponent and position group; dvp None -> pool unchanged."""
    if dvp is None:
        return pool
    p = pool.drop(columns=[c for c in MATCHUP_COLUMNS if c in pool.columns])
    group = p["positions"].astype(str).map(lambda s: GROUP_OF.get(s.split("/")[0].strip(), ""))
    d = dvp.set_index(["defense", "group"])
    keys = pd.MultiIndex.from_arrays([p["opp"].astype(str), group])
    rank = d["rank"].astype(float).reindex(keys).to_numpy()
    ratio = d["ratio"].astype(float).reindex(keys).to_numpy()
    ok = ~np.isnan(ratio) & ~np.isnan(rank)
    labels = [matchup_label(r) if k else "" for r, k in zip(ratio, ok)]
    p = p.assign(mu_group=group.to_numpy(), mu_rank=np.where(ok, rank, np.nan),
                 mu_ratio=np.where(ok, np.round(ratio, 3), np.nan), mu_label=labels,
                 mu_color=[matchup_color(r) if k else "" for r, k in zip(ratio, ok)])
    p["mu_text"] = [f"{lab} · {_ordinal(int(rk))}-easiest for {grp}" if k else ""
                    for lab, rk, grp, k in zip(labels, rank, p["mu_group"], ok)]
    return p
