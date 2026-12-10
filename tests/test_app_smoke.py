import json
import shutil

from nfldfs.config import CONTEST_TYPES


def test_app_renders_header(make_app, published_dir):
    at = make_app(published_dir)
    assert not at.exception
    assert "NFL DFS Lineups" in at.main.markdown[0].value
    assert at.selectbox(key="contest_label").options == [c["label"] for c in CONTEST_TYPES.values()]
    assert any("hosted copy" in i.value for i in at.info)            # hosted banner


def test_app_without_published_files(make_app, tmp_path):
    at = make_app(tmp_path)
    assert not at.exception
    assert "No lineups built yet" in at.warning[0].value


def test_failed_run_shows_banner(make_app, published_dir, tmp_path):
    pub = tmp_path / "pub"
    shutil.copytree(published_dir, pub)
    (pub / "run_status.json").write_text(json.dumps({"stage": "sunday", "ok": False, "steps": [
        {"name": "vegas", "ok": False, "message": "RuntimeError: The Odds API request failed (HTTP 429)"}]}))
    at = make_app(pub)
    assert any("failed at **Vegas lines**" in e.value for e in at.error)


def test_local_mode_has_refresh_and_no_hosted_banner(make_app, published_dir):
    at = make_app(published_dir, hosted="0")
    assert not at.exception
    assert any(b.key == "refresh" for b in at.button)
    assert not any("hosted copy" in i.value for i in at.info)


def _with_status(published_dir, tmp_path, status):
    pub = tmp_path / "pub"
    shutil.copytree(published_dir, pub)
    (pub / "run_status.json").write_text(json.dumps(status))
    return pub


def test_step_warning_is_shown(make_app, published_dir, tmp_path):
    pub = _with_status(published_dir, tmp_path, {"stage": "sunday", "ok": True, "steps": [
        {"name": "vegas", "ok": True,
         "message": "WARNING: The Odds API request failed (HTTP 429) Reusing lines fetched 30h ago."}]})
    at = make_app(pub)
    assert not at.exception
    assert any("didn't refresh" in e.label for e in at.expander)
    assert any("Vegas lines" in m.value and "30h ago" in m.value for m in at.markdown)


def test_publish_warning_shown_locally_only(make_app, published_dir, tmp_path):
    pub = _with_status(published_dir, tmp_path, {"stage": "sunday", "ok": True, "steps": [],
                                                 "publish": "WARNING: publishing failed — CalledProcessError"})
    at = make_app(pub, hosted="0")
    assert any("Phone app" in m.value and "partly refreshed" in m.value for m in at.markdown)
    at = make_app(pub, hosted="1")
    assert not any("Phone app" in m.value for m in at.markdown)


def _header_text(at):
    return " ".join(m.value for m in at.markdown)


def test_header_shows_last_and_next_refresh(make_app, published_dir):
    at = make_app(published_dir)
    assert not at.exception
    text = _header_text(at)
    assert "Last refreshed:" in text and "next automatic refresh" in text
    assert "Thu Oct 15, 9:00 AM ET" in text                        # built_at_utc 13:00Z = 9:00 AM EDT


def test_hosted_has_get_latest_not_refresh(make_app, published_dir):
    at = make_app(published_dir, hosted="1")
    assert any(b.key == "get_latest" for b in at.button)
    assert not any(b.key == "refresh" for b in at.button)
    at.button(key="get_latest").click().run()
    assert not at.exception
    assert any("Up to date" in s.value and "Thu Oct 15, 9:00 AM ET" in s.value for s in at.success)


def test_local_refresh_button_label(make_app, published_dir):
    at = make_app(published_dir, hosted="0")
    assert "Refresh data now" in at.button(key="refresh").label
    assert not any(b.key == "get_latest" for b in at.button)


def test_header_shows_classic_game_style_and_kickoff(make_app, published_dir):
    at = make_app(published_dir)
    text = _header_text(at)
    assert "Game style: Classic" in text
    assert "Sun Oct 18, 1:00 PM ET" in text
    assert "2 games" in text and "$50,000 cap" in text


def test_header_omits_kickoff_when_start_missing(make_app, published_dir, tmp_path):
    pub = tmp_path / "pub"
    shutil.copytree(published_dir, pub)
    meta = json.loads((pub / "build_meta.json").read_text())
    meta.pop("start")
    (pub / "build_meta.json").write_text(json.dumps(meta))
    at = make_app(pub)
    assert not at.exception
    assert "Game style: Classic" in _header_text(at)
    assert "1:00 PM ET" not in _header_text(at)


def test_selector_is_classic_contest_type(make_app, published_dir):
    at = make_app(published_dir)
    assert at.selectbox(key="contest_label").label == "Classic contest type"
    assert "Triple Up (3x)" in at.selectbox(key="contest_label").options


def test_key_popover_mentions_classic():
    from nfldfs_app import ui
    assert "Classic" in ui.KEY_MARKDOWN


def test_other_nfl_slates_picker(make_app, published_dir, tmp_path):
    pub = tmp_path / "pub"
    shutil.copytree(published_dir, pub)
    other = pub / "nfl_slates" / "156932"
    shutil.copytree(published_dir, other)
    meta = json.loads((other / "build_meta.json").read_text())
    meta.update(name="Thu", slate_name="Thu slate", start="2026-11-26T13:00:00", game_count=3)
    (other / "build_meta.json").write_text(json.dumps(meta))
    (pub / "nfl_slates" / "slates.json").write_text(json.dumps([
        {"draft_group_id": 156932, "name": "Thu", "start": "2026-11-26T13:00:00", "game_count": 3,
         "published": True},
        {"draft_group_id": 157064, "name": "Afternoon", "start": "2026-11-26T16:30:00", "game_count": 2,
         "published": False}]))
    at = make_app(pub, hosted="1")
    assert not at.exception
    radio = at.selectbox(key="nfl_slate")
    assert radio.value == "main" and len(radio.options) == 2                 # unpublished slate not offered
    assert "Thu slate" not in " ".join(m.value for m in at.markdown)
    radio.set_value("156932").run()
    assert not at.exception
    assert any("Thu slate" in m.value and "3 games" in m.value for m in at.markdown)


def test_no_picker_without_other_slates(make_app, published_dir):
    at = make_app(published_dir, hosted="1")
    assert not at.exception and not [r for r in at.selectbox if r.key == "nfl_slate"]
