"""🏀 NBA page: sidebar, header, slate picker and the ⭐ Recommended / 🛠 My Lineup / 🔁 Tweak & Rebuild /
📒 My Results tabs. Session-state keys all start with `nba_` so they never collide with the NFL page."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import pandas as pd
import streamlit as st

from nbadfs import config as nba_config
from nbadfs import late_swap
from nbadfs import lineups as nba_lineups
from nbadfs.config import NBA_CONTEST_TYPES, SALARY_CAP
from nbadfs.optimizer import InfeasibleError
from nbadfs.rules import ROSTER_SLOTS, SLOT_POSITIONS, upload_csv_text, validate_lineup
from nbadfs_app import data
from nfldfs.sim_eval import contest_metric, lineup_scores
from nfldfs_app import actions, ui, view_results
from nfldfs_app import data as app_data
from nfldfs_app.view_builder import add_injury_fields, apply_builder_value

POSITIONS = ["PG", "SG", "SF", "PF", "C"]
SLOT_ELIG = {s: [p for p in POSITIONS if p in SLOT_POSITIONS[s]] for s in ROSTER_SLOTS}
N_SLOTS = len(ROSTER_SLOTS)
BUILDS_ET = ((14, 0), (18, 30))              # mirrors scripts/launchagents nba_afternoon / nba_evening
REBUILD_CANDIDATES = nba_lineups.REBUILD_CANDIDATES
SIMS_HELP = "Share of simulated nights where this happens — for comparing lineups, not real-world odds."
NOT_BUILT_HOSTED = " — the Mac publishes them at 2:00 PM and 6:30 PM ET."
SORTS = {"Median": "median", "Ceiling": "ceiling", "Value (pts/$1K)": "value", "Ownership": "own_pct",
         "Salary": "salary"}
BUILDER_FIELDS = ["dk_id", "name", "position", "team", "opp", "salary", "median", "ceiling", "own_pct", "tier",
                  "score", "value", "mu_color", "mu_text", "mu_label", "out", "slots", "inj", "inj_color", "inj_fg",
                  "inj_title"]
INJURED_ONLY = "🩹 Injured / questionable only"
STARTED = "⏱ "                                   # in front of names of players whose game has tipped
REPICK = "🔄 Re-pick open games"
SWAPS_HIDDEN = "Swaps are hidden while the re-picked lineup is shown — they were measured against the original."
REPICK_HELP = ("Keeps the players whose games have started in their slots and re-picks only the spots in games "
               "that haven't tipped.")


# ── helpers (pure, tested) ──────────────────────────────────────────────────────────────────────────────

def next_build(now_et: dt.datetime) -> dt.datetime:
    """The next automatic NBA build (daily 2:00 PM and 6:30 PM ET) strictly after now."""
    day = now_et.replace(hour=0, minute=0, second=0, microsecond=0)
    for add in (0, 1):
        for h, m in BUILDS_ET:
            cand = (day + dt.timedelta(days=add)).replace(hour=h, minute=m)
            if cand > now_et:
                return cand
    raise AssertionError("unreachable")


KEY_MARKDOWN = (
    "**Game style:** DraftKings NBA **Classic** only — PG, SG, SF, PF, C, G (PG/SG), F (SF/PF), UTIL; "
    "\\$50,000 cap; players from at least 2 games.\n\n"
    "**Ownership** — share of the field expected to play him\n"
    "- 🔥 **Chalk** 25%+ · safe, but no edge\n"
    "- **Popular** 10–25%\n"
    "- **Moderate** 5–10%\n"
    "- 💎 **Contrarian** under 5% · if he hits, you pass most of the field\n\n"
    "_Cash games: lean Chalk. Tournaments: mix in Moderate/Contrarian._\n\n"
    "**Matchup** — DraftKings points the opponent allowed to that position group (guards / forwards / centers) "
    "over its last 10 games; 1st-easiest = allows the most.")


def player_label(row, dk_id=None, started=()) -> str:
    """"Name · PG/SG · TEAM · $X" (+ injury chip); "⏱ " in front when his game is in `started` (dk_ids)."""
    if "inj_tag" in row.index:
        chip = ui.row_chip_text(row)
        out = f" · {chip}" if chip else ""
    else:                                          # builds made before injury tags
        out = "" if bool(row["playable"]) else " · OUT"
    pid = dk_id if dk_id is not None else row["dk_id"] if "dk_id" in row.index else row.name
    mark = STARTED if started and int(pid) in started else ""
    return f"{mark}{row['name']} · {row['positions']} · {row['team']} · {ui.money(row['salary'])}{out}"


def started_ids(sd: data.SlateData, now) -> set[int]:
    """dk_ids of players whose game has tipped (empty before the first tip, or for builds without tip times)."""
    if now is None or "tip" not in sd.pool.columns:
        return set()
    return late_swap.in_progress_ids(sd.pool, now)


def all_started(sd: data.SlateData, now) -> bool:
    return bool(started_ids(sd, now)) and late_swap.started_games(sd.pool, now) >= {str(g) for g in sd.pool["game"]}


def late_constraints(sd: data.SlateData, ids, now):
    """(fixed, exclude) from late_swap.started_constraints for a full lineup once a game has tipped, else
    (None, None): backups then never swap out a started player nor bring one in."""
    if not started_ids(sd, now):
        return None, None
    return late_swap.started_constraints(sd.pool, [int(i) for i in ids], now)


def mark_started(df: pd.DataFrame, started) -> pd.DataFrame:
    """A copy of a lineup frame with "⏱ " in front of started players' names (for display)."""
    if not started:
        return df
    out = df.copy()
    out["name"] = [f"{STARTED}{n}" if int(d) in started else n for n, d in zip(out["name"], out["dk_id"])]
    return out


