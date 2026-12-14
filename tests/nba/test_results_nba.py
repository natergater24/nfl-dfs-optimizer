import numpy as np
import pandas as pd

from nbadfs import lineups as L
from nbadfs.config import NBA_CONTEST_TYPES
from nbadfs.ownership import sample_field
from nbadfs.results import build_entry_rows, match_lineup_ids, parse_lineup
from nbadfs.rules import ROSTER_SLOTS
from nfldfs import entries as ent

from .slate_fixture import ready_pool, slate_pool

TEXT = ("C Nikola Jokic F Jayson Tatum G Jaren Jackson Jr. PF Kevin Durant PG Luka Doncic "
        "SF Michael Porter Jr. SG Anthony Edwards UTIL Karl-Anthony Towns")


def _lineup_text(pool, ids):
    by = pool.set_index("dk_id")["name"]
    return " ".join(f"{s} {by[i]}" for s, i in zip(ROSTER_SLOTS, ids))


def _setup():
    pool, sims = ready_pool(slate_pool())
    field = sample_field(pool, 300, np.random.default_rng(5))
    lineups, _ = L.build_all(pool, sims, field, n_candidates=4)
    return pool, lineups


def _mine(text, entry_id="1"):
    return pd.DataFrame({"entry_id": [entry_id], "place": [3.0], "points": [250.5], "lineup": [text],
                         "field_size": [100.0]})


def _rank0(lineups, key="single_entry"):
    g = lineups[(lineups.contest_key == key) & (lineups["rank"] == 0)]
    return [int(x) for x in g["dk_id"]]


def test_parse_nba_lineup():
    pairs = parse_lineup(TEXT)
    assert [s for s, _ in pairs] == ["C", "F", "G", "PF", "PG", "SF", "SG", "UTIL"]
    assert pairs[2][1] == "Jaren Jackson Jr." and pairs[5][1] == "Michael Porter Jr."
    assert pairs[7][1] == "Karl-Anthony Towns"
    assert parse_lineup("") == []


def test_match_lineup_ids_uses_slot_eligibility():
    pool = pd.DataFrame([
        {"dk_id": 1, "name": "Jalen Williams", "positions": "PG/SG", "median": 30.0},
        {"dk_id": 2, "name": "Jalen Williams", "positions": "C", "median": 20.0}])
    assert match_lineup_ids([("C", "Jalen Williams"), ("PG", "Jalen Williams"), ("SF", "Jalen Williams")],
                            pool) == [2, 1, None]


def test_nba_build_entry_rows_projected_and_source():
    pool, lineups = _setup()
    ids = _rank0(lineups)
    out = build_entry_rows(_mine(_lineup_text(pool, ids)), pool, lineups, None, "2026-10-24", "99",
                           {"contest_name": "NBA $5 Splash [Single Entry]", "entry_fee": 5})
    assert list(out.columns) == ent.ENTRY_COLUMNS and len(out) == 1
    r = out.iloc[0]
    assert r.lineup_source == "Recommended Single Entry / 3-Max Tournament (e.g. Splash)"
    assert r.projected == pool.set_index("dk_id").loc[ids, "median"].sum()
    assert r.contest_type == "single_entry" and r.players == ",".join(str(i) for i in ids)


def test_nba_entry_with_unknown_player_kept():
    pool, lineups = _setup()
    ids = _rank0(lineups)
    text = _lineup_text(pool, ids).replace(pool.set_index("dk_id").loc[ids[0], "name"], "Nobody Real")
    out = build_entry_rows(_mine(text), pool, lineups, None, "2026-10-24", "99")
    r = out.iloc[0]
    assert len(out) == 1 and np.isnan(r.projected) and r.lineup_source == "Not from the app"


