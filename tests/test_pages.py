"""The app has separate 🏈 NFL and 🏀 NBA pages in the left-hand menu; NFL is the default."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_nfl_is_the_default_page(make_app, published_dir):
    at = make_app(published_dir)
    assert not at.exception
    assert "NFL DFS Lineups" in at.main.markdown[0].value


def test_nba_page_renders(monkeypatch, tmp_path):
    # AppTest can't follow st.navigation to another page, so run the NBA page script directly.
    # (Full NBA page coverage with built slates lives in tests/nba/test_app.py.)
    monkeypatch.setenv("NFLDFS_PUBLISHED", str(tmp_path))
    monkeypatch.setenv("NFLDFS_FORCE_HOSTED", "1")
    at = AppTest.from_file(str(ROOT / "nba_page.py"), default_timeout=30).run()
    assert not at.exception
    assert "NBA DFS Lineups" in at.main.markdown[0].value


def test_entry_point_lists_both_pages():
    text = (ROOT / "app.py").read_text()
    assert 'st.Page("nfl_page.py"' in text and 'default=True' in text and 'st.Page("nba_page.py"' in text


# ── header layout: centered title → refresh row → slate + contest type row ──────────────────────────────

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


def _md(text):
    return lambda n: getattr(n, "type", "") == "markdown" and text in str(getattr(n, "value", ""))


def _expander(text):
    return lambda n: text in str(getattr(n, "label", "") or "") and getattr(n, "type", "") == "expander"


def _nfl_pub(published_dir, tmp_path, other_slates=True):
    import json
    import shutil
    pub = tmp_path / "pub"
    shutil.copytree(published_dir, pub)
    (pub / "run_status.json").write_text(json.dumps({"stage": "thursday", "ok": True, "steps": [
        {"name": "vegas", "ok": True, "message": "lines for 3 games"}]}))
    if other_slates:
        other = pub / "nfl_slates" / "156932"
        shutil.copytree(published_dir, other)
        (pub / "nfl_slates" / "slates.json").write_text(json.dumps([
            {"draft_group_id": 156932, "name": "Thu", "start": "2026-11-26T13:00:00", "game_count": 3,
             "published": True}]))
    return pub


CENTER_NFL = "<h1 style='text-align:center'>NFL DFS Lineups</h1>"


def test_nfl_header_order(make_app, published_dir, tmp_path):
    at = make_app(_nfl_pub(published_dir, tmp_path), hosted="0")
    assert not at.exception
    assert CENTER_NFL in at.main.markdown[0].value
    assert at.selectbox(key="nfl_slate").value == "main"
    assert at.selectbox(key="contest_label")
    seq = _walk(at.main)
    order = [_find(seq, _md(CENTER_NFL)), _find(seq, _md("Last refreshed:")), _find(seq, _is_key("refresh")),
             _find(seq, _expander("Everything refreshed")), _find(seq, _is_key("nfl_slate")),
             _find(seq, _is_key("contest_label")), _find(seq, _md("**Game style: ")),
             _find(seq, lambda n: getattr(n, "type", "") == "tab_container")]
    assert order == sorted(order)
    assert not [r for r in at.radio if r.key == "nfl_slate"]


def test_nfl_header_hosted_get_latest(make_app, published_dir, tmp_path):
    at = make_app(_nfl_pub(published_dir, tmp_path), hosted="1")
    assert not at.exception
    seq = _walk(at.main)
    order = [_find(seq, _md("Last refreshed:")), _find(seq, _is_key("get_latest")),
             _find(seq, _expander("Everything refreshed")), _find(seq, _is_key("nfl_slate"))]
    assert order == sorted(order)
    assert not any(b.key == "refresh" for b in at.button)
    at.button(key="get_latest").click().run()
    assert not at.exception
    seq = _walk(at.main)
    up = _find(seq, lambda n: "Up to date" in str(getattr(n, "value", "")))
    assert _find(seq, _md(CENTER_NFL)) < up < _find(seq, _md("Last refreshed:"))


def test_nfl_header_without_other_slates(make_app, published_dir, tmp_path):
    at = make_app(_nfl_pub(published_dir, tmp_path, other_slates=False), hosted="0")
    assert not at.exception
    assert not [s for s in at.selectbox if s.key == "nfl_slate"]
    seq = _walk(at.main)
    assert _find(seq, _is_key("refresh")) < _find(seq, _is_key("contest_label")) < _find(seq, _md("**Game style: "))