def in_out_text(before, after, pool: pd.DataFrame) -> str:
    """"Compared with the original — In: A, B · Out: C, D" (markdown): players new to / gone from `after`
    relative to `before` (the lineup before the first re-pick, which "Back to the original" restores)."""
    name = pool.set_index("dk_id")["name"]
    ins = [ui.safe(name.get(int(d), d)) for d in after if int(d) not in {int(x) for x in before}]
    outs = [ui.safe(name.get(int(d), d)) for d in before if int(d) not in {int(x) for x in after}]
    if not ins and not outs:
        return "Compared with the original: no changes — the open spots already hold the best picks."
    return f"Compared with the original — **In:** {', '.join(ins)} · **Out:** {', '.join(outs)}"


def delta_text(delta: float) -> str:
    v = round(float(delta) * 100, 1) + 0.0         # round first: a tiny negative must not read "−0.0"
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.1f} pts"


def _mu(row_or_df, col: str):
    """mu_text / mu_color as "" where missing (pools built before matchup ratings have no mu_* columns)."""
    if isinstance(row_or_df, pd.DataFrame):
        if col not in row_or_df.columns:
            return [""] * len(row_or_df)
        return ["" if pd.isna(v) else str(v) for v in row_or_df[col]]
    v = row_or_df.get(col, "")
    return "" if pd.isna(v) else str(v)


def matchup_cells(df: pd.DataFrame) -> list[str]:
    """"vs OPP · Good · 8th-easiest for G", or just "vs OPP" when unrated."""
    return [f"vs {o} · {t}" if t else f"vs {o}" for o, t in zip(df["opp"].astype(str), _mu(df, "mu_text"))]


def _style_matchup(view: pd.DataFrame, df: pd.DataFrame):
    """view.style with the Matchup cells colored by mu_color; unrated cells stay unstyled."""
    colors = _mu(df, "mu_color")
    css = ui._matchup_css(colors)
    return view.style.apply(lambda col: [c if colors[i] else "" for i, c in enumerate(css(col))],
                            subset=["Matchup"])


def matchup_tag(row) -> str:
    """The incoming player's matchup for a swap line: a colored chip when rated, else plain "vs OPP"."""
    text, color = _mu(row, "mu_text"), _mu(row, "mu_color")
    if not text or not color:
        return f"vs {row['opp']}"
    return (f"<span style='background:{color};color:#fff;font-weight:600;font-size:12px;"
            f"padding:1px 6px;border-radius:4px'>vs {row['opp']} · {text}</span>")


def swap_text(o, n, delta) -> str:
    """Markdown for one swap: out player `o` → in player `n` (pool rows), with n's matchup tag."""
    diff = int(n["salary"]) - int(o["salary"])
    shown = round(float(delta) * 100, 1)
    arrow = "▲" if shown > 0 else "▼" if shown < 0 else "＝"
    oc = ui.injury_chip(o.get("inj_tag", ""), o.get("lean", ""))
    nc = ui.injury_chip(n.get("inj_tag", ""), n.get("lean", ""))
    return (f"Swap **{ui.safe(o['name'])}**{' ' + oc if oc else ''} → **{ui.safe(n['name'])}**"
            f"{' ' + nc if nc else ''} "
            f"({n['positions']}, {n['team']}, {ui.TIER_ICON[n['tier']]} "
            f"{n['own_pct']:.1f}%) {matchup_tag(n)} · {'+' if diff >= 0 else '−'}\\${abs(diff):,} · "
            f"{arrow} {delta_text(delta)}")


def lineup_table(df: pd.DataFrame):
    view = pd.DataFrame({
        "Slot": df["slot"].to_numpy(), "Player": ui.names_with_chips(df), "Team": df["team"].to_numpy(),
        "Matchup": matchup_cells(df), "Salary": df["salary"].to_numpy(), "Median": df["median"].to_numpy(), "Floor": df["floor"].to_numpy(),
        "Ceiling": df["ceiling"].to_numpy(), "Own %": df["own_pct"].to_numpy(),
        "Tier": df["tier"].map(ui.TIER_ICON).to_numpy()})
    return _style_matchup(view, df).format({"Salary": "${:,.0f}", "Median": "{:.1f}", "Floor": "{:.1f}",
                                            "Ceiling": "{:.1f}", "Own %": "{:.0f}%"})


def pool_table(df: pd.DataFrame):
    view = pd.DataFrame({
        "Player": ui.names_with_chips(df), "Pos": df["positions"].to_numpy(), "Team": df["team"].to_numpy(),
        "Matchup": matchup_cells(df), "Salary": df["salary"].to_numpy(), "Median": df["median"].to_numpy(),
        "Floor": df["floor"].to_numpy(), "Ceiling": df["ceiling"].to_numpy(), "Pts/$1K": df["value"].to_numpy(),
        "Own %": df["own_pct"].to_numpy(), "Tier": df["tier"].map(ui.TIER_ICON).to_numpy()})
    if ui.has_injury_data(df):
        view["News"] = [ui.news_text(r) for _, r in df.iterrows()]
    else:
        view["Status"] = df["status"].fillna("").to_numpy()
    return _style_matchup(view, df).format({"Salary": "${:,.0f}", "Median": "{:.1f}", "Floor": "{:.1f}",
                                            "Ceiling": "{:.1f}", "Pts/$1K": "{:.2f}", "Own %": "{:.1f}%"})


