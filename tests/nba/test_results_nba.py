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
