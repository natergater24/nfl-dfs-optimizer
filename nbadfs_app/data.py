"""Load the NBA engine's published files (data/published/nba) for the app and regenerate the simulations."""
from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from nbadfs import config as nba_config
from nbadfs.build import sims_fingerprint
from nbadfs.late_swap import started_games
from nbadfs.simulate import simulate
from nfldfs import config
from nfldfs import entries as entries_mod
from nfldfs import player_history
from nfldfs.sim_eval import lineup_scores
from nfldfs_app.ui import EASTERN, to_eastern

LINEUP_INFO = ["name", "team", "opp", "game", "positions", "slots", "salary", "median", "floor", "ceiling",
               "own_pct", "tier", "playable", "status"]
LINEUP_INJURY = ["inj_tag", "inj_class", "lean", "body_part", "news_headline", "news_story", "news_published"]


def published_dir() -> Path:
    env = os.environ.get("NFLDFS_PUBLISHED")
    return Path(env) / "nba" if env else config.PUBLISHED / "nba"


def _json(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def load_slates(nba_dir: Path) -> list[dict] | None:
    """Today's slates from slates.json; None when nothing was ever published, [] on an off day."""
    return _json(Path(nba_dir) / "slates.json")


def load_run_status(nba_dir: Path) -> dict:
    return _json(Path(nba_dir) / "run_status.json") or {}


def now_et() -> dt.datetime:
    """Now as a naive America/New_York datetime (Streamlit Cloud runs on UTC). Env NBA_NOW_ET (ISO) overrides it."""
    env = os.environ.get("NBA_NOW_ET")
    if env:
        return _naive_et(dt.datetime.fromisoformat(env))
    return dt.datetime.now(EASTERN).replace(tzinfo=None)


def _naive_et(when: dt.datetime) -> dt.datetime:
    return when.astimezone(EASTERN).replace(tzinfo=None) if when.tzinfo is not None else when


def _naive_tip(iso) -> dt.datetime | None:
    when = to_eastern(iso)
    return None if when is None else when.replace(tzinfo=None)


def _meta_games(meta: dict) -> list[dict]:
    games = meta.get("games") if isinstance(meta, dict) else None
    return games if isinstance(games, list) else []          # builds before the games list stored an int


def slate_tips(nba_dir: Path, slates: list[dict]) -> dict[int, list[str]]:
    """draft_group_id -> its games' tip times (naive ET ISO) from each slate's build_meta.json; slates without
    a games list are left out (default_slate then uses the slate's start)."""
    out = {}
    for s in slates:
        dg = s.get("draft_group_id")
        try:
            games = _meta_games(_json(Path(nba_dir) / str(dg) / "build_meta.json"))
        except (OSError, ValueError):
            games = []
        tips = [g["tip"] for g in games if g.get("tip")]
        if tips:
            out[int(dg)] = tips
    return out


def default_slate(slates: list[dict], now_et: dt.datetime, tips: dict | None = None) -> int:
    """Index of the slate to show first, among published ones: the earliest whose first game hasn't tipped;
    else the latest-starting one that still has an untipped game; else the latest-starting (0 if none).
    `tips` (draft_group_id -> tip ISO strings, see slate_tips) supplies the games still to play; a slate
    without tips counts as one game at its start."""
    now = _naive_et(now_et)
    tips = tips or {}
    rows = []
    for i, s in enumerate(slates):
        if not s.get("published"):
            continue
        times = [t for t in (_naive_tip(x) for x in tips.get(s.get("draft_group_id"), [])) if t is not None]
        start = _naive_tip(s.get("start")) or (min(times) if times else None)
        if start is None:
            continue
        rows.append((start, i, times or [start]))
    if not rows:
        published = [i for i, s in enumerate(slates) if s.get("published")]
        return published[-1] if published else 0
    rows.sort(key=lambda r: (r[0], r[1]))
    for start, i, _ in rows:
        if start > now:
            return i
    left = [r for r in rows if any(t > now for t in r[2])]
    return (left or rows)[-1][1]


def _total_text(total) -> str:
    return "—" if total is None or pd.isna(total) else f"{float(total):g}"


def _spread_text(g: dict) -> str:
    s = g.get("home_spread")
    if s is None or pd.isna(s):
        return "—"
    s = float(s)
    if s == 0:
        return "PK"
    return f"{g['home'] if s < 0 else g['away']} −{abs(s):g}"


def _clock(when: dt.datetime) -> str:
    return f"{when.hour % 12 or 12}:{when:%M} {'AM' if when.hour < 12 else 'PM'}"


GAMES_COLUMNS = ["Tip", "Game", "Total", "Spread", "started"]


def games_table(meta: dict, now_et: dt.datetime) -> pd.DataFrame:
    """The slate's games from build meta: tip (h:mm PM, ET), away @ home, total, favourite's spread, started."""
    games = [g for g in _meta_games(meta) if g.get("tip") and g.get("game")]
    if not games:
        return pd.DataFrame(columns=GAMES_COLUMNS)
    started = started_games(pd.DataFrame({"game": [g["game"] for g in games], "tip": [g["tip"] for g in games]}),
                            _naive_et(now_et))
    return pd.DataFrame({
        "Tip": [_clock(_naive_tip(g["tip"])) for g in games],
        "Game": [f"{g.get('away', '?')} @ {g.get('home', '?')}" for g in games],
        "Total": [_total_text(g.get("total")) for g in games],
        "Spread": [_spread_text(g) for g in games],
        "started": [g["game"] in started for g in games]})


STALE_WARNING = "⚠ Built before {away} @ {home} tipped off ({tip} ET) — refresh for the latest news."


def stale_warning(meta: dict, now_et: dt.datetime) -> str | None:
    """Warning copy for the latest game that tipped after this build was made (built < tip <= now), else None."""
    built = to_eastern((meta or {}).get("built_at_utc"))
    if built is None:
        return None
    built, now = built.replace(tzinfo=None), _naive_et(now_et)
    hits = [(t, g) for g in _meta_games(meta) if (t := _naive_tip(g.get("tip"))) is not None and built < t <= now]
    if not hits:
        return None
    tip, g = max(hits, key=lambda h: h[0])
    return STALE_WARNING.format(away=g.get("away", "?"), home=g.get("home", "?"), tip=_clock(tip))


def rebuilt_after_tip(meta: dict, now_et: dt.datetime) -> str | None:
    """"AWAY @ HOME" of the slate's first started game when this build was made after it tipped (so the shown
    recommendation may not be the lineup Nathan entered earlier), else None."""
    built = to_eastern((meta or {}).get("built_at_utc"))
    if built is None:
        return None
    built, now = built.replace(tzinfo=None), _naive_et(now_et)
    started = [(t, g) for g in _meta_games(meta) if (t := _naive_tip(g.get("tip"))) is not None and t <= now]
    if not started:
        return None
    tip, g = min(started, key=lambda h: h[0])
    return f"{g.get('away', '?')} @ {g.get('home', '?')}" if tip < built else None


REBUILT_WARNING = ("This slate was rebuilt after {game} tipped, so this recommendation may not be the lineup you "
                   "entered. Send your real entry to 🛠 My Lineup and re-pick there.")


def slate_label(s: dict) -> str:
    start = to_eastern(s.get("start"))
    when = f"{_clock(start)} ET" if start else "time TBD"
    return f"{s.get('name', 'Slate')} · {when} · {s.get('games', '?')} games"


@dataclass
class SlateData:
    dg: int
    pool: pd.DataFrame
    lineups: pd.DataFrame
    swaps: pd.DataFrame
    field: np.ndarray
    meta: dict
    row_of: dict = dc_field(default_factory=dict)
    backups: pd.DataFrame = dc_field(default_factory=pd.DataFrame)     # injury_backups.parquet (empty for old builds)

    def __post_init__(self):
        self.row_of = {int(d): i for i, d in enumerate(self.pool["dk_id"])}


def slate_stamp(nba_dir: Path, dg) -> tuple:
    folder = Path(nba_dir) / str(dg)
    return tuple((f.name, f.stat().st_mtime) for f in sorted(folder.glob("*")) if f.is_file())


LINEUP_MATCHUP = ["mu_group", "mu_rank", "mu_ratio", "mu_label", "mu_color", "mu_text"]


def load_slate(nba_dir: Path, dg) -> SlateData:
    """One slate's published files. The pool is read as-is: its row order is the order the build simulated."""
    folder = Path(nba_dir) / str(dg)
    pool = pd.read_parquet(folder / "pool.parquet")
    pool["slots"] = [list(s) for s in pool["slots"]]
    extra = [c for c in (*LINEUP_INJURY, *LINEUP_MATCHUP) if c in pool.columns]   # older builds lack these
    lineups = pd.read_parquet(folder / "lineups.parquet").merge(pool[["dk_id", *LINEUP_INFO, *extra]], on="dk_id",
                                                                how="left")
    bk = folder / "injury_backups.parquet"
    return SlateData(dg=int(dg), pool=pool, lineups=lineups, swaps=pd.read_parquet(folder / "swaps.parquet"),
                     field=np.load(folder / "field.npy").astype(np.int64),
                     meta=_json(folder / "build_meta.json") or {},
                     backups=pd.read_parquet(bk) if bk.exists() else pd.DataFrame())


@st.cache_resource(show_spinner=False, max_entries=4)
def _sims(dg: int, built_at: str, n_sims: int, seed: int, _pool: pd.DataFrame) -> np.ndarray:
    return simulate(_pool, n_sims, seed)


def sims_for(slate: SlateData) -> np.ndarray:
    """The build's simulations, regenerated from the published pool + seed (cached per slate build)."""
    m = slate.meta
    return _sims(slate.dg, str(m.get("built_at_utc", "")), int(m["n_sims"]), int(m["seed"]), slate.pool)


def sims_mismatch(slate: SlateData) -> bool:
    """True when the regenerated sims differ from the Mac's build (different numpy). Old builds w/o a fingerprint: False."""
    want = slate.meta.get("sims_fingerprint")
    return bool(want) and sims_fingerprint(sims_for(slate)) != want


@st.cache_resource(show_spinner=False, max_entries=4)
def _field_scores(dg: int, built_at: str, n_sims: int, seed: int, _sims_arr, _field) -> np.ndarray:
    return lineup_scores(_sims_arr, _field)


def field_scores_for(slate: SlateData) -> np.ndarray:
    m = slate.meta
    return _field_scores(slate.dg, str(m.get("built_at_utc", "")), int(m["n_sims"]), int(m["seed"]),
                         sims_for(slate), slate.field)


# ── 📒 My Results ──────────────────────────────────────────────────────────────────────────────────────

RESULTS_FILES = ("entries.parquet", "player_days.parquet", "contests.parquet")
CONTEST_MAP_COLUMNS = ["contest_id", "draft_group_id", "slate_date", "slate_name", "contest_name", "entry_fee"]
UNKNOWN_SLATE = "Unknown slate"


def history_dir() -> Path:
    """data/history/nba next to the published folder (NFLDFS_PUBLISHED points tests at a temp data/published)."""
    env = os.environ.get("NFLDFS_PUBLISHED")
    return Path(env).parent / "history" / "nba" if env else nba_config.HISTORY_NBA


def nba_season(slate_date) -> str:
    """NBA season label of a game date: October through September, e.g. 2026-10-01 … 2027-09-30 → "2026-27"."""
    try:
        d = slate_date if isinstance(slate_date, dt.date) else dt.date.fromisoformat(str(slate_date)[:10])
    except ValueError:
        return str(slate_date)[:4]
    start = d.year if d.month >= 10 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def results_stamp(history_dir: Path) -> tuple:
    folder = Path(history_dir)
    return tuple((f, (folder / f).stat().st_mtime if (folder / f).exists() else 0.0) for f in RESULTS_FILES)


@dataclass
class NbaResults:
    entries: pd.DataFrame
    player_days: pd.DataFrame
    contests: pd.DataFrame


@st.cache_resource(show_spinner=False, max_entries=2)
def _results(history_dir: str, stamp: tuple) -> NbaResults:
    folder = Path(history_dir)
    c = folder / "contests.parquet"
    return NbaResults(entries=entries_mod.load_entries(folder / "entries.parquet"),
                      player_days=player_history.load(folder / "player_days.parquet"),
                      contests=pd.read_parquet(c) if c.exists() else pd.DataFrame(columns=CONTEST_MAP_COLUMNS))


def load_results(history_dir: Path) -> NbaResults:
    """The NBA history files (empty frames when missing), cached until one of them changes."""
    return _results(str(history_dir), results_stamp(history_dir))


def slate_names(entries: pd.DataFrame, contests: pd.DataFrame) -> pd.Series:
    """Slate name of each entry, by contest_id ("Unknown slate" when the contest isn't in the map)."""
    if contests is None or not len(contests) or not {"contest_id", "slate_name"} <= set(contests.columns):
        return pd.Series(UNKNOWN_SLATE, index=entries.index, dtype=object)
    names = (contests.assign(contest_id=contests["contest_id"].astype(str))
             .drop_duplicates("contest_id", keep="last").set_index("contest_id")["slate_name"])
    out = entries["contest_id"].astype(str).map(names)
    return out.where(out.notna() & (out.astype(str) != ""), UNKNOWN_SLATE).astype(object)