def pool_view(pool, positions, tiers, sort_label, injured_only=False):
    """Playable players by position/tier, sorted; with injured_only, every tagged player (any tag) instead."""
    has_pos = pool["positions"].map(lambda s: bool(set(str(s).split("/")) & set(positions)))
    keep = (pool["inj_tag"].fillna("").astype(str) != "") if injured_only and ui.has_injury_data(pool) \
        else pool["playable"].astype(bool)
    v = pool[keep & has_pos & pool["tier"].isin(tiers)].copy()
    v["value"] = v["median"] / (v["salary"] / 1000)
    return v.sort_values(SORTS[sort_label], ascending=False, kind="stable").reset_index(drop=True)


def builder_records(pool: pd.DataFrame, weights: dict, lineup_ids=(), started=()) -> list[dict]:
    keep = {int(i) for i in lineup_ids if i is not None}
    play = pool[pool["playable"].astype(bool) | pool["dk_id"].isin(keep)].copy()
    if started:
        play["name"] = [f"{STARTED}{n}" if int(d) in started else n for n, d in zip(play["name"], play["dk_id"])]
    play["out"] = ~play["playable"].astype(bool)
    play["position"] = play["positions"]
    play["score"] = (weights.get("floor", 0) * play["floor"] + weights.get("median", 0) * play["median"]
                     + weights.get("ceiling", 0) * play["ceiling"] - weights.get("own_penalty", 0) * play["own_pct"])
    play["value"] = play["median"] / (play["salary"] / 1000)
    play["mu_label"] = play["implied_total"].map(lambda v: f"{v:.0f} implied")
    play["mu_color"] = "#5b6770"
    play["mu_text"] = ["Team implied total (league average — no Vegas line yet)" if m else "Team implied total (Vegas)"
                       for m in play["line_missing"].astype(bool)]
    if "mu_label" in pool.columns:                      # defense-vs-position rating wins where the build has one
        rated = pool.loc[play.index, "mu_label"].fillna("").astype(str) != ""
        for c in ("mu_label", "mu_color", "mu_text"):
            play.loc[rated, c] = pool.loc[play.index[rated], c]
    play["slots"] = [list(s) for s in play["slots"]]
    add_injury_fields(play)
    recs = play[BUILDER_FIELDS].round(3).to_dict("records")
    for r in recs:
        r["dk_id"], r["salary"], r["out"] = int(r["dk_id"]), int(r["salary"]), bool(r["out"])
    return recs


def lineup_status(ids, pool: pd.DataFrame) -> dict:
    by = pool.set_index("dk_id")
    picked = [int(i) for i in ids if i is not None]
    gone = [i for i in picked if i not in by.index]
    known = [i for i in picked if i in by.index]
    out = [by.at[i, "name"] for i in known if ui.blocks_export(by.loc[i])]
    used = int(by.loc[known, "salary"].sum()) if known else 0
    dupes = len(set(picked)) != len(picked)
    messages = [f"⚠ {n} is now ruled out — swap him before lock." for n in out]
    messages += ui.pick_warnings(pool, known)
    if gone:
        messages.append("⚠ A player in this lineup is no longer on the slate — swap him.")
    if dupes:
        messages.append("⚠ The same player is in two slots.")
    if used > SALARY_CAP:
        messages.append(f"Over the cap by {ui.money(used - SALARY_CAP)} — export disabled.")
    if len(picked) < N_SLOTS:
        messages.append(f"{N_SLOTS - len(picked)} slot(s) still empty.")
    rule_errors = []
    if len(picked) == N_SLOTS and not gone and not dupes:
        rule_errors = [e for e in validate_lineup(by.loc[picked].reset_index(), list(ROSTER_SLOTS))
                       if not e.startswith("Salary")]
        messages += [f"⚠ {e}." for e in rule_errors]
    valid = len(picked) == N_SLOTS and not gone and not out and not dupes and used <= SALARY_CAP and not rule_errors
    return {"picked": picked, "used": used, "valid": valid, "messages": messages}


def lineup_metric(sd: data.SlateData, ids, key: str) -> float:
    rows = [sd.row_of[int(i)] for i in ids]
    sims = data.sims_for(sd)
    return float(contest_metric(lineup_scores(sims, [rows]), data.field_scores_for(sd),
                                NBA_CONTEST_TYPES[key]["metric"])[0])


def device_backups(sd: data.SlateData, ids, key: str, now=None) -> pd.DataFrame:
    """nbadfs.lineups.injury_backups for any full lineup (dk_ids in ROSTER_SLOTS order), computed on this device.
    After a tip (`now`), started players are never swapped out and no started-game player comes in."""
    from nfldfs.lineups import BACKUP_COLUMNS
    picked = [int(i) for i in ids if i is not None]
    if len(picked) != N_SLOTS or len(set(picked)) != N_SLOTS or any(i not in sd.row_of for i in picked):
        return pd.DataFrame(columns=BACKUP_COLUMNS)
    fixed, exclude = late_constraints(sd, picked, now)
    late = None if fixed is None else (tuple(sorted(fixed.items())), tuple(sorted(exclude)))
    stamp = ("nba", sd.dg, str(sd.meta.get("built_at_utc", "")), key, tuple(picked), late)
    return ui.remembered(stamp, lambda: nba_lineups.injury_backups(
        sd.pool, data.sims_for(sd), data.field_scores_for(sd), picked, NBA_CONTEST_TYPES[key],
        fixed=fixed, exclude=exclude))


def _watch(sd: data.SlateData, ids, key: str, prefix: str, on_apply, published: bool = False, now=None) -> None:
    """🩹 Injury watch for a lineup: the published backups for the published rank-0 lineup before the first tip,
    else on-device ones (which respect started games)."""
    if not ui.has_injury_data(sd.pool):
        return
    started = started_ids(sd, now)
    tagged = ui.tagged_ids(sd.pool, ids)
    bk = None
    if tagged:
        compute = lambda: device_backups(sd, ids, key, now)      # noqa: E731
        bk = ui.pick_backups(sd.backups, key, tagged, compute) if published and not started else compute()
    ui.injury_watch(sd.pool, ids, bk, prefix, on_apply, started_ids=started & {int(i) for i in ids if i is not None})


