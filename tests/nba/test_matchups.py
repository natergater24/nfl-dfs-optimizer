import numpy as np
import pandas as pd

from nbadfs import matchups as M
from nbadfs.vegas import TEAM_ABBR
from nfldfs.matchups import matchup_color, matchup_label
from tests.nba.slate_fixture import box_scores, slate_pool


def _row(game, day, team, opp, pos, pts, **kw):
    base = dict(game_id=game, game_date=pd.Timestamp(day), athlete_id=hash((team, pos, pts)) % 10**6,
                athlete_display_name=f"{team}-{pos}", athlete_position_abbreviation=pos, team_abbreviation=team,
                opponent_team_abbreviation=opp, minutes=30.0, points=pts, three_point_field_goals_made=0,
                rebounds=0, assists=0, steals=0, blocks=0, turnovers=0, did_not_play=False)
    return {**base, **kw}


def _two_team_box(a_allows_g=30, b_allows_g=10):
    """Teams X and Y score on defenses A and B; A allows more to guards."""
    rows = []
    for g in range(3):
        day = f"2026-11-0{g + 1}"
        rows += [_row(10 + g, day, "X", "A", "G", a_allows_g), _row(10 + g, day, "X", "A", "F", 10),
                 _row(10 + g, day, "X", "A", "C", 10),
                 _row(20 + g, day, "Y", "B", "G", b_allows_g), _row(20 + g, day, "Y", "B", "F", 10),
                 _row(20 + g, day, "Y", "B", "C", 10)]
    return pd.DataFrame(rows)


def test_dvp_ranks_most_allowed_first():
    box = _two_team_box()
    box = pd.concat([box, pd.DataFrame([_row(10, "2026-11-01", "X", "A", "G", 99, did_not_play=True, minutes=0.0)])])
    dvp = M.defense_vs_position(box).set_index(["defense", "group"])
    assert list(dvp.columns) == ["allowed", "ratio", "rank"]
    assert dvp.loc[("A", "G"), "rank"] == 1 and dvp.loc[("B", "G"), "rank"] == 2
    assert dvp.loc[("A", "G"), "allowed"] == 30.0                        # the DNP row is ignored
    assert np.isclose(dvp.loc[("A", "G"), "ratio"], 30 / 20) and np.isclose(dvp.loc[("B", "G"), "ratio"], 10 / 20)
    assert dvp.loc[("A", "F"), "rank"] == 1 and dvp.loc[("B", "F"), "rank"] == 1     # ties: method="min"


def test_dvp_uses_last_n_games():
    box = _two_team_box()
    old = pd.DataFrame([_row(1, "2026-10-01", "X", "A", "G", 200)])     # A's oldest game: dropped with n_games=3
    dvp = M.defense_vs_position(pd.concat([box, old]), n_games=3).set_index(["defense", "group"])
    assert dvp.loc[("A", "G"), "allowed"] == 30.0
    dvp4 = M.defense_vs_position(pd.concat([box, old]), n_games=4).set_index(["defense", "group"])
    assert dvp4.loc[("A", "G"), "allowed"] == (3 * 30 + 200) / 4


def test_dk_points_bonus():
    box = pd.DataFrame([_row(1, "2026-11-01", "X", "A", "G", 10, rebounds=10, assists=10),
                        _row(1, "2026-11-01", "X", "A", "F", 10, rebounds=10)])
    dvp = M.defense_vs_position(box).set_index(["defense", "group"])
    assert dvp.loc[("A", "G"), "allowed"] == 10 + 12.5 + 15 + 3            # triple-double +3, counted once
    assert dvp.loc[("A", "F"), "allowed"] == 10 + 12.5 + 1.5               # double-double +1.5


def test_espn_codes_map_to_dk():
    espn = ["GS", "NO", "NY", "SA", "UTAH", "WSH"]                         # ESPN's real codes, hard-coded
    dk = ["GSW", "NOP", "NYK", "SAS", "UTA", "WAS"]
    teams = [t for t in sorted(TEAM_ABBR.values()) if t not in dk] + espn
    dvp = M.defense_vs_position(box_scores(teams))
    assert set(dk) <= set(dvp["defense"]) and "PHX" in set(dvp["defense"])   # ESPN and DK both use PHX
    assert set(TEAM_ABBR.values()) == set(dvp["defense"])
    assert set(espn).isdisjoint(set(dvp["defense"]))
    assert set(dvp["group"]) == {"G", "F", "C"} and len(dvp) == 90
    assert dvp.groupby("group")["rank"].min().eq(1).all()


def test_add_matchups_text_and_colors():
    pool = slate_pool(n_games=1, per_team=3)
    pool.loc[0, "positions"] = "PG/SG"
    pool.loc[1, "positions"] = "C"
    opp0 = pool.loc[0, "opp"]
    dvp = pd.DataFrame({"defense": [opp0], "group": ["G"], "allowed": [45.0], "ratio": [1.05], "rank": [8]})
    out = M.add_matchups(pool, dvp)
    assert len(out) == len(pool)
    assert out.loc[0, "mu_group"] == "G" and out.loc[0, "mu_rank"] == 8
    assert out.loc[0, "mu_label"] == "Good" == matchup_label(1.05)
    assert out.loc[0, "mu_color"] == matchup_color(1.05)
    assert out.loc[0, "mu_text"] == "Good · 8th-easiest for G"
    assert out.loc[0, "mu_ratio"] == 1.05
    assert out.loc[1, "mu_group"] == "C" and np.isnan(out.loc[1, "mu_rank"])     # no C rating for that defense
    assert out.loc[1, "mu_label"] == "" and out.loc[1, "mu_color"] == "" and out.loc[1, "mu_text"] == ""


def test_add_matchups_without_dvp_leaves_pool_unrated():
    pool = slate_pool(n_games=1, per_team=2)
    assert M.add_matchups(pool, None).equals(pool)


def test_download_boxscores_uses_fresh_copy_and_falls_back(tmp_path):
    import requests

    class S:
        def __init__(self, fail):
            self.fail, self.urls = fail, []

        def get(self, url, timeout):
            self.urls.append(url)
            if self.fail:
                raise requests.ConnectionError("down")
            return type("R", (), {"content": b"PAR1", "raise_for_status": lambda self: None})()

    ok = S(False)
    p = M.download_boxscores(2027, tmp_path, session=ok)
    assert p == tmp_path / "player_box_2027.parquet" and p.read_bytes() == b"PAR1"
    assert ok.urls == [M.BOX_URL.format(year=2027)]
    assert M.download_boxscores(2027, tmp_path, session=S(True)) == p          # fresh: no request
    import os
    os.utime(p, (0, 0))
    assert M.download_boxscores(2027, tmp_path, session=S(True)) == p          # stale copy beats failing
    try:
        M.download_boxscores(2028, tmp_path, session=S(True))
        raise AssertionError("expected ConnectionError")
    except requests.ConnectionError:
        pass
