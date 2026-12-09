"""Local-only actions: run pipeline stages from the app and save uploaded files."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

from nfldfs import config, entries, publish

STAGE_TIMEOUT = 3600            # a refresh also builds every other slate this week


def run_stage(stage: str, *extra: str, run=subprocess.run) -> tuple[bool, str]:
    try:
        r = run([sys.executable, str(config.ROOT / "run_pipeline.py"), "--stage", stage, *extra], cwd=str(config.ROOT),
                capture_output=True, text=True, timeout=STAGE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, "The pipeline run took longer than an hour and was stopped. Check logs/pipeline.log."
    except Exception as e:
        return False, f"Couldn't start the pipeline run ({type(e).__name__}). Check logs/pipeline.log."
    lines = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    return r.returncode == 0, "\n".join(lines[-15:])


def stage_flash(stage: str, result: tuple[bool, str]) -> tuple[bool, str, str]:
    """(ok, headline, detail) for the app's flash; warnings come from the reloaded status file, not stdout."""
    ok, tail = result
    return (True, f"Done — {stage} finished", "") if ok else (False, f"{stage} failed", tail)


def save_upload(uploaded, folder: Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / Path(uploaded.name).name
    path.write_bytes(uploaded.getvalue())
    return path


def record_my_build(ids, slate_date, path=None, *, draft_group_id=None, kind="my_lineup") -> None:
    """Remember a My Lineup download (Mac only) so a matching DraftKings entry is labeled 'My Lineup build'.
    Bookkeeping only: a failure here is logged and never breaks the download.
    NBA callers pass `draft_group_id` (and `kind` "my_lineup" or "repick"), which adds those two columns."""
    try:
        _record_my_build(ids, slate_date, path, draft_group_id, kind)
    except Exception:
        logging.getLogger(__name__).exception("couldn't record My Lineup build")


def _record_my_build(ids, slate_date, path, draft_group_id=None, kind="my_lineup") -> None:
    import datetime as dt

    import pandas as pd

    from nfldfs.status import atomic_write_parquet
    path = Path(path) if path else config.PROCESSED / "my_builds.parquet"
    players = ",".join(str(i) for i in sorted(int(i) for i in ids))
    nba = draft_group_id is not None
    cols = ["saved_at", "slate_date", "players"] + (["draft_group_id", "kind"] if nba else [])
    cur = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=cols)
    same = (cur["slate_date"] == str(slate_date)) & (cur["players"] == players)
    if nba and {"draft_group_id", "kind"} <= set(cur.columns):
        same &= (pd.to_numeric(cur["draft_group_id"], errors="coerce") == int(draft_group_id)) & (cur["kind"] == kind)
    elif nba:
        same &= False
    if same.any():
        return
    rec = {"saved_at": dt.datetime.now().isoformat(timespec="seconds"), "slate_date": str(slate_date), "players": players}
    if nba:
        rec.update({"draft_group_id": int(draft_group_id), "kind": kind})
    row = pd.DataFrame([rec])
    atomic_write_parquet(pd.concat([cur, row], ignore_index=True), path)


def _publish(message: str) -> str:
    return publish.publish(config.ROOT, ["data/history"], message)


def save_entry_edit(entry_id: str, path=None, **fields) -> tuple[bool, str]:
    """`path` None = the NFL entries file."""
    try:
        entries.update_entry(Path(path) if path else config.HISTORY / "entries.parquet", entry_id, **fields)
    except Exception as e:
        return False, f"Couldn't save ({type(e).__name__}: {e})"
    return True, f"Saved. {_publish(f'Edit entry {entry_id}')}"


def add_entry(path=None, **fields) -> tuple[bool, str]:
    """`path` None = the NFL entries file."""
    try:
        entries.add_manual_entry(Path(path) if path else config.HISTORY / "entries.parquet", **fields)
    except Exception as e:
        return False, f"Couldn't save ({type(e).__name__}: {e})"
    return True, f"Saved. {_publish('Add entry by hand')}"