def _set_mine(new_ids) -> None:
    """Put a lineup into 🛠 My Lineup and mark it as Nathan's (late-swap rebuilds then keep it fixed)."""
    st.session_state.nba_my_ids = list(new_ids)
    st.session_state.nba_my_sent = True


def _to_my_lineup(new_ids, slot, what="Backup") -> None:
    _set_mine(new_ids)
    st.session_state.nba_focus_slot = slot
    st.session_state.nba_focus_token = st.session_state.get("nba_focus_token", 0) + 1
    st.toast(f"{what} copied into 🛠 My Lineup — open that tab.")


def _apply_mine(new_ids, slot) -> None:
    _to_my_lineup(new_ids, slot)
    st.session_state.nba_flash = (True, "Backup applied to 🛠 My Lineup")
    st.rerun()


def _send_rebuilt(new_ids, slot=None) -> None:
    _set_mine(new_ids)
    st.session_state.nba_flash = (True, "Copied into 🛠 My Lineup" if slot is None else "Backup copied into 🛠 My Lineup")
    st.rerun()


def rebuild(sd: data.SlateData, key: str, locks, excludes, n_candidates: int | None = None, now=None, base=None):
    """(dk_ids in slot order, contest metric, ⚠ warnings for locked Out players + the re-pick's note).
    Once a game has tipped (`now`) it is a late-swap re-pick of `base` (the lineup on screen)."""
    warns = nba_lineups.out_lock_warnings(sd.pool, locks)
    if base is not None and started_ids(sd, now):
        res = repick(sd, key, base, now, locks=locks, excludes=excludes, n_candidates=n_candidates)
        return [int(i) for i in res.ids], float(res.metric), warns + [res.message]
    ids, metric = nba_lineups.best_lineup(sd.pool, data.sims_for(sd), sd.field, NBA_CONTEST_TYPES[key],
                                          locks=locks, excludes=excludes,
                                          n_candidates=n_candidates or REBUILD_CANDIDATES)
    return [int(i) for i in ids], metric, warns


def repick(sd: data.SlateData, key: str, base, now, locks=(), excludes=(), n_candidates: int | None = None):
    """late_swap.repick of `base` (dk_ids, slot order) for this contest type."""
    return late_swap.repick(sd.pool, data.sims_for(sd), sd.field, NBA_CONTEST_TYPES[key], [int(i) for i in base],
                            now, locks=locks, excludes=excludes, n_candidates=n_candidates or REBUILD_CANDIDATES)


def _repick_key(dg: int, key: str, mine: bool = False) -> str:
    return f"nba_repick_{dg}_{key}" + ("_mine" if mine else "")


def _stored_repick(sd: data.SlateData, store: str) -> dict | None:
    """A saved re-pick for this slate build, or None (dropped when the build changed or a player left)."""
    rp = st.session_state.get(store)
    if rp and (rp.get("built") != str(sd.meta.get("built_at_utc", ""))
               or any(int(i) not in sd.row_of for i in [*rp["ids"], *rp["before"]])):
        st.session_state.pop(store, None)
        rp = None
    return rp


def _rebuilt_warning(sd: data.SlateData, now) -> None:
    """Warn when the build was made after the slate's first tip: the shown recommendation may not be his entry."""
    if not started_ids(sd, now):
        return
    game = data.rebuilt_after_tip(sd.meta, now)
    if game:
        st.warning(data.REBUILT_WARNING.format(game=game))


def _repick_button(sd: data.SlateData, key: str, base, now, btn_key: str) -> dict | None:
    """The 🔄 Re-pick button (only once a game has tipped); disabled with the all-started note when nothing can
    change. Returns the re-pick to save (dict) when clicked and it worked."""
    if not started_ids(sd, now):
        return None
    done = all_started(sd, now)
    clicked = st.button(REPICK, key=btn_key, disabled=done, help=REPICK_HELP)
    if done:
        st.caption(late_swap.ALL_STARTED)
        return None
    if not clicked:
        return None
    try:
        with st.spinner("Re-picking the open spots…"):
            res = repick(sd, key, base, now)
    except InfeasibleError as e:
        st.error(str(e).replace("$", "\\$"))
        return None
    return {"ids": [int(i) for i in res.ids], "metric": float(res.metric), "kept": [int(i) for i in res.kept],
            "message": res.message, "before": [int(i) for i in base], "built": str(sd.meta.get("built_at_utc", ""))}


def _repick_note(sd: data.SlateData, rp: dict, back_key: str) -> bool:
    """The re-pick's message, In/Out and a "Back to the original" button (True when clicked)."""
    st.info(f"🔄 Re-picked the open games. {rp['message']}".replace("$", "\\$"))
    st.markdown(in_out_text(rp["before"], rp["ids"], sd.pool))
    return st.button("↩ Back to the original", key=back_key)


def on_screen_lineup(sd: data.SlateData, key: str, my_ids=None, sent: bool = False) -> list[int]:
    """The lineup a late-swap rebuild keeps fixed: 🛠 My Lineup when Nathan put a full lineup there (`sent`,
    session nba_my_sent), else the shown recommendation (a saved re-pick, or the published rank-0)."""
    rec = _rec(sd, key).dk_id.astype(int).tolist()
    rp = _stored_repick(sd, _repick_key(sd.dg, key))
    shown = rp["ids"] if rp else rec
    mine = [i for i in (my_ids or []) if i is not None]
    if sent and len(mine) == N_SLOTS and len(set(mine)) == N_SLOTS and all(int(i) in sd.row_of for i in mine):
        return [int(i) for i in mine]
    return shown


