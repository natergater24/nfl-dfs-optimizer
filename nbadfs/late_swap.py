"""Late swap: once some games have tipped, re-pick only the spots in games that haven't.

Times are naive America/New_York: `tip` in the pool is an ISO string "YYYY-MM-DDTHH:MM:SS" and `now_et` is a
naive ET datetime. A game has started when tip <= now_et. Players in the lineup whose game started stay in
their slot (even if Out); the app never brings in another started-game player unless Nathan locks him.
"""
from __future__ import annotations

from dataclasses import dataclass, field as _field
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from nfldfs.sim_eval import contest_metric, lineup_scores

from .config import MIN_SALARY_DEFAULT, SALARY_CAP
from .lineups import REBUILD_CANDIDATES, best_lineup, to_rows
from .optimizer import InfeasibleError, solve_lineup
from .rules import ROSTER_SLOTS

ALL_STARTED = "All games have started — nothing left to change."


@dataclass
class RepickResult:
    ids: list[int]                                      # dk_ids in ROSTER_SLOTS order
    metric: float
    kept: list[int] = _field(default_factory=list)      # lineup players fixed because their game started
    changed: list[int] = _field(default_factory=list)   # players new to the lineup
    message: str = ""


def _naive_et(now_et: datetime) -> datetime:
    if now_et.tzinfo is not None:
        now_et = now_et.astimezone(ZoneInfo("America/New_York")).replace(tzinfo=None)
    return now_et


def _started_mask(pool: pd.DataFrame, now_et: datetime) -> np.ndarray:
    tips = pd.to_datetime(pool["tip"], format="%Y-%m-%dT%H:%M:%S")
    return (tips <= pd.Timestamp(_naive_et(now_et))).to_numpy()


def started_games(pool: pd.DataFrame, now_et: datetime) -> set[str]:
    """Games whose tip time is at or before now_et (naive ET)."""
    return {str(g) for g in pool.loc[_started_mask(pool, now_et), "game"]}


def in_progress_ids(pool: pd.DataFrame, now_et: datetime) -> set[int]:
    """dk_ids of every player in a started game."""
    return {int(d) for d in pool.loc[_started_mask(pool, now_et), "dk_id"]}


def started_constraints(pool: pd.DataFrame, lineup, now_et: datetime, locks=()) -> tuple[dict[str, int], set[int]]:
    """(fixed, exclude) for a late-swap re-pick of `lineup` (dk_ids, ROSTER_SLOTS order): fixed maps slot ->
    dk_id for lineup players whose game started; exclude = every other started-game player not in `locks`.
    Pass both to best_lineup / injury_backups."""
    started = in_progress_ids(pool, now_et)
    fixed = {s: int(d) for s, d in zip(ROSTER_SLOTS, lineup) if int(d) in started}
    exclude = started - set(fixed.values()) - {int(d) for d in locks}
    return fixed, exclude


def repick(pool: pd.DataFrame, sims: np.ndarray, field: np.ndarray, contest: dict, lineup: list[int],
           now_et: datetime, *, locks=(), excludes=(), n_candidates: int = REBUILD_CANDIDATES,
           min_salary: int = MIN_SALARY_DEFAULT) -> RepickResult:
    """Best lineup that keeps `lineup`'s started-game players in their slots and changes only the rest.
    Raises InfeasibleError (naming the fixed salary and the cap left) when no such lineup exists."""
    lineup = [int(d) for d in lineup]
    started = started_games(pool, now_et)
    if not started:
        ids, metric = best_lineup(pool, sims, field, contest, locks=locks, excludes=excludes,
                                  n_candidates=n_candidates, min_salary=min_salary)
        return RepickResult(ids, metric, [], [d for d in ids if d not in lineup],
                            "No games have started — full re-pick.")
    if started >= {str(g) for g in pool["game"]}:
        metric = contest_metric(lineup_scores(sims, [to_rows(pool, lineup)]), lineup_scores(sims, field),
                                contest["metric"])
        return RepickResult(lineup, float(metric[0]), list(lineup), [], ALL_STARTED)
    fixed, exclude = started_constraints(pool, lineup, now_et, locks)
    excl = set(excludes) | exclude
    below_min = ""
    try:
        ids, metric = best_lineup(pool, sims, field, contest, locks=locks, excludes=excl,
                                  n_candidates=n_candidates, min_salary=min_salary, fixed=fixed)
    except InfeasibleError as e:
        if not fixed:
            raise
        try:   # cheap started players can leave the app's minimum out of reach; DraftKings has no minimum
            ids, metric = best_lineup(pool, sims, field, contest, locks=locks, excludes=excl,
                                      n_candidates=n_candidates, min_salary=0, fixed=fixed)
            below_min = f" Below the ${min_salary:,} app minimum (DraftKings doesn't require one)."
        except InfeasibleError as e2:
            raise _repick_error(pool, fixed, locks, excl, e2) from e
    kept = list(fixed.values())
    changed = [d for d in ids if d not in lineup]
    return RepickResult(ids, metric, kept, changed,
                        f"Kept {len(kept)} player(s) whose games have started; changed {len(changed)}.{below_min}")


def _repick_error(pool, fixed: dict[str, int], locks, excludes, err: InfeasibleError) -> InfeasibleError:
    """Explain a failed re-pick: name the started players' salary and the cap left only when the cap is
    what blocks it (the same constraints solve with an unlimited cap)."""
    head = f"Can't re-pick around the {len(fixed)} started player(s)"
    try:
        solve_lineup(pool, pool["median"].to_numpy(float), min_salary=0, max_salary=10**9, locks=locks,
                     excludes=excludes, fixed=fixed)
    except InfeasibleError:
        return InfeasibleError(f"{head}. ({err})")
    spent = int(pool.set_index("dk_id").loc[list(fixed.values()), "salary"].sum())
    return InfeasibleError(f"{head}: they use ${spent:,} of the cap, leaving ${SALARY_CAP - spent:,} for "
                           f"{len(ROSTER_SLOTS) - len(fixed)} open spot(s). ({err})")
