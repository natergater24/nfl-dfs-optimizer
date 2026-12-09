from datetime import datetime

import numpy as np
import pytest

from nbadfs import late_swap as LS
from nbadfs import lineups as L
from nbadfs.config import NBA_CONTEST_TYPES
from nbadfs.optimizer import InfeasibleError
from nbadfs.ownership import sample_field
from nbadfs.rules import ROSTER_SLOTS, validate_lineup
from nfldfs.injuries import classify
from nfldfs.sim_eval import contest_metric, lineup_scores

from .slate_fixture import ready_pool, slate_pool

EARLY, LATE = "2026-10-24T19:00:00", "2026-10-24T21:30:00"
NOW = datetime(2026, 10, 24, 20, 0)
CONTEST = NBA_CONTEST_TYPES["double_up"]


def _legal(pool, ids):
    players = pool.set_index("dk_id").loc[list(ids)].reset_index()
    return validate_lineup(players, list(ROSTER_SLOTS)) == []


@pytest.fixture(scope="module")
def slate():
    """4 games, A0@H0 tips at 19:00, the rest at 21:30; lineup has exactly 3 players from A0@H0."""
    pool, sims = ready_pool(slate_pool(), n_sims=800)
    early_game = pool["game"].iat[0]
    pool["tip"] = np.where(pool["game"] == early_game, EARLY, LATE)
    field = sample_field(pool, 200, np.random.default_rng(5))
    g0 = pool[pool["game"] == early_game].sort_values("median", ascending=False)
    three = [int(d) for d in g0["dk_id"].iloc[:3]]
    rest = [int(d) for d in g0["dk_id"].iloc[3:]]
    lineup, _ = L.best_lineup(pool, sims, field, CONTEST, locks=three, excludes=rest, n_candidates=2)
    return pool, sims, field, early_game, lineup, three


def _started_in(pool, game, ids):
    by = pool.set_index("dk_id")
    return [d for d in ids if by.at[d, "game"] == game]


def test_started_games_and_in_progress(slate):
    pool, _, _, early_game, _, _ = slate
    assert LS.started_games(pool, NOW) == {early_game}
    assert LS.in_progress_ids(pool, NOW) == {int(d) for d in pool.loc[pool.game == early_game, "dk_id"]}
    assert LS.started_games(pool, datetime(2026, 10, 24, 18, 59)) == set()
    assert LS.started_games(pool, datetime(2026, 10, 24, 21, 30)) == set(pool["game"])   # tip <= now


def test_repick_keeps_started_players_in_slots(slate):
    pool, sims, field, early_game, lineup, three = slate
    pool = pool.copy()
    late_one = next(d for d in lineup if d not in three)
    pool.loc[pool.dk_id == late_one, ["playable", "status"]] = [False, "O"]   # forces >= 1 change
    r = LS.repick(pool, sims, field, CONTEST, lineup, NOW, n_candidates=2)
    for k, d in enumerate(lineup):
        if d in three:
            assert r.ids[k] == d
    assert sorted(r.kept) == sorted(three)
    assert sorted(_started_in(pool, early_game, r.ids)) == sorted(three)
    assert r.changed and late_one in lineup and late_one not in r.ids and _legal(pool, r.ids)
    assert set(r.changed) == set(r.ids) - set(lineup)


def test_repick_never_adds_started_player_unless_locked(slate):
    pool, sims, field, early_game, lineup, three = slate
    g0 = pool[(pool.game == early_game) & ~pool.dk_id.isin(lineup)]
    star = int(g0.sort_values("salary")["dk_id"].iat[0])               # cheap enough to fit next to the fixed 3
    r = LS.repick(pool, sims, field, CONTEST, lineup, NOW, n_candidates=2)
    assert star not in r.ids
    r2 = LS.repick(pool, sims, field, CONTEST, lineup, NOW, locks=[star], n_candidates=2)
    assert star in r2.ids and _legal(pool, r2.ids)
    assert all(r2.ids[k] == d for k, d in enumerate(lineup) if d in three)


def test_started_out_player_stays_fixed(slate):
    pool, sims, field, _, lineup, three = slate
    pool = pool.copy()
    pool.loc[pool.dk_id == three[0], ["playable", "status"]] = [False, "O"]
    r = LS.repick(pool, sims, field, CONTEST, lineup, NOW, n_candidates=2)
    assert r.ids[lineup.index(three[0])] == three[0] and three[0] in r.kept


def test_untipped_out_player_replaced(slate):
    pool, sims, field, _, lineup, three = slate
    pool = pool.copy()
    out = [d for d in lineup if d not in three][-1]
    pool.loc[pool.dk_id == out, ["playable", "status"]] = [False, "O"]
    r = LS.repick(pool, sims, field, CONTEST, lineup, NOW, n_candidates=2)
    assert out not in r.ids and out not in r.kept


def test_repick_all_started_returns_unchanged(slate):
    pool, sims, field, _, lineup, _ = slate
    r = LS.repick(pool, sims, field, CONTEST, lineup, datetime(2026, 10, 24, 23, 59), n_candidates=2)
    assert r.ids == lineup and r.changed == [] and r.kept == lineup
    assert r.message == "All games have started — nothing left to change."
    expect = contest_metric(lineup_scores(sims, [L.to_rows(pool, lineup)]), lineup_scores(sims, field),
                            CONTEST["metric"])[0]
    assert r.metric == pytest.approx(float(expect))


