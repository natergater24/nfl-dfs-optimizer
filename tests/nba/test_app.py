"""🏀 NBA page: slate picker, published-data loading, regenerated sims, page rendering, Tweak & Rebuild."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from nbadfs import build as B
from nbadfs import vegas
from nbadfs.stats import player_rates
from nfldfs_app.ui import EASTERN

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
PAGE = str(ROOT / "nba_page.py")
SLATES = [{"draft_group_id": 901, "name": "Main", "start": "2026-10-23T19:00:00", "games": 4, "published": True},
          {"draft_group_id": 902, "name": "Night", "start": "2026-10-23T21:30:00", "games": 3, "published": True},
          {"draft_group_id": 903, "name": "Late Night", "start": "2026-10-23T22:00:00", "games": 2,
           "published": False}]


def _inputs():
    text = (FIX / "nba_salaries_sample.csv").read_text()
    lines = vegas.team_lines(json.loads((FIX / "nba_odds_sample.json").read_text()), dt.date(2026, 10, 23))
    s = pd.read_parquet(FIX / "nba_espn_season_sample.parquet")
    return text, lines, player_rates(s[s.season == 2026]), player_rates(s[s.season == 2027])


@pytest.fixture(scope="module")
def nba_pub(tmp_path_factory):
    """A published/ folder whose nba/ subfolder holds two built slates (same build, different metadata)."""
    res = B.build_slate(*_inputs(), n_sims=300, seed=11, field_size=100, n_candidates=3)
    pub = tmp_path_factory.mktemp("published")
    for s in SLATES[:2]:
        r = {**res, "meta": {**res["meta"], "draft_group_id": s["draft_group_id"], "name": s["name"],
                             "start": s["start"], "n_games": s["games"], "odds_remaining": "463"}}
        B.write_published(r, pub / "nba" / str(s["draft_group_id"]))
    (pub / "nba" / "slates.json").write_text(json.dumps(SLATES))
    (pub / "nba" / "run_status.json").write_text(json.dumps({"stage": "nba", "ok": True, "steps": []}))
    return pub, res


def _app(monkeypatch, pub, hosted):
    monkeypatch.setenv("NFLDFS_PUBLISHED", str(pub))
    monkeypatch.setenv("NFLDFS_FORCE_HOSTED", hosted)
    monkeypatch.setenv("NFLDFS_NO_COMPONENT", "1")
    monkeypatch.setenv("NBA_NOW_ET", "2026-10-23T12:00:00")          # before the fixture's first tip (7:00 PM)
    at = AppTest.from_file(PAGE, default_timeout=60)
    at.run()
    return at


def _et(h, m):
    return dt.datetime(2026, 10, 23, h, m, tzinfo=EASTERN)


def test_published_dir_follows_env(monkeypatch, tmp_path):
    from nbadfs_app import data
    monkeypatch.setenv("NFLDFS_PUBLISHED", str(tmp_path))
    assert data.published_dir() == tmp_path / "nba"
    monkeypatch.delenv("NFLDFS_PUBLISHED")
    from nfldfs import config
    assert data.published_dir() == config.PUBLISHED / "nba"


def test_default_slate():
    from nbadfs_app.data import default_slate
    assert default_slate(SLATES, _et(12, 0)) == 0           # Main still to come
    assert default_slate(SLATES, _et(19, 5)) == 1           # Main has started -> Night
    assert default_slate(SLATES, _et(21, 45)) == 1          # Late Night isn't published -> last published
    assert default_slate(SLATES, _et(22, 30)) == 1          # everything started -> last published


def test_slate_label():
    from nbadfs_app.data import slate_label
    assert slate_label(SLATES[1]) == "Night · 9:30 PM ET · 3 games"


def test_load_slates_and_slate(nba_pub):
    from nbadfs_app import data
    pub, res = nba_pub
    slates = data.load_slates(pub / "nba")
    assert [s["draft_group_id"] for s in slates] == [901, 902, 903]
    sd = data.load_slate(pub / "nba", 902)
    assert sd.meta["name"] == "Night" and len(sd.pool) == len(res["pool"])
    assert {"name", "salary", "median", "own_pct", "tier"} <= set(sd.lineups.columns)
    assert data.load_slates(pub / "missing") is None


def test_sims_regenerated_match_build(nba_pub):
    from nbadfs_app import data
    pub, res = nba_pub
    sd = data.load_slate(pub / "nba", 901)
    sims = data.sims_for(sd)
    assert sims.shape == res["sims"].shape
    assert float(np.abs(sims - res["sims"]).max()) < 1e-5


def test_page_renders_hosted_and_local(monkeypatch, nba_pub):
    pub, _ = nba_pub
    hosted = _app(monkeypatch, pub, "1")
    assert not hosted.exception
    assert "NBA DFS Lineups" in hosted.main.markdown[0].value
    assert len(hosted.dataframe) >= 1
    labels = [b.label for b in hosted.main.button]
    assert any("Get latest" in b for b in labels) and not any("Refresh NBA now" in b for b in labels)
    assert any(RESULTS_EMPTY in i.value for i in hosted.info)
    local = _app(monkeypatch, pub, "0")
    assert not local.exception
    labels = [b.label for b in local.main.button]
    assert any("Refresh NBA now" in b for b in labels) and not any("Get latest" in b for b in labels)
    radio = local.selectbox(key="nba_slate")
    assert list(radio.options) == ["Main · 7:00 PM ET · 4 games", "Night · 9:30 PM ET · 3 games"]


def test_page_switches_slate_and_contest(monkeypatch, nba_pub):
    pub, _ = nba_pub
    at = _app(monkeypatch, pub, "1")
    at.selectbox(key="nba_slate").set_value("Night · 9:30 PM ET · 3 games").run()
    from nbadfs.config import NBA_CONTEST_TYPES
    at.selectbox(key="nba_contest_label").set_value(NBA_CONTEST_TYPES["large_tournament"]["label"]).run()
    assert not at.exception and len(at.dataframe) >= 1


def test_page_no_slate_message(monkeypatch, tmp_path):
    (tmp_path / "nba").mkdir()
    (tmp_path / "nba" / "slates.json").write_text("[]")
    at = _app(monkeypatch, tmp_path, "1")
    assert not at.exception
    assert any("No NBA slate today" in i.value for i in at.info)


def test_page_not_built_message(monkeypatch, tmp_path):
    at = _app(monkeypatch, tmp_path, "1")              # no nba/ folder at all
    assert not at.exception
    msgs = [w.value for w in at.warning]
    assert any("No NBA lineups built yet" in m and "2:00 PM and 6:30 PM ET" in m for m in msgs)
    local = _app(monkeypatch, tmp_path, "0")
    assert any("No NBA lineups built yet" in w.value for w in local.warning)
    assert any("Refresh NBA now" in b.label for b in local.main.button)


def test_tweak_rebuild_excludes_player(monkeypatch, nba_pub):
    from nbadfs_app import data, views
    monkeypatch.setattr(views, "REBUILD_CANDIDATES", 3)
    pub, _ = nba_pub
    at = _app(monkeypatch, pub, "1")
    key = at.session_state["nba_contest_key"]
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(pub / "nba", dg)
    rec = sd.lineups[(sd.lineups.contest_key == key) & (sd.lineups["rank"] == 0)]
    gone = int(rec.dk_id.iloc[0])
    label = views.player_label(sd.pool.set_index("dk_id").loc[gone], gone)
    assert label in at.multiselect(key="nba_excludes").options              # shown by label, selected by dk_id
    at.multiselect(key="nba_excludes").set_value([gone]).run()
    at.button(key="nba_rebuild").click().run()
    assert not at.exception
    rb = at.session_state["nba_rebuilt"]
    assert len(rb["ids"]) == 8 and gone not in rb["ids"] and rb["dg"] == dg
    at.button(key="nba_send").click().run()
    assert at.session_state["nba_my_ids"] == rb["ids"]


def test_rebuild_lock_on_out_player_warns(nba_pub):
    from nbadfs_app import data, views
    pub, _ = nba_pub
    sd = data.load_slate(pub / "nba", 901)
    out = sd.pool[~sd.pool.playable.astype(bool)]
    assert len(out)
    ids, metric, warnings = views.rebuild(sd, "single_entry", [int(out.dk_id.iloc[0])], [], n_candidates=2)
    assert int(out.dk_id.iloc[0]) in ids and len(ids) == 8
    assert warnings == [f"⚠ {out.name.iloc[0]} is listed Out"]


def test_my_lineup_status(nba_pub):
    from nbadfs_app import data, views
    pub, _ = nba_pub
    sd = data.load_slate(pub / "nba", 901)
    rec = sd.lineups[(sd.lineups.contest_key == "single_entry") & (sd.lineups["rank"] == 0)]
    ids = rec.dk_id.astype(int).tolist()
    ok = views.lineup_status(ids, sd.pool)
    assert ok["valid"] and ok["messages"] == []
    empty = views.lineup_status([None] * 8, sd.pool)
    assert not empty["valid"] and "8 slot(s) still empty." in empty["messages"]
    swapped = views.lineup_status([ids[1], ids[0]] + ids[2:], sd.pool)      # PG and SG swapped
    pos = sd.pool.set_index("dk_id")["slots"]
    if "PG" not in list(pos[ids[1]]) or "SG" not in list(pos[ids[0]]):
        assert not swapped["valid"] and any("cannot play" in m for m in swapped["messages"])


def test_swap_text_keeps_sign():
    from nbadfs_app import views
    assert views.delta_text(0.031) == "+3.1 pts"
    assert views.delta_text(-0.0058) == "−0.6 pts"


def test_swap_text_tiny_negative_is_not_signed_zero():
    from nbadfs_app import views
    assert views.delta_text(-0.0004) == "0.0 pts" and views.delta_text(0.0004) == "0.0 pts"
    assert views.delta_text(0) == "0.0 pts"


def test_sims_fingerprint_written_and_matches(nba_pub):
    from nbadfs_app import data
    pub, res = nba_pub
    assert len(res["meta"]["sims_fingerprint"]) == 64
    sd = data.load_slate(pub / "nba", 901)
    assert sd.meta["sims_fingerprint"] == res["meta"]["sims_fingerprint"]
    assert data.sims_mismatch(sd) is False


def test_tampered_fingerprint_flags_mismatch(nba_pub):
    from nbadfs_app import data
    pub, _ = nba_pub
    sd = data.load_slate(pub / "nba", 902)
    sd.meta = {**sd.meta, "sims_fingerprint": "0" * 64}
    assert data.sims_mismatch(sd) is True


def test_mismatch_shows_caption(nba_pub, monkeypatch):
    from nbadfs_app import data, views
    pub, _ = nba_pub
    monkeypatch.setattr(data, "sims_mismatch", lambda sd: True)
    at = _app(monkeypatch, pub, "1")
    assert any(views.SIMS_DIFFER in c.value for c in at.caption)
    monkeypatch.setattr(data, "sims_mismatch", lambda sd: False)
    at = _app(monkeypatch, pub, "1")
    assert not any(views.SIMS_DIFFER in c.value for c in at.caption)


def test_builder_records_nba_slots(nba_pub):
    from nbadfs_app import data, views
    pub, _ = nba_pub
    sd = data.load_slate(pub / "nba", 901)
    recs = views.builder_records(sd.pool, {"median": 1.0})
    r = next(x for x in recs if "/" in x["position"]) if any("/" in x for x in sd.pool.positions) else recs[0]
    row = sd.pool.set_index("dk_id").loc[r["dk_id"]]
    assert r["slots"] == list(row["slots"]) and isinstance(r["slots"], list)
    assert len(recs) == int(sd.pool.playable.sum())


# ── injury tags on the 🏀 page ──────────────────────────────────────────────────────────────────────────

NBA_HEADLINE = "Listed questionable with knee soreness"


@pytest.fixture(scope="module")
def nba_injured(nba_pub, tmp_path_factory):
    """nba_pub with a Q player (news) in each slate's single-entry rank-0 lineup and a Doubtful player outside it;
    pool, backups and meta rewritten so the app regenerates matching sims."""
    import shutil

    from nbadfs import lineups as L
    from nbadfs.simulate import simulate
    from nfldfs.injuries import classify
    src, _ = nba_pub
    pub = tmp_path_factory.mktemp("nba_inj")
    shutil.copytree(src, pub, dirs_exist_ok=True)
    ids = {}
    for s in SLATES[:2]:
        folder = pub / "nba" / str(s["draft_group_id"])
        pool = pd.read_parquet(folder / "pool.parquet")
        lus = pd.read_parquet(folder / "lineups.parquet")
        rec = lus[(lus.contest_key == "single_entry") & (lus["rank"] == 0)]
        q = int(rec.dk_id.iloc[2])
        used = set(lus.dk_id.astype(int))
        d = int(pool[pool.playable & ~pool.dk_id.isin(used)].sort_values("salary").dk_id.iloc[-1])
        published = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5, minutes=20)).isoformat()
        by = pool.dk_id.astype(int)
        pool.loc[by == q, ["status", "body_part", "news_headline", "news_story", "news_published"]] = [
            "Q", "Knee", NBA_HEADLINE, "Coach said he will test it in warmups.", published]
        pool.loc[by == d, ["status", "playable"]] = ["D", False]
        pool = classify(pool)
        pool.to_parquet(folder / "pool.parquet")
        meta = json.loads((folder / "build_meta.json").read_text())
        meta["built_at_utc"] = "2026-10-23T17:00:00+00:00"            # a fresh cache key for the regenerated sims
        meta.pop("sims_fingerprint", None)
        (folder / "build_meta.json").write_text(json.dumps(meta))
        sims = simulate(pool, int(meta["n_sims"]), int(meta["seed"]))
        field = np.load(folder / "field.npy").astype(np.int64)
        L.rank0_backups(pool, sims, field, lus).to_parquet(folder / "injury_backups.parquet")
        ids[s["draft_group_id"]] = {"q": q, "d": d}
    return pub, ids


def test_nba_recommended_shows_injury_watch_and_apply(monkeypatch, nba_injured):
    from nbadfs_app import data
    pub, ids = nba_injured
    at = _app(monkeypatch, pub, "1")
    assert not at.exception
    dg = at.session_state["nba_dg"]
    q = ids[dg]["q"]
    sd = data.load_slate(pub / "nba", dg)
    q_name = sd.pool.set_index("dk_id").at[q, "name"]
    watch = [e for e in at.expander if e.label == "🩹 Injury watch"]
    assert watch and watch[0].proto.expanded
    text = "\n".join(m.value for m in at.markdown)
    assert NBA_HEADLINE in text and "5 h ago" in text and "Knee" in text and "#f2c94c" in text
    assert f"If **{q_name}** sits:" in text and "→" in text
    assert f'title="🟡 Q · Knee&#10;{NBA_HEADLINE}' in text                  # hover tooltip on the lineup names
    bk = sd.backups[(sd.backups.contest_key == "single_entry") & (sd.backups.tagged_dk_id == q)].iloc[0]
    assert bk["kind"] != "none"
    at.button(key=f"nba_rec_single_entry_backup_{q}").click().run()
    assert not at.exception
    mine = at.session_state["nba_my_ids"]
    assert q not in mine and all(int(i) in mine for i in bk["in_dk_ids"]) and len(mine) == 8


def test_nba_alternate_shows_injury_watch_and_apply(monkeypatch, nba_pub, tmp_path):
    import shutil

    from nfldfs.injuries import classify
    pub = tmp_path / "pub"
    shutil.copytree(nba_pub[0], pub)
    for s in SLATES[:2]:
        folder = pub / "nba" / str(s["draft_group_id"])
        pool, lus = pd.read_parquet(folder / "pool.parquet"), pd.read_parquet(folder / "lineups.parquet")
        se = lus[lus.contest_key == "single_entry"]
        alt = se[se["rank"] == 1]
        aq = int(alt[~alt.dk_id.isin(se[se["rank"] == 0].dk_id)].dk_id.iloc[0])
        pool.loc[pool.dk_id.astype(int) == aq, ["status", "body_part"]] = ["GTD", "Ankle"]
        classify(pool).to_parquet(folder / "pool.parquet")
        meta = json.loads((folder / "build_meta.json").read_text())
        meta["built_at_utc"] = "2026-10-23T18:00:00+00:00"            # a fresh cache key for the regenerated sims
        meta.pop("sims_fingerprint", None)
        (folder / "build_meta.json").write_text(json.dumps(meta))
    at = _app(monkeypatch, pub, "1")
    assert not at.exception
    dg = at.session_state["nba_dg"]
    folder = pub / "nba" / str(dg)
    pool, lus = pd.read_parquet(folder / "pool.parquet"), pd.read_parquet(folder / "lineups.parquet")
    aq = int(pool[pool.inj_tag == "GTD"].dk_id.iloc[0])
    name = pool.set_index("dk_id").at[aq, "name"]
    assert f"If **{name}** sits:" in "\n".join(m.value for m in at.markdown)   # backup computed on the device
    btn = f"nba_alt_single_entry_1_backup_{aq}"
    assert any(b.key == btn for b in at.button)
    at.button(key=btn).click().run()
    assert not at.exception
    mine = at.session_state["nba_my_ids"]
    alt = lus[(lus.contest_key == "single_entry") & (lus["rank"] == 1)]
    assert aq not in mine and len(mine) == 8 and len(set(mine) & set(alt.dk_id.astype(int))) >= 6


def test_nba_my_lineup_backup_for_user_pick(monkeypatch, nba_injured):
    from nbadfs_app import data, views
    pub, ids = nba_injured
    at = _app(monkeypatch, pub, "1")
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(pub / "nba", dg)
    d = ids[dg]["d"]
    rec = sd.lineups[(sd.lineups.contest_key == "single_entry") & (sd.lineups["rank"] == 0)]
    mine = rec.dk_id.astype(int).tolist()
    d_slots = list(sd.pool.set_index("dk_id").at[d, "slots"])
    slot = next(k for k, s in enumerate(views.ROSTER_SLOTS) if s in d_slots and mine[k] != ids[dg]["q"])
    mine[slot] = d                                                            # Nathan adds a Doubtful player
    d_name = sd.pool.set_index("dk_id").at[d, "name"]
    status = views.lineup_status(mine, sd.pool)
    assert status["valid"]                                                    # his pick wins…
    assert any(m.startswith(f"⚠ {d_name} is listed Doubtful") for m in status["messages"])   # …with a ⚠
    at.session_state["nba_my_ids"] = mine
    at.run()
    assert not at.exception
    assert any(f"{d_name} is listed Doubtful" in e.value for e in at.error)
    assert f"If **{d_name}** sits:" in "\n".join(m.value for m in at.markdown)
    at.button(key=f"nba_mine_backup_{d}").click().run()
    assert not at.exception and d not in at.session_state["nba_my_ids"]
    labels = at.multiselect(key="nba_locks").options
    assert any(o.startswith(f"{d_name} ·") and o.endswith("🟠 D") for o in labels)
    assert not any(o.startswith(f"{d_name} ·") for o in at.multiselect(key="nba_excludes").options)


def test_nba_pool_filter_injured_only(monkeypatch, nba_injured):
    from nbadfs_app import data, views
    pub, ids = nba_injured
    sd = data.load_slate(pub / "nba", 901)
    hurt = views.pool_view(sd.pool, views.POSITIONS, list(ui_tiers()), "Median", injured_only=True)
    assert len(hurt) and (hurt.inj_tag != "").all() and {ids[901]["q"], ids[901]["d"]} <= set(hurt.dk_id)
    shown = views.pool_table(hurt).data
    assert "News" in shown.columns and any(NBA_HEADLINE in n for n in shown["News"])
    assert any("🔴 OUT" in n for n in shown["Player"])                       # the sample's Out players, chipped
    at = _app(monkeypatch, pub, "1")
    at.checkbox(key="nba_pool_injured").check().run()
    assert not at.exception
    assert len(at.dataframe[-1].value) == len(views.pool_view(
        data.load_slate(pub / "nba", at.session_state["nba_dg"]).pool, views.POSITIONS, list(ui_tiers()), "Median",
        injured_only=True))


def ui_tiers():
    from nfldfs_app import ui
    return ui.TIER_ICON


def test_nba_page_loads_without_injury_data(monkeypatch, nba_pub, tmp_path):
    import shutil

    from nbadfs_app import data, views
    from nfldfs_app import ui
    src, _ = nba_pub
    pub = tmp_path / "old"
    shutil.copytree(src, pub)
    for s in SLATES[:2]:
        folder = pub / "nba" / str(s["draft_group_id"])
        (folder / "injury_backups.parquet").unlink(missing_ok=True)
        pool = pd.read_parquet(folder / "pool.parquet")
        pool.drop(columns=[c for c in (*ui.INJURY_COLUMNS, "injury_updated", "espn_id") if c in pool.columns]) \
            .to_parquet(folder / "pool.parquet")
        meta = json.loads((folder / "build_meta.json").read_text())
        meta["built_at_utc"] = "2026-10-23T16:00:00+00:00"
        (folder / "build_meta.json").write_text(json.dumps(meta))
    sd = data.load_slate(pub / "nba", 901)
    assert sd.backups.empty and not ui.has_injury_data(sd.pool)
    at = _app(monkeypatch, pub, "1")
    assert not at.exception
    assert not any(e.label == "🩹 Injury watch" for e in at.expander)
    assert not any(c.key == "nba_pool_injured" for c in at.checkbox)
    out = sd.pool[~sd.pool.playable.astype(bool)].iloc[0]
    assert views.player_label(out).endswith(" · OUT")                       # old builds keep the old label
    assert all(r["inj"] == "" for r in views.builder_records(sd.pool, {"median": 1.0}))


# ── slate choice after tip-off, games list, refresh warning ────────────────────────────────────────────

def _games(*rows):
    """meta "games" entries from (away, home, "HH:MM", total, home_spread) on 2026-10-25."""
    return [{"game": f"{a}@{h}", "away": a, "home": h, "tip": f"2026-10-25T{t}:00", "total": tot,
             "home_spread": sp} for a, h, t, tot, sp in rows]


TIP_SLATES = [{"draft_group_id": 1, "name": "Early", "start": "2026-10-25T17:00:00", "games": 2, "published": True},
              {"draft_group_id": 2, "name": "Main", "start": "2026-10-25T19:00:00", "games": 2, "published": True},
              {"draft_group_id": 3, "name": "Late", "start": "2026-10-25T21:00:00", "games": 2, "published": True}]
TIPS = {1: _games(("ORL", "MIA", "17:00", 224.5, -1.5), ("BOS", "NYK", "19:30", 219.0, 3.0)),
        2: _games(("ORL", "MIA", "19:00", 224.5, -1.5), ("DEN", "LAL", "22:00", None, None)),
        3: _games(("PHX", "SAC", "21:00", 230.0, 0.0), ("DEN", "LAL", "22:30", 228.5, 2.5))}


def _n(h, m=0):
    return dt.datetime(2026, 10, 25, h, m)


def test_default_slate_rules():
    from nbadfs_app.data import default_slate
    tips = {dg: [g["tip"] for g in gs] for dg, gs in TIPS.items()}
    assert default_slate(TIP_SLATES, _n(16), tips) == 0           # Early still to come
    assert default_slate(TIP_SLATES, _n(17, 30), tips) == 1       # Early tipped -> earliest untipped: Main
    assert default_slate(TIP_SLATES, _n(20), tips) == 2           # Late hasn't tipped
    assert default_slate(TIP_SLATES, _n(21, 30), tips) == 2       # all started; Late latest with an untipped game
    assert default_slate(TIP_SLATES, _n(22, 10), tips) == 2       # Main and Late still have games to play -> Late
    assert default_slate(TIP_SLATES, _n(23), tips) == 2           # every game started -> latest-starting


def test_default_slate_prefers_slate_with_games_left():
    from nbadfs_app.data import default_slate
    tips = {1: ["2026-10-25T17:00:00", "2026-10-25T23:00:00"], 2: ["2026-10-25T19:00:00"],
            3: ["2026-10-25T21:00:00"]}
    assert default_slate(TIP_SLATES, _n(22), tips) == 0           # only Early still has a game to play


def test_slate_tips_reads_build_meta(tmp_path):
    from nbadfs_app.data import slate_tips
    for dg, games in TIPS.items():
        (tmp_path / str(dg)).mkdir()
        (tmp_path / str(dg) / "build_meta.json").write_text(json.dumps({"games": games, "n_games": 2}))
    (tmp_path / "4").mkdir()
    (tmp_path / "4" / "build_meta.json").write_text(json.dumps({"games": 3}))      # an old build: int games
    tips = slate_tips(tmp_path, [*TIP_SLATES, {"draft_group_id": 4}, {"draft_group_id": 5}])
    assert tips[2] == ["2026-10-25T19:00:00", "2026-10-25T22:00:00"]
    assert 4 not in tips and 5 not in tips


def test_started_uses_eastern_time_not_utc():
    from nbadfs_app import data
    now_utc = dt.datetime(2026, 10, 25, 19, 0, tzinfo=dt.timezone.utc)     # 3:00 PM ET
    meta = {"games": TIPS[2]}
    assert not data.games_table(meta, now_utc)["started"].any()
    tips = {dg: [g["tip"] for g in gs] for dg, gs in TIPS.items()}
    assert data.default_slate(TIP_SLATES, now_utc, tips) == 0


def test_now_et_env_override_and_naive(monkeypatch):
    from nbadfs_app import data
    monkeypatch.setenv("NBA_NOW_ET", "2026-10-25T20:15:00")
    assert data.now_et() == _n(20, 15)
    monkeypatch.delenv("NBA_NOW_ET")
    now = data.now_et()
    assert now.tzinfo is None
    real = dt.datetime.now(EASTERN).replace(tzinfo=None)
    assert abs((real - now).total_seconds()) < 60


def test_games_table_grays_started():
    from nbadfs_app import data
    t = data.games_table({"games": TIPS[1] + TIPS[3][:1]}, _n(18))
    assert list(t.columns) == ["Tip", "Game", "Total", "Spread", "started"]
    assert list(t["Tip"]) == ["5:00 PM", "7:30 PM", "9:00 PM"]
    assert list(t["Game"]) == ["ORL @ MIA", "BOS @ NYK", "PHX @ SAC"]
    assert list(t["Total"]) == ["224.5", "219", "230"]
    assert list(t["Spread"]) == ["MIA −1.5", "BOS −3", "PK"]
    assert list(t["started"]) == [True, False, False]
    t2 = data.games_table({"games": TIPS[2]}, _n(18))
    assert list(t2["Total"]) == ["224.5", "—"] and list(t2["Spread"]) == ["MIA −1.5", "—"]
    assert data.games_table({"games": 3}, _n(18)).empty                    # an old build
    assert data.games_table({}, _n(18)).empty


def test_stale_warning_copy_and_none():
    from nbadfs_app import data
    meta = {"built_at_utc": "2026-10-25T22:30:00+00:00",                    # 6:30 PM ET
            "games": _games(("ORL", "MIA", "19:00", 224.5, -1.5), ("DEN", "LAL", "21:30", None, None))}
    assert data.stale_warning(meta, _n(20)) == ("⚠ Built before ORL @ MIA tipped off (7:00 PM ET) — "
                                                "refresh for the latest news.")
    assert data.stale_warning(meta, _n(22)).startswith("⚠ Built before DEN @ LAL tipped off (9:30 PM ET)")
    assert data.stale_warning(meta, _n(18, 45)) is None
    assert data.stale_warning({**meta, "built_at_utc": "2026-10-26T02:00:00+00:00"}, _n(22)) is None
    assert data.stale_warning({"games": meta["games"]}, _n(22)) is None


def _stale_pub(src, tmp_path, built_utc):
    import shutil
    pub = tmp_path / "stale"
    shutil.copytree(src, pub)
    for s in SLATES[:2]:
        p = pub / "nba" / str(s["draft_group_id"]) / "build_meta.json"
        meta = json.loads(p.read_text())
        meta["built_at_utc"] = built_utc
        p.write_text(json.dumps(meta))
    return pub


def test_page_shows_games_and_warning(monkeypatch, nba_pub, tmp_path):
    from nbadfs_app import data
    src, res = nba_pub
    pub = _stale_pub(src, tmp_path, "2026-10-23T22:30:00+00:00")          # built 6:30 PM ET
    monkeypatch.setattr(data, "now_et", lambda: dt.datetime(2026, 10, 23, 19, 30))
    at = _app(monkeypatch, pub, "1")
    assert not at.exception
    assert at.selectbox(key="nba_slate").value == "Night · 9:30 PM ET · 3 games"    # Main tipped at 7:00
    md = " ".join(m.value for m in at.markdown)
    assert "Games" in md and "7:00 PM · ATL @ CHA" in md and "8:00 PM · DET @ MIA" in md
    assert "opacity:0.4" in md and "started" in md
    stale = [w.value for w in at.warning if "Built before" in w.value]   # Streamlit shows the leading ⚠ as the icon
    assert len(stale) == 1 and "(7:00 PM ET)" in stale[0] and "Get latest" in stale[0]
    local = _app(monkeypatch, pub, "0")
    assert any("Refresh NBA now" in w.value for w in local.warning if "Built before" in w.value)
    monkeypatch.setattr(data, "now_et", lambda: dt.datetime(2026, 10, 23, 18, 45))
    early = _app(monkeypatch, pub, "1")
    assert early.selectbox(key="nba_slate").value == "Main · 7:00 PM ET · 4 games"
    assert not any("Built before" in w.value for w in early.warning)
    assert "opacity:0.4" not in " ".join(m.value for m in early.markdown)


# ── late swap on the page ───────────────────────────────────────────────────────────────────────────────
# The fixture's games tip at 7:00 PM ET (five games) and 8:00 PM ET (DET@MIA) on 2026-10-23.

REPICK = "🔄 Re-pick open games"


LATE = {"ATL@CHA": "19:00", "DAL@IND": "19:00"}                     # the other games move to 9:00 PM


@pytest.fixture(scope="module")
def nba_late(nba_pub, tmp_path_factory):
    """nba_pub with only ATL@CHA and DAL@IND tipping at 7:00 PM and the other four games at 9:00 PM, so a
    7:30 PM re-pick has open spots to change; one open player of the single-entry #1 and #2 lineups is ruled
    Out after the build, so a re-pick must change him."""
    import shutil

    from nfldfs.injuries import classify
    src, _ = nba_pub
    pub = tmp_path_factory.mktemp("nba_late")
    shutil.copytree(src, pub, dirs_exist_ok=True)
    for s in SLATES[:2]:
        folder = pub / "nba" / str(s["draft_group_id"])
        pool = pd.read_parquet(folder / "pool.parquet")
        pool["tip"] = [f"2026-10-23T{LATE.get(g, '21:00')}:00" for g in pool["game"]]
        lus = pd.read_parquet(folder / "lineups.parquet")
        game = pool.set_index("dk_id")["game"]
        for rank in (0, 1):
            lu = lus[(lus.contest_key == "single_entry") & (lus["rank"] == rank)].dk_id.astype(int)
            gone = next(d for d in lu if game[d] not in LATE)
            pool.loc[pool.dk_id.astype(int) == gone, ["status", "playable"]] = ["O", False]
        classify(pool).to_parquet(folder / "pool.parquet")
        meta = json.loads((folder / "build_meta.json").read_text())
        meta["built_at_utc"] = "2026-10-23T19:00:00+00:00"            # a fresh cache key for the regenerated sims
        meta.pop("sims_fingerprint", None)
        for g in meta["games"]:
            g["tip"] = f"2026-10-23T{LATE.get(g['game'], '21:00')}:00"
        (folder / "build_meta.json").write_text(json.dumps(meta))
    return pub


def _at(monkeypatch, pub, now):
    from nbadfs_app import data
    monkeypatch.setattr(data, "now_et", lambda: now)
    return _app(monkeypatch, pub, "1")


def _started(pool, now):
    from nbadfs.late_swap import in_progress_ids
    return in_progress_ids(pool, now)


def test_repick_button_only_after_tip(monkeypatch, nba_pub):
    pub, _ = nba_pub
    before = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 18, 45))
    assert not before.exception
    assert not any(b.label == REPICK for b in before.button)
    assert not any("⏱" in str(o) for o in before.multiselect(key="nba_locks").options)
    after = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 19, 30))
    assert not after.exception
    btn = after.button(key="nba_repick_btn_single_entry")
    assert btn.label == REPICK and not btn.disabled


def test_repick_replaces_shown_lineup_and_download(monkeypatch, nba_late):
    from nbadfs_app import data, views
    pub = nba_late
    sent = []
    real = views.upload_csv_text
    monkeypatch.setattr(views, "upload_csv_text", lambda rows: sent.append([list(r) for r in rows]) or real(rows))
    now = dt.datetime(2026, 10, 23, 19, 30)
    at = _at(monkeypatch, pub, now)
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(pub / "nba", dg)
    rec = sd.lineups[(sd.lineups.contest_key == "single_entry") & (sd.lineups["rank"] == 0)].dk_id.astype(int).tolist()
    started = _started(sd.pool, now)
    assert sent[0] == [rec]                                       # ⭐ Recommended renders (and downloads) first
    sent.clear()
    at.button(key="nba_repick_btn_single_entry").click().run()
    assert not at.exception
    rp = at.session_state[f"nba_repick_{dg}_single_entry"]
    assert len(rp["ids"]) == 8 and rp["ids"] != rec
    for k, d in enumerate(rec):                                   # started players stay in their slots
        if d in started:
            assert rp["ids"][k] == d
    assert not (set(rp["ids"]) - set(rec)) & started             # nothing new from a started game
    assert sent[0] == [rp["ids"]]                                 # the download is the shown lineup
    shown = at.dataframe[0].value
    assert any(str(p).startswith("⏱ ") for p in shown["Player"])
    md = "\n".join(m.value for m in at.markdown)
    assert "In:" in md and "Out:" in md
    assert any("Kept" in x.value for x in [*at.info, *at.caption])          # the re-pick's message is shown
    sent.clear()
    at.button(key="nba_repick_back_single_entry").click().run()
    assert not at.exception and f"nba_repick_{dg}_single_entry" not in at.session_state
    assert sent[0] == [rec]


def test_repick_session_cleared_on_slate_change(monkeypatch, nba_late):
    pub = nba_late
    at = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 19, 30))
    dg = at.session_state["nba_dg"]
    at.button(key="nba_repick_btn_single_entry").click().run()
    assert f"nba_repick_{dg}_single_entry" in at.session_state
    at.selectbox(key="nba_slate").set_value("Main · 7:00 PM ET · 4 games").run()
    assert not at.exception and at.session_state["nba_dg"] != dg
    assert f"nba_repick_{dg}_single_entry" not in at.session_state


def test_repick_uses_my_lineup_when_sent(monkeypatch, nba_late):
    from nbadfs_app import data, views
    pub = nba_late
    now = dt.datetime(2026, 10, 23, 19, 30)
    at = _at(monkeypatch, pub, now)
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(pub / "nba", dg)
    rec = sd.lineups[(sd.lineups.contest_key == "single_entry") & (sd.lineups["rank"] == 1)].dk_id.astype(int).tolist()
    at.session_state["nba_my_ids"] = rec                         # Nathan sent the #2 lineup to My Lineup
    at.run()
    started = _started(sd.pool, now)
    at.button(key="nba_repick_btn_mine_single_entry").click().run()
    assert not at.exception
    mine = at.session_state["nba_my_ids"]
    assert len(mine) == 8 and mine != rec
    for k, d in enumerate(rec):
        if d in started:
            assert mine[k] == d
    assert not (set(mine) - set(rec)) & started
    assert at.session_state[f"nba_repick_{dg}_single_entry_mine"]["before"] == rec
    at.button(key="nba_repick_back_mine_single_entry").click().run()
    assert at.session_state["nba_my_ids"] == rec
    assert views.on_screen_lineup(sd, "single_entry", rec, sent=True) == rec


def test_repick_button_disabled_when_all_started(monkeypatch, nba_pub):
    from nbadfs.late_swap import ALL_STARTED
    pub, _ = nba_pub
    at = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 20, 30))
    assert not at.exception
    assert at.button(key="nba_repick_btn_single_entry").disabled
    assert any(ALL_STARTED in c.value for c in at.caption)


def test_repick_infeasible_shows_error(monkeypatch, nba_pub):
    from nbadfs import late_swap
    from nbadfs.optimizer import InfeasibleError
    pub, _ = nba_pub

    def boom(*a, **k):
        raise InfeasibleError("Can't re-pick around the 7 started player(s)")
    monkeypatch.setattr(late_swap, "repick", boom)
    at = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 19, 30))
    at.button(key="nba_repick_btn_single_entry").click().run()
    assert not at.exception
    assert any("Can't re-pick" in e.value for e in at.error)


def test_tweak_lists_in_progress_as_lock_only(monkeypatch, nba_late):
    from nbadfs_app import data, views
    monkeypatch.setattr(views, "REBUILD_CANDIDATES", 3)
    pub = nba_late
    now = dt.datetime(2026, 10, 23, 19, 30)
    at = _at(monkeypatch, pub, now)
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(pub / "nba", dg)
    started = _started(sd.pool, now)
    locks = list(at.multiselect(key="nba_locks").options)
    excl = list(at.multiselect(key="nba_excludes").options)
    by = sd.pool.set_index("dk_id")
    for d in started:
        assert views.player_label(by.loc[d], d, started) in locks
        assert not any(o.startswith(by.at[d, "name"] + " ·") or o.startswith("⏱ " + by.at[d, "name"])
                       for o in excl)
    assert any(o.startswith("⏱ ") for o in locks) and not any(o.startswith("⏱ ") for o in excl)
    rec = sd.lineups[(sd.lineups.contest_key == "single_entry") & (sd.lineups["rank"] == 0)].dk_id.astype(int).tolist()
    open_ids = [d for d in rec if d not in started]
    gone = open_ids[0]
    at.multiselect(key="nba_excludes").set_value([gone]).run()
    at.button(key="nba_rebuild").click().run()
    assert not at.exception
    rb = at.session_state["nba_rebuilt"]
    assert gone not in rb["ids"]
    for k, d in enumerate(rec):                                   # the rebuild is a re-pick of the shown lineup
        if d in started:
            assert rb["ids"][k] == d


def test_labels_mark_in_progress(nba_pub):
    from nbadfs_app import data, views
    pub, _ = nba_pub
    sd = data.load_slate(pub / "nba", 901)
    now = dt.datetime(2026, 10, 23, 19, 30)
    started = _started(sd.pool, now)
    by = sd.pool.set_index("dk_id")
    s = next(iter(started))
    o = int(sd.pool[~sd.pool.dk_id.isin(started)].dk_id.iloc[0])
    assert views.player_label(by.loc[s], s, started).startswith("⏱ ")
    assert not views.player_label(by.loc[o], o, started).startswith("⏱")
    assert views.player_label(by.loc[s], s) == views.player_label(by.loc[s], s, started).removeprefix("⏱ ")
    recs = {r["dk_id"]: r for r in views.builder_records(sd.pool, {"median": 1.0}, started=started)}
    assert all(r["name"].startswith("⏱ ") == (d in started) for d, r in recs.items())
    plain = {r["dk_id"]: r for r in views.builder_records(sd.pool, {"median": 1.0})}
    assert not any(r["name"].startswith("⏱") for r in plain.values())


def test_backups_after_tip_skip_started_players(monkeypatch, nba_injured):
    """After a tip, the 🩹 backups never bring in a started-game player and never swap out a started one."""
    from nbadfs import lineups as L
    from nbadfs_app import data, views
    pub, ids = nba_injured
    now = dt.datetime(2026, 10, 23, 19, 30)
    calls = []
    real = L.injury_backups

    def spy(*a, **k):
        out = real(*a, **k)
        calls.append((k, out))
        return out
    monkeypatch.setattr(views.nba_lineups, "injury_backups", spy)
    at = _at(monkeypatch, pub, now)
    assert not at.exception
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(pub / "nba", dg)
    started = _started(sd.pool, now)
    q = ids[dg]["q"]
    assert q in started                                           # the Q player's game has tipped
    assert not any(b.key == f"nba_rec_single_entry_backup_{q}" for b in at.button)   # no Apply for him
    assert any("game has started" in c.value for c in at.caption)
    assert calls
    for k, out in calls:
        assert k.get("fixed") is not None and k.get("exclude") is not None
        for _, b in out.iterrows():
            assert not {int(i) for i in b["in_dk_ids"]} & started
            assert not {int(i) for i in b["out_dk_ids"]} & started
    # a tagged player in the open game gets a backup from the open game only
    rec = sd.lineups[(sd.lineups.contest_key == "single_entry") & (sd.lineups["rank"] == 0)].dk_id.astype(int).tolist()
    open_ids = [d for d in rec if d not in started]
    assert open_ids
    fixed, excl = views.late_constraints(sd, rec, now)
    assert set(fixed.values()) == set(rec) - set(open_ids) and excl == started - set(rec)
    assert views.late_constraints(sd, rec, dt.datetime(2026, 10, 23, 18, 0)) == (None, None)


# ── fix round 1 ─────────────────────────────────────────────────────────────────────────────────────────

def _rank0(sd, key):
    return sd.lineups[(sd.lineups.contest_key == key) & (sd.lineups["rank"] == 0)].dk_id.astype(int).tolist()


def test_on_screen_lineup_needs_explicit_send(nba_late):
    from nbadfs_app import data, views
    sd = data.load_slate(nba_late / "nba", 901)
    se, lt = _rank0(sd, "single_entry"), _rank0(sd, "large_tournament")
    assert views.on_screen_lineup(sd, "large_tournament", se) == lt               # not sent: the shown recommendation
    assert views.on_screen_lineup(sd, "large_tournament", se, sent=True) == se    # sent: his lineup


def test_contest_switch_rebuild_uses_shown_recommendation(monkeypatch, nba_late):
    """My Lineup still holds the single-entry lineup (never sent); after switching to Large tournament the
    late-swap rebuild must keep the large-tournament lineup's started players, not the single-entry one's."""
    from nbadfs.config import NBA_CONTEST_TYPES
    from nbadfs_app import data, views
    monkeypatch.setattr(views, "REBUILD_CANDIDATES", 3)
    now = dt.datetime(2026, 10, 23, 19, 30)
    at = _at(monkeypatch, nba_late, now)
    assert not at.session_state["nba_my_sent"]
    at.selectbox(key="nba_contest_label").set_value(NBA_CONTEST_TYPES["large_tournament"]["label"]).run()
    sd = data.load_slate(nba_late / "nba", at.session_state["nba_dg"])
    started = _started(sd.pool, now)
    lt = _rank0(sd, "large_tournament")
    assert at.session_state["nba_my_ids"] != lt
    gone = next(d for d in lt if d not in started)
    at.multiselect(key="nba_excludes").set_value([gone]).run()
    at.button(key="nba_rebuild").click().run()
    assert not at.exception
    rb = at.session_state["nba_rebuilt"]
    assert any(d in started for d in lt)
    for k, d in enumerate(lt):
        if d in started:
            assert rb["ids"][k] == d


def test_my_sent_marker_set_and_reset(monkeypatch, nba_late):
    at = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 19, 30))
    assert at.session_state["nba_my_sent"] is False
    at.button(key="nba_builder_load").click().run()
    assert at.session_state["nba_my_sent"] is True
    at.selectbox(key="nba_slate").set_value("Main · 7:00 PM ET · 4 games").run()
    assert at.session_state["nba_my_sent"] is False                       # a new slate starts My Lineup over


def _swap_lines(at):
    return [m.value for m in at.markdown if m.value.startswith("Swap **")]


def test_swaps_skip_started_games(monkeypatch, nba_late):
    from nbadfs_app import data
    now = dt.datetime(2026, 10, 23, 19, 30)
    before = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 18, 0))
    sd = data.load_slate(nba_late / "nba", before.session_state["nba_dg"])
    started = _started(sd.pool, now)
    by = sd.pool.set_index("dk_id")
    sw = sd.swaps[sd.swaps.contest_key == "single_entry"]
    touching = sw[sw.out_id.astype(int).isin(started) | sw.in_id.astype(int).isin(started)]
    assert len(touching)                                                  # the fixture has swaps to hide
    names = {by.at[int(d), "name"] for d in [*touching.out_id, *touching.in_id] if int(d) in started}
    after = _at(monkeypatch, nba_late, now)
    lines = _swap_lines(after)
    assert len(lines) == len(sw) - len(touching)
    assert not any(f"**{n}**" in line for line in lines for n in names)


def test_swaps_hidden_while_repick_active(monkeypatch, nba_late):
    from nbadfs_app import views
    at = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 19, 30))
    at.button(key="nba_repick_btn_single_entry").click().run()
    assert not at.exception
    assert _swap_lines(at) == []
    assert any(views.SWAPS_HIDDEN in c.value for c in at.caption)


def test_repeated_repick_in_out_vs_original(monkeypatch, nba_late):
    from nbadfs_app import data
    at = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 19, 30))
    dg = at.session_state["nba_dg"]
    sd = data.load_slate(nba_late / "nba", dg)
    rec = _rank0(sd, "single_entry")
    at.button(key="nba_repick_btn_single_entry").click().run()
    at.button(key="nba_repick_btn_single_entry").click().run()
    assert not at.exception
    assert at.session_state[f"nba_repick_{dg}_single_entry"]["before"] == rec      # still the original
    md = "\n".join(m.value for m in at.markdown)
    assert "Compared with the original" in md
    assert any(b.label == "↩ Back to the original" for b in at.button)


def test_lock_survives_tip(monkeypatch, nba_late):
    from nbadfs_app import data
    at = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 18, 0))
    sd = data.load_slate(nba_late / "nba", at.session_state["nba_dg"])
    now = dt.datetime(2026, 10, 23, 19, 30)
    who = int(next(iter(_started(sd.pool, now))))
    at.multiselect(key="nba_locks").set_value([who]).run()
    assert at.multiselect(key="nba_locks").value == [who]
    monkeypatch.setattr(data, "now_et", lambda: now)
    at.run()
    assert not at.exception
    assert at.multiselect(key="nba_locks").value == [who]                 # the label gained ⏱, the lock stayed
    assert any(o.startswith("⏱ ") for o in at.multiselect(key="nba_locks").options)


def test_exclude_of_player_who_tips_drops_quietly(monkeypatch, nba_late):
    from nbadfs_app import data
    at = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 18, 0))
    sd = data.load_slate(nba_late / "nba", at.session_state["nba_dg"])
    now = dt.datetime(2026, 10, 23, 19, 30)
    who = next(d for d in _started(sd.pool, now) if bool(sd.pool.set_index("dk_id").at[d, "playable"]))
    at.multiselect(key="nba_excludes").set_value([who]).run()
    monkeypatch.setattr(data, "now_et", lambda: now)
    at.run()
    assert not at.exception
    assert who not in at.multiselect(key="nba_excludes").value         # started players can't be excluded


# ── final-review fixes ──────────────────────────────────────────────────────────────────────────────────

REBUILT = "This slate was rebuilt after"


def test_rebuilt_after_tip_helper():
    from nbadfs_app import data
    games = _games(("ORL", "MIA", "19:00", 224.5, -1.5), ("DEN", "LAL", "21:30", None, None))
    after = {"built_at_utc": "2026-10-25T23:30:00+00:00", "games": games}       # 7:30 PM ET
    assert data.rebuilt_after_tip(after, _n(20)) == "ORL @ MIA"
    assert data.rebuilt_after_tip(after, _n(22)) == "ORL @ MIA"                   # the first started game
    before = {**after, "built_at_utc": "2026-10-25T22:30:00+00:00"}              # 6:30 PM ET
    assert data.rebuilt_after_tip(before, _n(20)) is None
    assert data.rebuilt_after_tip(after, _n(18)) is None                          # nothing started yet
    assert data.rebuilt_after_tip({"games": games}, _n(20)) is None               # no build time
    assert data.rebuilt_after_tip({"built_at_utc": "2026-10-25T23:30:00+00:00", "games": 3}, _n(20)) is None


def _rebuilt_pub(src, tmp_path, built_utc):
    import shutil
    pub = tmp_path / "rebuilt"
    shutil.copytree(src, pub)
    for s in SLATES[:2]:
        p = pub / "nba" / str(s["draft_group_id"]) / "build_meta.json"
        meta = json.loads(p.read_text())
        meta["built_at_utc"] = built_utc
        p.write_text(json.dumps(meta))
    return pub


def _rebuilt_warnings(at):
    return [w.value for w in at.warning if REBUILT in w.value]


def test_rebuilt_after_tip_warning_shown(monkeypatch, nba_late, tmp_path):
    pub = _rebuilt_pub(nba_late, tmp_path, "2026-10-23T23:15:00+00:00")       # 7:15 PM ET, after the 7:00 tips
    at = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 19, 30))
    assert not at.exception
    warns = _rebuilt_warnings(at)
    assert len(warns) == 2                                                  # ⭐ Recommended and 🔁 Tweak & Rebuild
    assert "ATL @ CHA tipped" in warns[0] and "🛠 My Lineup" in warns[0]
    at.button(key="nba_builder_load").click().run()                         # he sent his lineup: Tweak uses it
    assert len(_rebuilt_warnings(at)) == 1


def test_rebuilt_before_tip_no_warning(monkeypatch, nba_late, tmp_path):
    pub = _rebuilt_pub(nba_late, tmp_path, "2026-10-23T22:30:00+00:00")       # 6:30 PM ET
    at = _at(monkeypatch, pub, dt.datetime(2026, 10, 23, 19, 30))
    assert not at.exception and _rebuilt_warnings(at) == []


def test_infeasible_error_dollars_escaped(monkeypatch, nba_late):
    from nbadfs import late_swap
    from nbadfs.optimizer import InfeasibleError
    from nbadfs_app import views
    monkeypatch.setattr(views, "REBUILD_CANDIDATES", 3)

    def boom(*a, **k):
        raise InfeasibleError("Can't re-pick: they use $38,000 of the cap, leaving $12,000 for 3 open spot(s).")
    monkeypatch.setattr(late_swap, "repick", boom)
    at = _at(monkeypatch, nba_late, dt.datetime(2026, 10, 23, 19, 30))
    at.button(key="nba_repick_btn_single_entry").click().run()
    errs = [e.value for e in at.error if "Can't re-pick" in e.value]
    assert errs and all("\\$38,000" in e and "\\$12,000" in e for e in errs)
    at.multiselect(key="nba_excludes").set_value([_first_exclude(at)]).run()    # 🔁 Rebuild hits it too
    at.button(key="nba_rebuild").click().run()
    errs = [e.value for e in at.error if "Can't re-pick" in e.value]
    assert errs and all("\\$38,000" in e for e in errs)


def _first_exclude(at):
    from nbadfs_app import data
    sd = data.load_slate(data.published_dir(), at.session_state["nba_dg"])
    started = _started(sd.pool, dt.datetime(2026, 10, 23, 19, 30))
    return int(sd.pool[sd.pool.playable.astype(bool) & ~sd.pool.dk_id.isin(started)].dk_id.iloc[0])


# ── 📒 My Results ───────────────────────────────────────────────────────────────────────────────────────

RESULTS_EMPTY = ("No NBA entries yet. Download your DraftKings entry history (any sport) and your NBA contests "
                 "appear here. For lineup detail, also download a contest's standings.")


def _results_root(tmp_path, nba_pub, entries=None, contests=None, player_days=None):
    """data/published/nba (copied from the fixture) + data/history/nba with the given frames."""
    import shutil
    from nfldfs import entries as ent
    pub, _ = nba_pub
    root = tmp_path / "data"
    shutil.copytree(pub / "nba", root / "published" / "nba")
    hist = root / "history" / "nba"
    if entries is not None:
        ent.upsert_entries(hist / "entries.parquet", entries)
    if contests is not None:
        hist.mkdir(parents=True, exist_ok=True)
        contests.to_parquet(hist / "contests.parquet", index=False)
    if player_days is not None:
        hist.mkdir(parents=True, exist_ok=True)
        player_days.to_parquet(hist / "player_days.parquet", index=False)
    return root


def _entry(eid, cid, ctype, fee, won, players="", date="2026-10-23"):
    return {"entry_id": eid, "contest_id": cid, "slate_date": date, "contest_name": f"NBA ${fee:g} Contest {eid}",
            "contest_type": ctype, "entry_fee": fee, "winnings": won, "place": 10.0, "field_size": 100.0,
            "points": 250.0, "players": players, "projected": 240.0, "lineup_source": "Not from the app",
            "typed_fields": ""}


def _three_entries(nba_pub):
    _, res = nba_pub
    ids = ",".join(str(int(i)) for i in res["pool"]["dk_id"].head(8))
    e = pd.DataFrame([_entry("n1", "c1", "single_entry", 5.0, 0.0, ids),
                      _entry("n2", "c2", "tournament", 3.0, 10.0),
                      _entry("n3", "c3", "double_up", 10.0, 20.0)])
    c = pd.DataFrame([{"contest_id": "c1", "draft_group_id": 901, "slate_date": "2026-10-23", "slate_name": "Main",
                       "contest_name": "NBA $5 Contest n1", "entry_fee": 5.0},
                      {"contest_id": "c2", "draft_group_id": 905, "slate_date": "2026-10-23", "slate_name": "Early",
                       "contest_name": "NBA $3 Contest n2", "entry_fee": 3.0}])
    return e, c


def _results_app(monkeypatch, root, hosted):
    return _app(monkeypatch, root / "published", hosted)


def _entries_metric(at):
    return [m.value for m in at.metric if m.label == "Entries"]


def test_nba_results_empty_state_without_files(monkeypatch, tmp_path, nba_pub):
    root = _results_root(tmp_path, nba_pub)
    assert not (root / "history" / "nba").exists()
    at = _results_app(monkeypatch, root, "1")
    assert not at.exception
    assert any(i.value == RESULTS_EMPTY for i in at.info)


def test_nba_results_totals_and_types(monkeypatch, tmp_path, nba_pub):
    from nbadfs.config import NBA_CONTEST_TYPES
    from nbadfs.results import player_day_rows
    e, c = _three_entries(nba_pub)
    root = _results_root(tmp_path, nba_pub, e, c, player_day_rows(nba_pub[1]["pool"], "2026-10-23"))
    at = _results_app(monkeypatch, root, "1")
    assert not at.exception
    assert _entries_metric(at) == ["3"]
    captions = " ".join(x.value for x in at.caption)
    for key in ("single_entry", "tournament", "double_up"):
        assert f"**{NBA_CONTEST_TYPES[key]['label']}**" in captions
    labels = [x.label for x in at.expander if "Contest n" in x.label]
    assert len(labels) == 3 and any(NBA_CONTEST_TYPES["single_entry"]["label"] in x for x in labels)
    assert not [b for b in at.button if str(b.key).startswith("nba_save_")]
    at.selectbox(key="nba_res_type").set_value("tournament").run()
    assert not at.exception and _entries_metric(at) == ["1"]


def test_nba_results_slate_filter(monkeypatch, tmp_path, nba_pub):
    e, c = _three_entries(nba_pub)
    at = _results_app(monkeypatch, _results_root(tmp_path, nba_pub, e, c), "1")
    sb = at.selectbox(key="nba_res_slate")
    assert list(sb.options) == ["All slates", "Early", "Main", "Unknown slate"]
    sb.set_value("Early").run()
    assert not at.exception and _entries_metric(at) == ["1"]
    labels = [x.label for x in at.expander if "Contest n" in x.label]
    assert len(labels) == 1 and "Contest n2" in labels[0]
    at.selectbox(key="nba_res_slate").set_value("Unknown slate").run()
    labels = [x.label for x in at.expander if "Contest n" in x.label]
    assert len(labels) == 1 and "Contest n3" in labels[0]


def test_slate_names_by_contest_id():
    from nbadfs_app import data
    e = pd.DataFrame({"contest_id": ["c1", "c9", ""]})
    c = pd.DataFrame({"contest_id": ["c1"], "slate_name": ["Main"]})
    assert list(data.slate_names(e, c)) == ["Main", "Unknown slate", "Unknown slate"]
    assert list(data.slate_names(e, pd.DataFrame())) == ["Unknown slate"] * 3


def test_nba_season_label():
    from nbadfs_app.data import nba_season
    assert nba_season("2026-10-01") == "2026-27"
    assert nba_season("2027-06-15") == "2026-27"
    assert nba_season("2026-09-30") == "2025-26"
    assert nba_season(dt.date(2099, 12, 1)) == "2099-00"


def test_nba_edit_writes_nba_file(monkeypatch, tmp_path, nba_pub):
    from nfldfs import config
    from nfldfs import entries as ent
    from nfldfs_app import actions
    nfl_hist = tmp_path / "nfl_history"
    monkeypatch.setattr(config, "HISTORY", nfl_hist)
    monkeypatch.setattr(actions, "_publish", lambda message: "published")
    e, c = _three_entries(nba_pub)
    root = _results_root(tmp_path, nba_pub, e, c)
    at = _results_app(monkeypatch, root, "0")
    assert not at.exception
    at.number_input(key="nba_win_n1").set_value(30.0)
    at.button(key="nba_save_n1").click().run()
    assert not at.exception
    assert any("Saved" in s.value for s in at.success)
    saved = ent.load_entries(root / "history" / "nba" / "entries.parquet").set_index("entry_id")
    assert saved.at["n1", "winnings"] == 30.0 and "winnings" in saved.at["n1", "typed_fields"]
    assert not nfl_hist.exists()


def test_nba_add_entry_writes_nba_file(monkeypatch, tmp_path, nba_pub):
    from nfldfs import config
    from nfldfs import entries as ent
    from nfldfs_app import actions
    nfl_hist = tmp_path / "nfl_history"
    monkeypatch.setattr(config, "HISTORY", nfl_hist)
    monkeypatch.setattr(actions, "_publish", lambda message: "published")
    root = _results_root(tmp_path, nba_pub)
    at = _results_app(monkeypatch, root, "0")
    assert any(i.value.startswith(RESULTS_EMPTY) for i in at.info)
    at.text_input[0].set_value("NBA $5 Hand Entry")
    at.button[[b.label for b in at.button].index("Save entry")].click().run()
    assert not at.exception
    saved = ent.load_entries(root / "history" / "nba" / "entries.parquet")
    assert list(saved.contest_name) == ["NBA $5 Hand Entry"]
    assert not nfl_hist.exists()


@pytest.mark.parametrize("hosted", ["1", "0"])
@pytest.mark.parametrize("slates", [[], None])
def test_nba_results_reachable_without_published_slate(monkeypatch, tmp_path, nba_pub, hosted, slates):
    e, c = _three_entries(nba_pub)
    root = _results_root(tmp_path, nba_pub, e, c)
    if slates is None:
        import shutil
        shutil.rmtree(root / "published" / "nba")                  # before the first build: no nba/ folder
    else:
        (root / "published" / "nba" / "slates.json").write_text(json.dumps(slates))
    at = _results_app(monkeypatch, root, hosted)
    assert not at.exception
    assert any("My Results" in s.value for s in at.subheader)
    assert _entries_metric(at) == ["3"]
    assert len([x for x in at.expander if "Contest n" in x.label]) == 3
    if slates == []:
        assert any("No NBA slate today" in i.value for i in at.info)
    else:
        assert any("No NBA lineups built yet" in w.value for w in at.warning)


def test_nba_results_stale_slate_choice_resets(monkeypatch, tmp_path, nba_pub):
    e, c = _three_entries(nba_pub)
    root = _results_root(tmp_path, nba_pub, e, c)
    at = _results_app(monkeypatch, root, "1")
    at.selectbox(key="nba_res_slate").set_value("Early").run()
    assert _entries_metric(at) == ["1"]
    path = root / "history" / "nba" / "contests.parquet"           # the Early contest leaves the map
    c[c.slate_name != "Early"].to_parquet(path, index=False)
    import os
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    at.run()
    assert not at.exception
    assert at.selectbox(key="nba_res_slate").value == "All slates"
    assert _entries_metric(at) == ["3"]


def test_render_frames_default_profile_is_fresh(monkeypatch):
    import dataclasses
    from nfldfs_app import view_results
    seen = []
    monkeypatch.setattr(view_results, "_render", lambda e, pw, hosted, profile: seen.append(profile))
    monkeypatch.setattr(view_results, "NFL_PROFILE", dataclasses.replace(
        view_results.NFL_PROFILE, current_season="1999"))
    view_results.render_frames(pd.DataFrame(), pd.DataFrame(), True)
    assert seen[0].current_season != "1999" and seen[0].key_prefix == ""


def test_slate_picker_shown_with_one_slate(monkeypatch, nba_pub, tmp_path):
    pub, _ = nba_pub
    one = tmp_path / "one"
    import shutil
    shutil.copytree(pub, one)
    (one / "nba" / "slates.json").write_text(json.dumps(SLATES[:1]))
    at = _app(monkeypatch, one, "0")
    assert not at.exception
    assert list(at.selectbox(key="nba_slate").options) == ["Main · 7:00 PM ET · 4 games"]


def test_unbuilt_slates_caption(monkeypatch, nba_pub):
    pub, _ = nba_pub
    at = _app(monkeypatch, pub, "1")
    assert any(c.value == "Not built yet: Late Night · 10:00 PM ET · 2 games" for c in at.caption)


def test_nba_download_records_my_lineup_and_repick(monkeypatch, nba_late, tmp_path):
    from nbadfs import config as nba_config
    from nbadfs_app import data, views
    from nfldfs_app import actions
    out = tmp_path / "nba_proc"
    monkeypatch.setattr(nba_config, "PROCESSED_NBA", out)
    monkeypatch.setattr(data, "now_et", lambda: dt.datetime(2026, 10, 23, 19, 30))
    seen = []
    real = views._record_args

    def spy(sd, ids, kind):
        a = real(sd, ids, kind)
        seen.append((kind, list(ids), a))
        return a
    monkeypatch.setattr(views, "_record_args", spy)
    at = _app(monkeypatch, nba_late, "0")
    assert not at.exception
    assert [k for k, _, _ in seen] == ["my_lineup"]               # plain Recommended isn't recorded
    at.button(key="nba_repick_btn_single_entry").click().run()
    assert not at.exception
    dg = at.session_state["nba_dg"]
    rp = at.session_state[f"nba_repick_{dg}_single_entry"]
    by_kind = {k: (ids, a) for k, ids, a in seen}
    assert set(by_kind) == {"my_lineup", "repick"} and by_kind["repick"][0] == rp["ids"]
    for kind, (ids, a) in by_kind.items():                        # what a click runs, with the real writer
        assert a["on_click"] is actions.record_my_build
        assert a["args"][1] == "2026-10-23" and a["args"][2] == out / "my_builds.parquet"
        assert a["kwargs"] == {"draft_group_id": dg, "kind": kind}
        a["on_click"](ids, *a["args"][1:], **a["kwargs"])
    b = pd.read_parquet(out / "my_builds.parquet")
    assert sorted(b["kind"]) == ["my_lineup", "repick"] and set(b["draft_group_id"]) == {dg}
    seen.clear()
    hosted = _app(monkeypatch, nba_late, "1")
    assert not hosted.exception and all(a == {} for _, _, a in seen)      # hosted: nothing to record


# ── header layout: centered title → refresh row → slate + contest type row ──────────────────────────────

CENTER_NBA = "<h1 style='text-align:center'>NBA DFS Lineups</h1>"


def _walk(node):
    """Every element and block under `node`, in display order (depth first)."""
    out = []
    for child in getattr(node, "children", {}).values():
        out.append(child)
        out.extend(_walk(child))
    return out


def _find(seq, pred):
    return next(i for i, n in enumerate(seq) if pred(n))


def _is_key(key):
    return lambda n: getattr(n, "key", None) == key


def _has(text, kind=None):
    return lambda n: (kind is None or getattr(n, "type", "") == kind) and \
        text in str(getattr(n, "value", "") if not hasattr(n, "children") else getattr(n, "label", "") or "")


def _with_steps(src, dst):
    import shutil
    shutil.copytree(src, dst)
    (dst / "nba" / "run_status.json").write_text(json.dumps({"stage": "nba", "ok": True, "steps": [
        {"name": "nba_build", "ok": True, "message": "built 2 slates"}]}))
    return dst


def test_nba_header_order(monkeypatch, nba_pub, tmp_path):
    pub, _ = nba_pub
    at = _app(monkeypatch, _with_steps(pub, tmp_path / "p"), "0")
    assert not at.exception
    assert CENTER_NBA in at.main.markdown[0].value
    assert at.selectbox(key="nba_slate").value == "Main · 7:00 PM ET · 4 games"
    assert at.selectbox(key="nba_contest_label")
    assert not [r for r in at.radio if r.key == "nba_slate"]
    assert not any(b.key == "nba_refresh" for b in at.sidebar.button)
    assert "Refresh NBA now" in at.main.button(key="nba_refresh").label
    seq = _walk(at.main)
    order = [_find(seq, _has(CENTER_NBA, "markdown")), _find(seq, _has("Last refreshed:", "markdown")),
             _find(seq, _is_key("nba_refresh")), _find(seq, _has("Everything refreshed", "expander")),
             _find(seq, _is_key("nba_slate")), _find(seq, _is_key("nba_contest_label")),
             _find(seq, lambda n: getattr(n, "type", "") == "popover"), _find(seq, _has("<b>Games</b>", "markdown")),
             _find(seq, lambda n: getattr(n, "type", "") == "tab_container")]
    assert order == sorted(order)
    assert not [p for p in _walk(at.sidebar) if getattr(p, "type", "") == "popover"]
    sidebar_md = " ".join(m.value for m in at.sidebar.markdown)
    assert "### 🏀 NBA DFS" in sidebar_md
    assert any("sims" in c.value for c in at.sidebar.caption)      # slate stats stay in the sidebar


def test_nba_header_hosted_get_latest(monkeypatch, nba_pub, tmp_path):
    pub, _ = nba_pub
    at = _app(monkeypatch, _with_steps(pub, tmp_path / "p"), "1")
    assert not at.exception
    assert not any(b.key == "nba_get_latest" for b in at.sidebar.button)
    assert not any(b.key == "nba_refresh" for b in at.button)
    seq = _walk(at.main)
    order = [_find(seq, _has("Last refreshed:", "markdown")), _find(seq, _is_key("nba_get_latest")),
             _find(seq, _has("Everything refreshed", "expander")), _find(seq, _is_key("nba_slate"))]
    assert order == sorted(order)
    assert any("Hosted copy" in c.value for c in at.sidebar.caption)
    at.button(key="nba_get_latest").click().run()
    assert not at.exception
    seq = _walk(at.main)
    up = _find(seq, _has("Up to date"))
    assert _find(seq, _has(CENTER_NBA, "markdown")) < up < _find(seq, _has("Last refreshed:", "markdown"))


def test_nba_header_without_slate(monkeypatch, tmp_path):
    (tmp_path / "nba").mkdir()
    (tmp_path / "nba" / "slates.json").write_text("[]")
    (tmp_path / "nba" / "run_status.json").write_text(json.dumps({"stage": "nba", "ok": True, "steps": [
        {"name": "nba_salaries", "ok": True, "message": "no NBA slate today"}]}))
    at = _app(monkeypatch, tmp_path, "0")
    assert not at.exception
    assert CENTER_NBA in at.main.markdown[0].value
    seq = _walk(at.main)
    order = [_find(seq, _has(CENTER_NBA, "markdown")), _find(seq, _has("Next automatic build:")),
             _find(seq, _is_key("nba_refresh")), _find(seq, _has("Everything refreshed", "expander")),
             _find(seq, _has("No NBA slate today")), _find(seq, _has("📒 My Results"))]
    assert order == sorted(order)
    hosted = _app(monkeypatch, tmp_path, "1")
    assert not hosted.exception
    assert any(b.key == "nba_get_latest" for b in hosted.main.button)


# ── matchup column (defense vs position) ───────────────────────────────────────────────────────────────

GOOD = "#2e7d32"


def _mu_frame(rated=True):
    """Two players from the nba_pub-shaped pool: the first rated "Good · 8th-easiest for G", the second unrated."""
    df = pd.DataFrame({"slot": ["PG", "C"], "dk_id": [1, 2], "name": ["Ann Guard", "Cal Center"],
                       "positions": ["PG/SG", "C"], "team": ["BOS", "BOS"], "opp": ["NYK", "NYK"],
                       "salary": [8000, 6000], "median": [40.0, 30.0], "floor": [30.0, 20.0], "ceiling": [55.0, 45.0],
                       "own_pct": [20.0, 8.0], "tier": ["Popular", "Moderate"], "status": ["", ""],
                       "value": [5.0, 5.0], "playable": [True, True]})
    if rated:
        df = df.assign(mu_group=["G", "C"], mu_rank=[8.0, np.nan], mu_ratio=[1.05, np.nan], mu_label=["Good", ""],
                       mu_color=[GOOD, ""], mu_text=["Good · 8th-easiest for G", ""])
    return df


def _cell_css(styler, col):
    styles = styler._compute().ctx
    j = list(styler.data.columns).index(col)
    return ["; ".join(f"{k}: {v}" for k, v in styles.get((i, j), [])) for i in range(len(styler.data))]


def test_lineup_table_matchup_column():
    from nbadfs_app import views
    st_ = views.lineup_table(_mu_frame())
    cols = list(st_.data.columns)
    assert cols[cols.index("Team") + 1] == "Matchup"
    assert list(st_.data["Matchup"]) == ["vs NYK · Good · 8th-easiest for G", "vs NYK"]
    css = _cell_css(st_, "Matchup")
    assert f"background-color: {GOOD}" in css[0] and "color: white" in css[0]
    assert css[1] == ""                                                  # unrated: no background, no white text


def test_pool_table_matchup_replaces_opp():
    from nbadfs_app import views
    st_ = views.pool_table(_mu_frame())
    cols = list(st_.data.columns)
    assert "Opp" not in cols and cols[cols.index("Team") + 1] == "Matchup"
    assert list(st_.data["Matchup"]) == ["vs NYK · Good · 8th-easiest for G", "vs NYK"]
    css = _cell_css(st_, "Matchup")
    assert f"background-color: {GOOD}" in css[0] and css[1] == ""


def test_old_pool_without_matchup_columns():
    from nbadfs_app import views
    old = _mu_frame(rated=False)
    for st_ in (views.lineup_table(old), views.pool_table(old)):
        assert list(st_.data["Matchup"]) == ["vs NYK", "vs NYK"]
        assert _cell_css(st_, "Matchup") == ["", ""]
        st_.to_html()                                                    # renders without error
    assert views.matchup_tag(old.iloc[0]) == "vs NYK"


def test_swap_line_matchup_tag(monkeypatch, nba_pub):
    from nbadfs_app import views
    df = _mu_frame()
    tag = views.matchup_tag(df.iloc[0])
    assert f"background:{GOOD}" in tag and "color:#fff" in tag and "vs NYK · Good · 8th-easiest for G</span>" in tag
    assert views.matchup_tag(df.iloc[1]) == "vs NYK"                      # unrated: plain text, no colored chip
    line = views.swap_text(df.iloc[1], df.iloc[0], 0.012)
    assert line.startswith("Swap **Cal Center** → **Ann Guard** (PG/SG, BOS, ")
    assert f"%) {tag} · +\\$2,000 · ▲ +1.2 pts" in line
    at = _app(monkeypatch, nba_pub[0], "1")                              # old pool (no ratings): plain "vs OPP"
    assert not at.exception
    lines = _swap_lines(at)
    assert lines and all("%) vs " in s and ">vs " not in s for s in lines)


def test_builder_records_use_defense_matchup(nba_pub):
    from nbadfs_app import data, views
    pub, _ = nba_pub
    sd = data.load_slate(pub / "nba", 901)
    pool = sd.pool.copy()
    pool["mu_label"], pool["mu_color"], pool["mu_text"] = "", "", ""
    first = int(pool.loc[pool["playable"].astype(bool), "dk_id"].iloc[0])
    i = pool.index[pool["dk_id"] == first][0]
    pool.loc[i, ["mu_label", "mu_color", "mu_text"]] = ["Good", "#2e7d32", "Good · 8th-easiest for G"]
    recs = {r["dk_id"]: r for r in views.builder_records(pool, {"median": 1.0})}
    assert (recs[first]["mu_label"], recs[first]["mu_color"]) == ("Good", "#2e7d32")
    other = next(r for d, r in recs.items() if d != first)
    assert other["mu_label"].endswith("implied")          # unrated players keep the implied-total chip


def test_recommended_lineups_carry_matchup(nba_pub):
    import pandas as pd
    from nbadfs_app import data
    pub, _ = nba_pub
    f = pub / "nba" / "901" / "pool.parquet"
    pool = pd.read_parquet(f)
    pool["mu_label"], pool["mu_color"], pool["mu_text"] = "Good", "#2e7d32", "Good · 8th-easiest for G"
    pool.to_parquet(f)
    sd = data.load_slate(pub / "nba", 901)
    assert (sd.lineups["mu_text"] == "Good · 8th-easiest for G").all()
