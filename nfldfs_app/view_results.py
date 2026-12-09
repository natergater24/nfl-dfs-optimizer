"""📒 My Results tab: season totals, filters, player history and the entry log (read-only on the phone)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd
import streamlit as st

from nfldfs import entries as ent
from nfldfs import player_history as ph
from nfldfs.config import CONTEST_TYPES, season_for
from nfldfs_app import actions, ui

POS_ORDER = ("QB", "RB", "WR", "TE", "DST")
SOURCES = ("All lineups", "App lineups", "My builds")
ALL_SLATES = "All slates"


def season_of(slate_date) -> str:
    """NFL season of a slate date (weeks 17-18 in January belong to the previous year's season)."""
    try:
        return str(season_for(dt.date.fromisoformat(str(slate_date)[:10])))
    except ValueError:
        return str(slate_date)[:4]


@dataclass(frozen=True)
class ResultsProfile:
    """What differs between sports on the My Results screen. Widget keys are `key_prefix + <NFL key>`;
    `entries_path` None means the NFL entries file (actions' default); `slate_of` None hides the slate filter."""
    types: dict
    season_of: Callable[[str], str]
    current_season: str
    key_prefix: str
    empty_text: str
    entries_path: Path | None
    slate_of: Callable[[pd.DataFrame], pd.Series] | None = None


def nfl_profile() -> ResultsProfile:
    return ResultsProfile(
        types=CONTEST_TYPES, season_of=season_of, current_season=str(season_for(dt.date.today())), key_prefix="",
        empty_text="No entries yet. After a contest ends, export its standings from DraftKings (📥 in the sidebar) "
                   "and your entries appear here.",
        entries_path=None)


NFL_PROFILE = nfl_profile()


def filter_entries(e: pd.DataFrame, season: str, type_key: str, source: str, season_fn=season_of) -> pd.DataFrame:
    out = e[e["slate_date"].map(season_fn) == str(season)]
    if type_key != "all":
        out = out[out["contest_type"] == type_key]
    if source == "App lineups":
        out = out[out["lineup_source"].str.startswith(("Recommended", "Alternate", "Late-swap re-pick"))]
    elif source == "My builds":
        out = out[out["lineup_source"] == "My Lineup build"]
    return out


def _pct(v) -> str:
    return "—" if v is None else f"{v:.0%}"


def _md(text: str) -> str:
    """Escape $ so Streamlit doesn't render money as LaTeX."""
    return text.replace("$", "\\$")


def _place_text(place, field_size) -> str:
    if pd.isna(place):
        return ""
    if pd.isna(field_size):
        return f" · place {int(place):,}"
    return f" · {int(place):,} of {int(field_size):,}"


def _totals(e: pd.DataFrame, types: dict | None = None) -> None:
    s = ent.summary(e)
    c = st.columns(4)
    c[0].metric("Entries", s["entries"])
    c[1].metric("Cashed", f"{s['cashed']} ({_pct(s['cash_rate'])})")
    c[2].metric("Profit", ui.signed_money(s["profit"]),
                f"ROI {s['roi']:+.0%}" if s["roi"] is not None else None, delta_color="normal")
    c[3].metric("Avg score vs projected",
                "—" if s["avg_points"] is None else f"{s['avg_points']:.1f}",
                None if s["avg_vs_projected"] is None else f"{s['avg_vs_projected']:+.1f}")
    st.caption(_md(f"Fees {ui.money(s['fees'])} · Winnings {ui.money(s['winnings'])}"
                   + (f" · 💲 {s['waiting']} waiting on winnings" if s["waiting"] else "")))
    for t in ent.summary_by_type(e, types):
        n = t["entries"]
        st.caption(_md(f"**{t['label']}**: {n} {'entry' if n == 1 else 'entries'} · {t['cashed']} cashed · "
                       f"{ui.signed_money(t['profit'])}"))


def _add_form(profile: ResultsProfile | None = None) -> None:
    profile = profile or NFL_PROFILE
    with st.expander("➕ Add entry by hand"):
        with st.form(f"{profile.key_prefix}add_entry_form", clear_on_submit=True):
            day = st.date_input("Slate date", value=dt.date.today())
            name = st.text_input("Contest name")
            keys = list(profile.types)
            ctype = st.selectbox("Classic contest type", keys, format_func=lambda k: ent.type_label(k, profile.types))
            fee = st.number_input("Entry fee ($)", min_value=0.0, step=1.0)
            won = st.number_input("Winnings ($)", min_value=0.0, step=1.0)
            if st.form_submit_button("Save entry"):
                st.session_state[f"{profile.key_prefix}flash"] = actions.add_entry(
                    **_path_kw(profile), slate_date=str(day), contest_name=name, contest_type=ctype,
                    entry_fee=float(fee), winnings=float(won))
                st.rerun()


def _player_history(pw: pd.DataFrame, e: pd.DataFrame, key_prefix: str = "") -> None:
    st.subheader("Player history")
    if pw.empty:
        st.caption("Player history starts with the first slate this app builds after this update.")
        return
    names = sorted(pw["name"].unique())
    c = st.columns([3, 2])
    name = c[0].selectbox("Player", ["—"] + names, key=f"{key_prefix}ph_player")
    scope = c[1].radio("Show", ["Every slate the app projected", "Only my entries"], key=f"{key_prefix}ph_scope",
                       horizontal=True)
    if name == "—":
        st.caption("Pick a player to see projected vs. actual points, ownership and your results with him.")
        return
    summary, table = ph.search(pw, e, name, mine_only=scope == "Only my entries")
    m = st.columns(3)
    m[0].metric("Slates projected", summary["slates"])
    avg_p, avg_a = summary["avg_projected"], summary["avg_actual"]
    m[1].metric("Avg projected → actual", "—" if avg_p is None else
                f"{avg_p:.1f} → {'—' if avg_a is None else f'{avg_a:.1f}'}")
    m[2].metric("In my lineups", summary["times_played"])
    if table.empty:
        st.caption(f"You haven't played {name} yet.")
    else:
        st.dataframe(ui.styled_player_history(table), hide_index=True, width="stretch")


def _box_score(row, pw: pd.DataFrame) -> None:
    ids = [int(x) for x in str(row["players"]).split(",") if x]
    week = pw[(pw["slate_date"] == row["slate_date"]) & pw["dk_id"].isin(ids)].drop_duplicates("dk_id")
    if week.empty:
        st.caption("Player details appear once this slate's history is available.")
        return
    week = week.assign(_o=week["position"].map({p: i for i, p in enumerate(POS_ORDER)}).fillna(len(POS_ORDER)))
    week = week.sort_values(["_o", "salary"], ascending=[True, False])
    t = pd.DataFrame({"Pos": week["position"], "Player": week["name"], "Team": week["team"],
                      "Salary": week["salary"], "Projected": week["median"], "Actual": week["actual_pts"],
                      "+/−": week["actual_pts"] - week["median"], "Own est.": week["own_pct"],
                      "Own actual": week["actual_own"]})
    num = ["Salary", "Projected", "Actual", "+/−", "Own est.", "Own actual"]
    t[num] = t[num].apply(pd.to_numeric, errors="coerce").astype(float)
    st.dataframe(ui.display_numbers(t, ui.HISTORY_FORMATS), hide_index=True, width="stretch")


def _entry(row, pw: pd.DataFrame, hosted: bool, profile: ResultsProfile | None = None) -> None:
    profile = profile or NFL_PROFILE
    types, kp = profile.types, profile.key_prefix
    won, fee = row["winnings"], row["entry_fee"]
    icon = "💲" if pd.isna(won) else ("✅" if won > 0 else "✗")
    name = row["contest_name"] or f"Contest {row['contest_id'] or ''}".strip()
    label = ent.type_label(row["contest_type"], types)
    with st.expander(_md(f"{icon} {row['slate_date']} · {name} · Classic · {label}")):
        money = ("Fee " + (ui.money(fee) if not pd.isna(fee) else "—") + " → "
                 + ("winnings not entered yet" if pd.isna(won) else f"Won {ui.money(won)} "
                    f"({ui.signed_money(won - (0 if pd.isna(fee) else fee))})"))
        place = _place_text(row["place"], row["field_size"])
        score = ("" if pd.isna(row["points"]) else f" · Actual {row['points']:.1f}"
                 + ("" if pd.isna(row["projected"]) else
                    f" vs projected {row['projected']:.1f} ({row['points'] - row['projected']:+.1f})"))
        st.markdown(_md(money + place + score))
        st.caption(f"Lineup: {row['lineup_source']}")
        _box_score(row, pw)
        if hosted:
            st.caption("Edit on your Mac.")
            return
        eid, cur_type = row["entry_id"], row["contest_type"]
        c = st.columns(4)
        new_fee = c[0].number_input("Entry fee ($)", min_value=0.0, step=1.0, key=f"{kp}fee_{eid}",
                                    value=None if pd.isna(fee) else float(fee))
        new_won = c[1].number_input("Winnings ($)", min_value=0.0, step=1.0, key=f"{kp}win_{eid}",
                                    value=None if pd.isna(won) else float(won))
        keys = [""] + list(types) + ([cur_type] if cur_type and cur_type not in types else [])
        new_type = c[2].selectbox("Contest type", keys, format_func=lambda k: ent.type_label(k, types),
                                  key=f"{kp}type_{eid}",
                                  index=keys.index(cur_type))
        c[3].write("")
        if c[3].button("Save", key=f"{kp}save_{eid}"):
            changed = _changed(fee, won, cur_type, new_fee, new_won, new_type)
            st.session_state[f"{kp}flash"] = (actions.save_entry_edit(eid, **_path_kw(profile), **changed)
                                               if changed else (True, "Nothing changed."))
            st.rerun()


def _changed(fee, won, cur_type, new_fee, new_won, new_type) -> dict:
    """Only the fields the user actually changed, so untouched blanks stay blank (and aren't marked typed)."""
    out = {}
    for k, old, new in (("entry_fee", fee, new_fee), ("winnings", won, new_won)):
        if new is not None and (pd.isna(old) or float(new) != float(old)):
            out[k] = float(new)
    if new_type != cur_type:
        out["contest_type"] = new_type
    return out


def _path_kw(profile: ResultsProfile) -> dict:
    """The entries file for actions; nothing for NFL so its calls stay exactly as before."""
    return {} if profile.entries_path is None else {"path": profile.entries_path}


def _filter(e: pd.DataFrame, profile: ResultsProfile, season, type_key, source, slate, slates) -> pd.DataFrame:
    out = filter_entries(e, season, type_key, source, profile.season_of)
    if slates is not None and slate != ALL_SLATES:
        out = out[slates.loc[out.index] == slate]
    return out


def render(d, hosted: bool, profile: ResultsProfile = NFL_PROFILE) -> None:
    if profile is NFL_PROFILE:
        profile = nfl_profile()                 # today's season, not the one when the app started
    render_frames(d.entries, d.player_weeks, hosted, profile)


def render_frames(e: pd.DataFrame, pw: pd.DataFrame, hosted: bool, profile: ResultsProfile | None = None) -> None:
    """The My Results screen from entry and player-history frames; no profile = NFL with today's season."""
    _render(e, pw, hosted, profile if profile is not None else nfl_profile())


def _render(e: pd.DataFrame, pw: pd.DataFrame, hosted: bool, profile: ResultsProfile) -> None:
    kp, ss = profile.key_prefix, st.session_state
    seasons = sorted({profile.season_of(s) for s in e["slate_date"]} | {profile.current_season}, reverse=True)
    if e.empty:
        st.info(profile.empty_text + ("" if hosted else " You can also add one by hand below."))
    slates = profile.slate_of(e) if profile.slate_of is not None and len(e) else None
    slate_options = [ALL_SLATES] + (sorted(set(slates)) if slates is not None else [])
    if profile.slate_of is not None and ss.get(f"{kp}res_slate", ALL_SLATES) not in slate_options:
        ss[f"{kp}res_slate"] = ALL_SLATES                   # a slate that's gone from the files since the last run
    season = ss.get(f"{kp}res_season", seasons[0])
    _totals(_filter(e, profile, season, ss.get(f"{kp}res_type", "all"), ss.get(f"{kp}res_source", SOURCES[0]),
                    ss.get(f"{kp}res_slate", ALL_SLATES), slates) if len(e) else e, profile.types)
    widths = [1, 2, 2, 2] if profile.slate_of is None else [1, 2, 2, 2, 2]
    c = st.columns(widths, vertical_alignment="bottom")
    season = c[0].selectbox("Season", seasons, key=f"{kp}res_season")
    type_keys = ["all"] + list(profile.types)
    type_key = c[1].selectbox("Contest type", type_keys, key=f"{kp}res_type",
                              format_func=lambda k: "All types" if k == "all" else ent.type_label(k, profile.types))
    slate, rest = ALL_SLATES, c[2:]
    if profile.slate_of is not None:
        slate = c[2].selectbox("Slate", slate_options, key=f"{kp}res_slate")
        rest = c[3:]
    source = rest[0].selectbox("Lineup source", SOURCES, key=f"{kp}res_source")
    if not hosted:
        with rest[1]:
            _add_form(profile)
    _player_history(pw, e, kp)
    st.subheader("Entries")
    shown = _filter(e, profile, season, type_key, source, slate, slates) if len(e) else e
    if len(e) and shown.empty:
        st.caption("No entries match these filters.")
    for _, row in shown.sort_values(["slate_date", "place"], ascending=[False, True]).iterrows():
        _entry(row, pw, hosted, profile)