def test_repick_infeasible_message(slate):
    pool, sims, field, _, lineup, three = slate
    pool = pool.copy()
    pool.loc[pool.dk_id.isin(three), "salary"] = 15_000
    with pytest.raises(InfeasibleError, match=r"\$45,000.*\$5,000"):
        LS.repick(pool, sims, field, CONTEST, lineup, NOW, n_candidates=2)


def test_repick_before_tip_equals_best_lineup(slate):
    pool, sims, field, _, lineup, three = slate
    before = datetime(2026, 10, 24, 18, 0)
    ex = [int(pool.dk_id.iat[-1])]
    r = LS.repick(pool, sims, field, CONTEST, lineup, before, locks=three[:1], excludes=ex, n_candidates=2)
    ids, metric = L.best_lineup(pool, sims, field, CONTEST, locks=three[:1], excludes=ex, n_candidates=2)
    assert r.ids == ids and r.metric == pytest.approx(metric) and r.kept == []


def test_started_constraints(slate):
    pool, _, _, early_game, lineup, three = slate
    other = int(pool[(pool.game == early_game) & ~pool.dk_id.isin(lineup)].dk_id.iat[0])
    fixed, exclude = LS.started_constraints(pool, lineup, NOW, locks=[other])
    assert fixed == {ROSTER_SLOTS[k]: d for k, d in enumerate(lineup) if d in three}
    assert exclude == LS.in_progress_ids(pool, NOW) - set(three) - {other}


def test_injury_backups_respects_started_games(slate):
    pool, _, field, early_game, lineup, three = slate
    p = pool.drop(columns=["own_pct", "tier"]).copy()
    p["floor"] = np.nan
    p["ceiling"] = np.nan
    # a cheap superstar in the started game who fits every slot: the unconstrained backup would bring him in
    star = int(p[(p.game == early_game) & ~p.dk_id.isin(lineup)].dk_id.iat[0])
    m = p.dk_id == star
    p.loc[m, ["median", "sd", "salary"]] = [90.0, 29.0, 3000]
    p.loc[m, "slots"] = p.loc[m, "slots"].map(lambda _: list(ROSTER_SLOTS))
    tagged_late = [d for d in lineup if d not in three][0]
    p.loc[p.dk_id.isin([tagged_late, three[0]]), "status"] = "Q"
    tagged, sims = ready_pool(classify(p.assign(lean="")), n_sims=800)
    fs = lineup_scores(sims, field)
    free = L.injury_backups(tagged, sims, fs, lineup, CONTEST)
    assert star in {int(i) for ins in free.in_dk_ids for i in ins}               # not vacuous
    assert three[0] in set(free.tagged_dk_id)
    fixed, exclude = LS.started_constraints(tagged, lineup, NOW)
    for fx in (fixed, set(fixed.values())):
        bk = L.injury_backups(tagged, sims, fs, lineup, CONTEST, fixed=fx, exclude=exclude)
        assert set(bk.tagged_dk_id) == {tagged_late}                              # no row for a started player
        assert not {int(i) for ins in bk.in_dk_ids for i in ins} & exclude
        assert not {int(i) for outs in bk.out_dk_ids for i in outs} & set(three)


def test_repick_drops_app_minimum_when_started_players_are_cheap(slate):
    pool, sims, field, _, lineup, three = slate
    pool = pool.copy()
    pool.loc[pool.dk_id.isin(three), "salary"] = 3000
    pool.loc[~pool.dk_id.isin(three), "salary"] = pool.loc[~pool.dk_id.isin(three), "salary"].clip(upper=7000)
    r = LS.repick(pool, sims, field, CONTEST, lineup, NOW, n_candidates=2)   # $9,000 + 5 x $7,000 < $49,000
    assert all(r.ids[k] == d for k, d in enumerate(lineup) if d in three) and _legal(pool, r.ids)
    assert pool.set_index("dk_id").loc[r.ids, "salary"].sum() < 49_000
    assert r.message.endswith("Below the $49,000 app minimum (DraftKings doesn't require one).")
    plain = LS.repick(slate[0], sims, field, CONTEST, lineup, NOW, n_candidates=2)
    assert "app minimum" not in plain.message


def test_repick_infeasible_not_salary_is_neutral(slate):
    pool, sims, field, _, lineup, three = slate
    late = next(d for d in lineup if d not in three)
    with pytest.raises(InfeasibleError, match=r"^Can't re-pick around the 3 started player\(s\)") as e:
        LS.repick(pool, sims, field, CONTEST, lineup, NOW, locks=[late], excludes=[late], n_candidates=2)
    assert "$" not in str(e.value)


def test_started_games_tz_aware_now(slate):
    from datetime import timezone
    pool, _, _, early_game, _, _ = slate
    assert LS.started_games(pool, datetime(2026, 10, 24, 23, 30, tzinfo=timezone.utc)) == {early_game}  # 19:30 EDT
    assert LS.started_games(pool, datetime(2026, 10, 24, 22, 59, tzinfo=timezone.utc)) == set()         # 18:59 EDT
    dec = pool.assign(tip=pool["tip"].str.replace("2026-10-24", "2026-12-08"))
    assert LS.started_games(dec, datetime(2026, 12, 9, 0, 30, tzinfo=timezone.utc)) == {early_game}     # 19:30 EST
    assert LS.started_games(dec, datetime(2026, 12, 8, 23, 59, tzinfo=timezone.utc)) == set()           # 18:59 EST