def _slotted(sd: data.SlateData, ids) -> pd.DataFrame:
    lu = sd.pool.set_index("dk_id").loc[[int(i) for i in ids]].reset_index()
    lu.insert(0, "slot", list(ROSTER_SLOTS))
    return lu


def _rec(sd, key, rank=0) -> pd.DataFrame:
    return sd.lineups[(sd.lineups.contest_key == key) & (sd.lineups["rank"] == rank)].reset_index(drop=True)


def _phrase(key: str) -> str:
    return ui.metric_phrase(key, NBA_CONTEST_TYPES[key]["group"])


# ── page ────────────────────────────────────────────────────────────────────────────────────────────────

@st.cache_resource(show_spinner=False, max_entries=6)
def _load(nba_dir: str, dg: int, stamp: tuple) -> data.SlateData:
    return data.load_slate(Path(nba_dir), dg)


TITLE = "<h1 style='text-align:center'>NBA DFS Lineups</h1>"


def _sidebar(hosted: bool) -> None:
    with st.sidebar:
        st.markdown("### 🏀 NBA DFS")
        if hosted:
            st.caption("Hosted copy — the Mac builds NBA lineups at 2:00 PM and 6:30 PM ET and publishes them here.")


def _refresh_button(hosted: bool) -> None:
    """Mac: ⟳ Refresh NBA now. Hosted: 🔄 Get latest (reloads what the Mac published)."""
    if hosted:
        if st.button("🔄 Get latest", width="stretch", key="nba_get_latest",
                     help="Loads the newest NBA lineups your Mac has published."):
            st.session_state.nba_get_latest_pending = True
            st.cache_resource.clear()
            st.rerun()
    elif st.button("⟳ Refresh NBA now", width="stretch", key="nba_refresh",
                   help="Re-fetch today's DraftKings slates, injuries and lines, then rebuild (about a minute)"):
        with st.spinner("Refreshing NBA — about a minute…"):
            st.session_state.nba_flash = actions.stage_flash("nba", actions.run_stage("nba"))
        st.cache_resource.clear()
        st.rerun()


def _failed_run(run_status: dict) -> None:
    failed = [s for s in run_status.get("steps", []) if s.get("ok") is False]
    if failed:
        st.error(f"⚠ The last NBA run failed at **{ui.step_label(failed[0].get('name', 'a step'))}**: "
                 f"{failed[0].get('message', '')}")


def render() -> None:
    hosted = app_data.is_hosted()
    nba_dir = data.published_dir()
    slates = data.load_slates(nba_dir)
    run_status = data.load_run_status(nba_dir)
    _sidebar(hosted)

    # Display order: title → messages → refresh row → slate + contest type row (filled in once the slate loads).
    st.markdown(TITLE, unsafe_allow_html=True)
    messages = st.container()
    flash = st.session_state.pop("nba_flash", None)
    if flash:
        (messages.error if not flash[0] else messages.warning if "WARNING" in flash[1] else messages.success)(flash[1])
        if len(flash) > 2 and flash[2]:
            messages.code(flash[2])
    head = st.columns([5, 2, 4], vertical_alignment="center")
    with head[1]:
        _refresh_button(hosted)
    with head[2]:
        ui.refresh_status(run_status, hosted=hosted)
    now = data.now_et()
    published = [s for s in (slates or []) if s.get("published")]
    if not published:
        head[0].markdown(f"Next automatic build: {ui.format_refresh(next_build(now))}")
        if slates == []:
            st.info("No NBA slate today — DraftKings has no NBA Classic contests. Check back on the next game day.")
        else:
            st.warning("No NBA lineups built yet" + (NOT_BUILT_HOSTED if hosted
                                                     else " — click ⟳ Refresh NBA now at the top."))
        _failed_run(run_status)
        st.subheader("📒 My Results")                   # results stay viewable on off days and before a build
        _results(hosted, now)
        return

    pick = st.columns([3, 3, 1])
    labels = [data.slate_label(s) for s in published]
    with pick[0]:
        choice = st.selectbox("Slate", labels,
                              index=data.default_slate(published, now, data.slate_tips(nba_dir, published)),
                              key="nba_slate")
        unbuilt = [data.slate_label(s) for s in (slates or []) if not s.get("published")]
        if unbuilt:
            st.caption("Not built yet: " + " · ".join(unbuilt))
    ctl = {c["label"]: k for k, c in NBA_CONTEST_TYPES.items()}
    label = pick[1].selectbox("Classic contest type", list(ctl), index=list(ctl.values()).index("single_entry"),
                              key="nba_contest_label")
    key = ctl[label]
    st.session_state.nba_contest_key = key
    with pick[2].popover("ℹ️ Key", width="stretch"):
        st.markdown(KEY_MARKDOWN)

    slate = published[labels.index(choice)]
    dg = int(slate["draft_group_id"])
    st.session_state.nba_dg = dg
    sd = _load(str(nba_dir), dg, data.slate_stamp(nba_dir, dg))

    built = sd.meta.get("built_at_utc")
    refreshed = ui.to_eastern(built)
    if st.session_state.pop("nba_get_latest_pending", False):
        messages.success("Up to date — NBA lineups last refreshed "
                         + (ui.format_refresh(refreshed) if refreshed else "(time unknown)"))
    text, color = ui.updated_text(app_data.minutes_since(built))
    when = f"**Last refreshed: {ui.format_refresh(refreshed)}**" if refreshed else "**Last refreshed: unknown**"
    head[0].markdown(f"{when} · :{color}[{text.removeprefix('Updated ')}] · next automatic build: "
                     f"{ui.format_refresh(next_build(now))}")

    _games_list(sd.meta, now)
    stale = data.stale_warning(sd.meta, now)
    if stale:
        st.warning(f"{stale} {STALE_HINT_HOSTED if hosted else STALE_HINT_LOCAL}")
    start = ui.to_eastern(slate.get("start"))
    if start is not None and start.date() < now.date():
        st.warning(f"These are {start:%a %b} {start.day}'s slates — today's haven't been built yet.")
    if hosted:
        st.info("📱 This is the hosted copy — view lineups, build variations and download CSVs. Refreshing happens "
                "on your Mac and publishes here automatically.")
    _failed_run(run_status)

    if st.session_state.get("nba_my_dg") != dg:          # a new slate (or a new day): start My Lineup over
        st.session_state.nba_my_ids = _rec(sd, key).dk_id.astype(int).tolist()
        st.session_state.nba_my_dg = dg
        st.session_state.nba_my_sent = False
        st.session_state.pop("nba_rebuilt", None)
        st.session_state.pop("nba_focus_slot", None)
        for k in [k for k in st.session_state if str(k).startswith("nba_repick_") and str(k).split("_")[2].isdigit()]:
            del st.session_state[k]                       # re-picks belong to the slate they were made on

    with st.sidebar:
        st.caption(f"{slate.get('name', '')}: {_n_games(sd.meta)} games · {sd.meta.get('n_sims', 0):,} sims · "
                   f"name match {sd.meta.get('stats_match_rate', 0):.0%} · "
                   f"Odds API left: {sd.meta.get('odds_remaining', '?')}")

    tabs = st.tabs(["⭐ Recommended", "🛠 My Lineup", "🔁 Tweak & Rebuild", "📒 My Results"])
    with tabs[0]:
        _recommended(sd, key, now)
    with tabs[1]:
        _my_lineup(sd, key, label, now)
    with tabs[2]:
        _tweak(sd, key, label, now)
    with tabs[3]:
        _results(hosted, now)


