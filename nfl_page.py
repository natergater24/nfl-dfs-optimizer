"""🏈 NFL page of the DFS app (app.py routes here). Runs locally (full features) and on Streamlit Community Cloud."""
import datetime as dt
from pathlib import Path

import streamlit as st

from nfldfs.config import CONTEST_TYPES, GAME_STYLE, SALARY_CAP, SLATE_NAME
from nfldfs.sim_eval import lineup_scores
from nfldfs_app import actions, data, ui, view_builder, view_pool, view_recommended, view_results, view_sidebar

@st.cache_resource(show_spinner=False, max_entries=4)
def _load(pub: str, root: str, stamp: tuple):
    d = data.load(Path(pub), Path(root))
    return d, lineup_scores(d.sims, d.field)


def _slate_label(name: str, start, games) -> str:
    try:
        s = dt.datetime.fromisoformat(str(start)[:19])
        when = f"{s:%a %b} {s.day} {s.strftime('%I:%M %p').lstrip('0')}"
    except ValueError:
        when = "time unknown"
    return f"{name} · {when} · {games} games"


KEEP_ON_SLATE_CHANGE = ("contest_label", "nfl_slate", "nfl_slate_seen", "flash", "get_latest_pending")
TITLE = "<h1 style='text-align:center'>NFL DFS Lineups</h1>"

root = data.published_dir()
pub = root
hosted = data.is_hosted()
if data.missing_files(root):
    st.markdown(TITLE, unsafe_allow_html=True)
    st.warning("No lineups built yet. On your Mac run `./py run_pipeline.py --stage thursday`"
               + (" — this page updates automatically once it publishes." if hosted else "."))
    st.stop()

# Display order: title → messages → refresh row → slate + contest type row. The slate must be chosen before the
# data loads (it picks the folder), so the rows are laid out first and the data-dependent parts filled in after.
st.markdown(TITLE, unsafe_allow_html=True)
messages = st.container()
head = st.columns([5, 2, 4], vertical_alignment="center")
pick = st.columns([3, 3, 1])

others = data.other_slates(root)
if others:   # the Sunday main slate is the default; other DraftKings slates (Thanksgiving, Sun-Mon …) one click away
    main_meta = data._json(root / "build_meta.json")
    labels_by_id = {"main": _slate_label("Sunday main", main_meta.get("start"), main_meta.get("game_count", "?"))}
    labels_by_id.update({str(s["draft_group_id"]): _slate_label(s.get("name", "Slate"), s.get("start"),
                                                                s.get("game_count", "?")) for s in others})
    opts = list(labels_by_id)
    keep = st.session_state.get("nfl_slate_seen", "main")      # survives a trip to the NBA page and back
    choice = pick[0].selectbox("Slate", opts, format_func=labels_by_id.get,
                               index=opts.index(keep) if keep in opts else 0, key="nfl_slate")
    if st.session_state.get("nfl_slate_seen", "main") != choice:     # new slate: start every tab over
        for k in list(st.session_state):
            if k not in KEEP_ON_SLATE_CHANGE and not str(k).startswith("nba"):
                del st.session_state[k]
        st.session_state.nfl_slate_seen = choice
    if choice != "main":
        pub = data.other_slate_dir(root, choice)

labels = {c["label"]: k for k, c in CONTEST_TYPES.items()}
label = pick[1 if others else 0].selectbox("Classic contest type", list(labels),
                                           index=list(labels.values()).index("single_entry"), key="contest_label")
key = labels[label]
with pick[2].popover("ℹ️ Key", width="stretch"):
    st.markdown(ui.KEY_MARKDOWN)
if hosted and head[1].button("🔄 Get latest", width="stretch", key="get_latest",
                             help="Loads the newest lineups your Mac has published. To fetch new injuries and lines, "
                                  "use Refresh in the Mac app."):
    st.session_state.get_latest_pending = True
    st.cache_resource.clear()
    st.rerun()
if not hosted and head[1].button("⟳ Refresh data now", width="stretch", key="refresh",
                                 help="Re-fetch injuries and lines, then rebuild every slate (main slate first, ~5 min; others follow)"):
    with st.spinner("Refreshing — the main slate takes about 5 minutes, the other slates a few more…"):
        st.session_state.flash = actions.stage_flash("refresh", actions.run_stage("refresh"))
    st.cache_resource.clear()
    st.rerun()

d, field_scores = _load(str(pub), str(root), data.stamp(pub, root))

refreshed_at = ui.to_eastern(d.meta.get("built_at_utc") or d.meta.get("built_at"))
if st.session_state.pop("get_latest_pending", False):          # set by "Get latest" before the reload
    st.session_state.flash = (True, "Up to date — lineups last refreshed "
                              + (ui.format_refresh(refreshed_at) if refreshed_at else "(time unknown)"))
flash = st.session_state.pop("flash", None)
if flash:                                        # (ok, headline) or (ok, headline, log tail)
    (messages.error if not flash[0] else messages.warning if "WARNING" in flash[1] else messages.success)(flash[1])
    if len(flash) > 2 and flash[2]:
        messages.code(flash[2])

text, color = ui.updated_text(data.minutes_since(d.meta.get("built_at_utc") or d.meta.get("built_at")))
nxt = ui.format_refresh(ui.next_scheduled_refresh(dt.datetime.now(ui.EASTERN)))
when = f"**Last refreshed: {ui.format_refresh(refreshed_at)}**" if refreshed_at else "**Last refreshed: unknown**"
age = text.removeprefix("Updated ")
head[0].markdown(f"{when} · :{color}[{age}] · next automatic refresh: {nxt}")
with head[2]:
    ui.refresh_status(d.run_status, hosted=hosted)

kickoff = ui.to_eastern(d.meta.get("start"))
parts = [f"**Game style: {GAME_STYLE}**", d.meta.get("slate_name") or SLATE_NAME] + ([ui.format_refresh(kickoff)] if kickoff else []) \
    + [f"{d.meta.get('game_count', '?')} games", f"${SALARY_CAP:,} cap"]
st.markdown(" · ".join(parts))
if hosted:
    st.info("📱 This is the hosted copy — view lineups, build variations and download CSVs. Refreshing data and "
            "importing results happen on your Mac and publish here automatically.")
failed = [s for s in d.run_status.get("steps", []) if s.get("ok") is False]
if failed:
    st.error(f"⚠ The last {d.run_status.get('stage', '')} run failed at "
             f"**{ui.step_label(failed[0].get('name', 'a step'))}**: {failed[0].get('message', '')}")

view_sidebar.render(d, hosted)
tab_rec, tab_mine, tab_pool, tab_res = st.tabs(["⭐ Recommended", "🛠 My Lineup", "🔁 Tweak & Rebuild", "📒 My Results"])
with tab_rec:
    view_recommended.render(d, key, label, field_scores)
with tab_mine:
    view_builder.render(d, key, label, field_scores)
with tab_pool:
    view_pool.render(d, key, label, field_scores)
with tab_res:
    view_results.render(d, hosted)