def test_repick_build_labeled():
    pool, lineups = _setup()
    ids = _rank0(lineups, "tournament")
    text = _lineup_text(pool, ids)
    players = ",".join(str(i) for i in ids)
    for kind, label in (("repick", "Late-swap re-pick"), ("my_lineup", "My Lineup build")):
        mb = pd.DataFrame({"players": [players], "kind": [kind]})
        out = build_entry_rows(_mine(text), pool, pd.DataFrame(columns=lineups.columns), mb, "2026-10-24", "99")
        assert out.iloc[0].lineup_source == label
    mb = pd.DataFrame({"players": [players]})                  # NFL-style file without `kind`
    out = build_entry_rows(_mine(text), pool, None, mb, "2026-10-24", "99")
    assert out.iloc[0].lineup_source == "My Lineup build"


# ── slate matching for standings imports ────────────────────────────────────────────────────────────────────
def _standings(names):
    return pd.DataFrame({"name": list(names), "roster_position": "", "actual_own": 1.0, "actual_pts": 10.0})


def _archive(tmp_path, day, dg, pool):
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = tmp_path / f"{day}_{dg}_pool.parquet"
    pool.to_parquet(p, index=False)
    return p


def test_archived_candidates_window(tmp_path):
    import datetime as dt
    from nbadfs.results import archived_candidates
    pool = slate_pool(n_games=2)
    for day in ("2026-11-30", "2026-12-02", "2026-12-08", "2026-12-10"):
        _archive(tmp_path, day, 7, pool)
    (tmp_path / "2026-12-08_7_lineups.parquet").write_bytes(b"x")
    got = archived_candidates(tmp_path, dt.date(2026, 12, 9))
    assert [(d, g) for d, g, _ in got] == [("2026-12-02", 7), ("2026-12-08", 7)]
    assert archived_candidates(tmp_path / "missing", dt.date(2026, 12, 9)) == []


def test_pick_slate_prefers_smallest_full_match(tmp_path):
    from nbadfs.results import pick_slate
    all_day = slate_pool(n_games=4)
    main = all_day[all_day["game"].isin(["A1@H1", "A2@H2"])]
    names = main["name"].tolist()
    cands = [("2026-12-08", 1, _archive(tmp_path, "2026-12-08", 1, all_day)),
             ("2026-12-08", 2, _archive(tmp_path, "2026-12-08", 2, main)),
             ("2026-12-07", 3, _archive(tmp_path, "2026-12-07", 3, main))]
    assert pick_slate(_standings(names), cands) == ("2026-12-08", 2, 1.0)
    half = names[:10] + [f"Nobody {i}" for i in range(10)]
    assert pick_slate(_standings(half), cands[:1]) == ("2026-12-08", 1, 0.5)


def test_pick_slate_none_without_candidates():
    from nbadfs.results import pick_slate
    assert pick_slate(_standings(["P1000"]), []) is None


def test_player_day_rows_schema():
    from nbadfs.results import player_day_rows
    from nfldfs.player_history import PW_COLUMNS
    pool = slate_pool(n_games=1)
    pool.loc[0, "playable"] = False
    pool["own_pct"] = 5.0
    out = player_day_rows(pool, "2026-12-08")
    assert list(out.columns) == PW_COLUMNS and len(out) == len(pool) - 1
    assert (out["position"] == pool["positions"].iloc[1:].to_numpy()).all()
    assert (out["mu_label"] == "").all() and (out["slate_date"] == "2026-12-08").all()
    assert out["actual_pts"].isna().all()


def test_player_day_rows_copy_matchup():
    from nbadfs.results import player_day_rows
    pool = slate_pool(n_games=1)
    pool["own_pct"] = 5.0
    pool["mu_label"] = ["Good"] + [""] * (len(pool) - 1)
    pool["mu_color"] = ["#123456"] + [""] * (len(pool) - 1)
    out = player_day_rows(pool, "2026-12-08")
    assert out.loc[0, "mu_label"] == "Good" and out.loc[0, "mu_color"] == "#123456"
    assert (out["mu_label"].iloc[1:] == "").all()