RESULTS_EMPTY = ("No NBA entries yet. Download your DraftKings entry history (any sport) and your NBA contests "
                 "appear here. For lineup detail, also download a contest's standings.")


def results_profile(contests: pd.DataFrame, entries_path: Path, now) -> view_results.ResultsProfile:
    return view_results.ResultsProfile(
        types=NBA_CONTEST_TYPES, season_of=data.nba_season, current_season=data.nba_season(now.date()),
        key_prefix="nba_", empty_text=RESULTS_EMPTY, entries_path=entries_path,
        slate_of=lambda e: data.slate_names(e, contests))


def _results(hosted: bool, now) -> None:
    hist = data.history_dir()
    r = data.load_results(hist)
    view_results.render_frames(r.entries, r.player_days, hosted,
                               results_profile(r.contests, hist / "entries.parquet", now))


STALE_HINT_LOCAL = "Click ⟳ Refresh NBA now at the top."
STALE_HINT_HOSTED = "Tap 🔄 Get latest — the Mac rebuilds at 2:00 and 6:30 PM."


def _n_games(meta: dict):
    games = meta.get("games")
    return meta.get("n_games", len(games) if isinstance(games, list) else games if games is not None else "?")


def _games_list(meta: dict, now) -> None:
    """Compact tip · away @ home · total · spread lines; started games at 40% opacity with "started"."""
    table = data.games_table(meta, now)
    if table.empty:
        return
    lines = []
    for r in table.itertuples(index=False):
        text = f"{r.Tip} · {r.Game} · {r.Total} · {r.Spread}"
        lines.append(f'<span style="opacity:0.4">{text} · started</span>' if r.started else text)
    st.markdown('<div style="font-size:0.85em;line-height:1.5"><b>Games</b><br>' + "<br>".join(lines) + "</div>",
                unsafe_allow_html=True)


def _metrics(cols, total, median, ceiling):
    cols[0].metric("Salary used", ui.money(total),
                   f"{ui.money(SALARY_CAP - total)} left" if total <= SALARY_CAP
                   else f"-{ui.money(total - SALARY_CAP)} over", delta_color="off")
    cols[1].metric("Projected median", f"{median:.1f}")
    cols[2].metric("Ceiling (p85 sum)", f"{ceiling:.1f}")


SIMS_DIFFER = ("Simulations on this device differ slightly from the Mac's build; percentages may differ a little.")


def _sims_note(sd: data.SlateData) -> None:
    if data.sims_mismatch(sd):
        st.caption(SIMS_DIFFER)


def _record_args(sd: data.SlateData, ids, kind: str) -> dict:
    """Mac only: remember this download (so results can label it); the hosted copy records nothing."""
    if app_data.is_hosted():
        return {}
    return {"on_click": actions.record_my_build,
            "args": (list(ids), sd.meta.get("slate_date") or str(sd.meta.get("start", ""))[:10], nba_config.PROCESSED_NBA / "my_builds.parquet"),
            "kwargs": {"draft_group_id": sd.dg, "kind": kind}}


def _recommended(sd: data.SlateData, key: str, now=None) -> None:
    rec = _rec(sd, key)
    if rec.empty:
        st.info("No lineup was built for this contest type.")
        return
    started = started_ids(sd, now)
    store = _repick_key(sd.dg, key)
    rp = _stored_repick(sd, store)
    shown = rec if rp is None else _slotted(sd, rp["ids"])        # a re-pick replaces the shown recommendation
    ids = shown.dk_id.astype(int).tolist()
    m = st.columns(4)
    _metrics(m, int(shown.salary.sum()), shown["median"].sum(), shown["ceiling"].sum())
    metric = float(rec.metric.iloc[0]) if rp is None else rp["metric"]
    m[3].metric(f"{_phrase(key)} in", f"{metric:.0%} of sims", help=SIMS_HELP)
    st.dataframe(lineup_table(mark_started(shown, started)), hide_index=True, width="stretch")
    hover = ui.hover_names_html(mark_started(shown, started))
    if hover:
        st.markdown(hover, unsafe_allow_html=True)
    st.caption(f"{shown.game.nunique()} games · teams: {', '.join(sorted(shown.team.unique()))}"
               + (" · ⏱ = game started" if started & set(ids) else ""))
    if rp is not None and _repick_note(sd, rp, f"nba_repick_back_{key}"):
        st.session_state.pop(store, None)
        st.rerun()
    _rebuilt_warning(sd, now)
    new = _repick_button(sd, key, ids, now, f"nba_repick_btn_{key}")
    if new is not None:
        new["before"] = rp["before"] if rp is not None else new["before"]     # In/Out and Back: vs the original
        st.session_state[store] = new
        st.rerun()
    _watch(sd, ids, key, f"nba_rec_{key}", _to_my_lineup, published=rp is None, now=now)
    st.download_button("⬇ Download for DraftKings", upload_csv_text([ids]), file_name=f"dk_nba_classic_{key}.csv",
                       mime="text/csv", key=f"nba_dl_{key}",
                       **(_record_args(sd, ids, "repick") if rp is not None else {}))

    with st.expander("Alternates (#2 and #3)"):
        for r in (1, 2):
            alt = _rec(sd, key, r)
            if alt.empty:
                continue
            st.markdown(f"**#{r + 1}** — {ui.money(alt.salary.sum()).replace('$', chr(92) + '$')} · "
                        f"{_phrase(key).lower()} in {float(alt.metric.iloc[0]):.0%} of sims")
            st.dataframe(lineup_table(mark_started(alt, started)), hide_index=True, width="stretch")
            hover = ui.hover_names_html(mark_started(alt, started))
            if hover:
                st.markdown(hover, unsafe_allow_html=True)
            # alternates are recommended lineups too: their backups are computed on this device
            _watch(sd, alt.dk_id.astype(int).tolist(), key, f"nba_alt_{key}_{r}", _to_my_lineup, now=now)

    st.subheader("🔄 One-player swaps (stay under the cap)")
    st.caption(f"The number is how the {_phrase(key).lower()} share moves, in percentage points. A ▼ swap scores "
               "worse in the sims — use it only if you want that player (a hunch, or a lower-owned look).")
    sw = sd.swaps[sd.swaps.contest_key == key]
    if rp is not None:
        st.caption(SWAPS_HIDDEN)
        sw = sw.iloc[0:0]
    elif sw.empty:
        st.caption("No cap-safe swaps for this lineup.")
    by = sd.pool.set_index("dk_id")
    for i, s in enumerate(sw.itertuples(index=False)):
        if int(s.out_id) not in ids or int(s.in_id) not in by.index or {int(s.out_id), int(s.in_id)} & started:
            continue                                              # after a tip: no swaps touching started games
        o, n = by.loc[int(s.out_id)], by.loc[int(s.in_id)]
        c = st.columns([7, 1], vertical_alignment="center")
        c[0].markdown(swap_text(o, n, s.delta), unsafe_allow_html=True)
        if c[1].button("Apply", key=f"nba_apply_{key}_{i}"):
            new = list(ids)
            slot = new.index(int(s.out_id))
            new[slot] = int(s.in_id)
            _to_my_lineup(new, slot, what="Swap")


def _my_lineup(sd: data.SlateData, key: str, label: str, now=None) -> None:
    contest = NBA_CONTEST_TYPES[key]
    keys = list(NBA_CONTEST_TYPES)
    labels = [NBA_CONTEST_TYPES[k]["label"] for k in keys]
    t = st.columns([3, 1, 4], vertical_alignment="bottom")
    start = t[0].selectbox("Start from", ["Blank lineup"] + labels, index=1 + keys.index(key), key="nba_builder_start")
    if t[1].button("Load", width="stretch", key="nba_builder_load"):
        _set_mine([None] * N_SLOTS if start == "Blank lineup"
                  else _rec(sd, keys[labels.index(start)]).dk_id.astype(int).tolist())
        st.session_state.pop("nba_focus_slot", None)
        st.rerun()

    ids = list(st.session_state.get("nba_my_ids") or [None] * N_SLOTS)
    started = started_ids(sd, now)
    status = lineup_status(ids, sd.pool)
    by = sd.pool.set_index("dk_id")
    known = [i for i in status["picked"] if i in by.index]
    m = st.columns(4)
    _metrics(m, status["used"], by.loc[known, "median"].sum(), by.loc[known, "ceiling"].sum())
    if status["valid"]:
        _sims_note(sd)
        rec = _rec(sd, key)
        m[3].metric(f"{_phrase(key)} in", f"{lineup_metric(sd, status['picked'], key):.0%} of sims",
                    f"recommended: {float(rec.metric.iloc[0]):.0%}" if not rec.empty else None,
                    delta_color="off", help=SIMS_HELP)
    for msg in status["messages"]:
        (st.error if msg.startswith("⚠") or msg.startswith("Over the cap") else st.info)(msg)
    st.caption(f"“Recommended” ranking = best fit for **{label}**. Click a slot then a player (or a player then a "
               "slot), or drag a player onto a slot. G = PG/SG, F = SF/PF, UTIL = anyone. Gray = not eligible.")

    value = None
    if os.environ.get("NFLDFS_NO_COMPONENT") == "1":
        st.info("Interactive builder is off in test mode.")
    else:
        from nfldfs_app.builder_component import lineup_builder
        res = lineup_builder(key="nba_builder", on_lineup_change=lambda: None, data={
            "pool": builder_records(sd.pool, contest["weights"], ids, started), "lineup": ids, "slots": list(ROSTER_SLOTS),
            "slot_elig": SLOT_ELIG, "ns": "nba", "cap": SALARY_CAP,
            "focus_slot": st.session_state.get("nba_focus_slot"),
            "focus_token": st.session_state.get("nba_focus_token")})
        value = getattr(res, "lineup", None)
    new, st.session_state.nba_lb_seen = apply_builder_value(value, st.session_state.get("nba_lb_seen"), ids)
    if new is not None:
        _set_mine(new)
        st.rerun()

    if status["valid"]:
        _my_repick(sd, key, ids, now)
        _watch(sd, ids, key, "nba_mine", _apply_mine, now=now)

    csv = upload_csv_text([status["picked"]]) if status["valid"] else ""
    st.download_button("⬇ Download My Lineup for DraftKings", csv, file_name="dk_nba_classic_my_lineup.csv",
                       mime="text/csv", disabled=not status["valid"], key="nba_dl_mine",
                       **(_record_args(sd, status["picked"], "my_lineup") if status["valid"] else {}))


def _my_repick(sd: data.SlateData, key: str, ids, now) -> None:
    """🔄 Re-pick for Nathan's own lineup: the result replaces 🛠 My Lineup; "Back" restores his lineup."""
    store = _repick_key(sd.dg, key, mine=True)
    rp = _stored_repick(sd, store)
    if rp is not None and rp["ids"] != [int(i) for i in ids]:      # he changed the lineup since: forget it
        st.session_state.pop(store, None)
        rp = None
    if started_ids(sd, now) & {int(i) for i in ids}:
        st.caption("⏱ = his game has started; a re-pick keeps him in his slot.")
    if rp is not None and _repick_note(sd, rp, f"nba_repick_back_mine_{key}"):
        st.session_state.nba_my_ids = list(rp["before"])
        st.session_state.pop(store, None)
        st.rerun()
    new = _repick_button(sd, key, ids, now, f"nba_repick_btn_mine_{key}")
    if new is not None:
        new["before"] = rp["before"] if rp is not None else new["before"]     # Back restores his own lineup
        st.session_state[store] = new
        _set_mine(new["ids"])
        st.session_state.pop("nba_focus_slot", None)
        st.rerun()


def _tweak(sd: data.SlateData, key: str, label: str, now=None) -> None:
    st.caption(f"Don't like someone in the recommended {label} lineup (an injury, a hunch)? Exclude that player, or "
               "lock in a player you want, then rebuild. The app re-picks the other spots around your choices.")
    started = started_ids(sd, now)
    if started:
        st.caption("⏱ = game started. Those players can only be locked in; the rebuild keeps the started players "
                   "of the lineup on screen in their slots and re-picks the rest.")
        if not st.session_state.get("nba_my_sent"):
            _rebuilt_warning(sd, now)
    pool = sd.pool.sort_values("salary", ascending=False, kind="stable")
    # options are dk_ids (labels via format_func) so a selection survives its label gaining ⏱ at tip-off
    name_of = {int(r["dk_id"]): player_label(r, started=started) for _, r in pool.iterrows()}
    playable = dict(zip(sd.pool["dk_id"].astype(int), sd.pool["playable"].astype(bool)))
    play_ids = [i for i in name_of if playable.get(i, False) and i not in started]
    c = st.columns(2)
    locks = [int(i) for i in c[0].multiselect("🔒 Lock players (must be in the lineup)", list(name_of),
                                              format_func=name_of.get, key="nba_locks")]
    excl = [int(i) for i in c[1].multiselect("✖ Exclude players", play_ids, format_func=name_of.get,
                                             key="nba_excludes")]
    if st.button(f"🔁 Rebuild {label} lineup with my choices", disabled=not (locks or excl), key="nba_rebuild"):
        try:
            with st.spinner("Building…"):
                base = (on_screen_lineup(sd, key, st.session_state.get("nba_my_ids"),
                                         bool(st.session_state.get("nba_my_sent"))) if started else None)
                ids, metric, warns = rebuild(sd, key, locks, excl, now=now, base=base)
            st.session_state.nba_rebuilt = {"dg": sd.dg, "key": key, "ids": ids, "metric": metric, "warnings": warns}
        except InfeasibleError as e:
            st.error(str(e).replace("$", "\\$"))
    rb = st.session_state.get("nba_rebuilt")
    if rb and (rb.get("dg") != sd.dg or any(int(i) not in sd.row_of for i in rb["ids"])):
        st.session_state.pop("nba_rebuilt", None)
        rb = None
    if rb and rb["key"] == key:
        for w in rb.get("warnings", []):
            (st.warning if w.startswith("⚠") else st.info)(w.replace("$", "\\$"))
        st.markdown(f"**Rebuilt lineup** — {_phrase(key).lower()} in {rb['metric']:.0%} of sims")
        st.dataframe(lineup_table(mark_started(_slotted(sd, rb["ids"]), started)), hide_index=True, width="stretch")
        _watch(sd, rb["ids"], key, "nba_rebuilt", _send_rebuilt, now=now)
        if st.button("Send to 🛠 My Lineup", key="nba_send"):
            _send_rebuilt(rb["ids"])

    st.subheader("All players")
    f = st.columns(3)
    pos = f[0].multiselect("Position", POSITIONS, default=POSITIONS, key="nba_pool_pos")
    tiers = f[1].multiselect("Ownership tier", list(ui.TIER_ICON), default=list(ui.TIER_ICON), key="nba_pool_tiers")
    sort = f[2].selectbox("Sort by", list(SORTS), key="nba_pool_sort")
    hurt = ui.has_injury_data(sd.pool) and st.checkbox(INJURED_ONLY, key="nba_pool_injured")
    st.dataframe(pool_table(pool_view(sd.pool, pos, tiers, sort, hurt)), hide_index=True, width="stretch", height=480)
