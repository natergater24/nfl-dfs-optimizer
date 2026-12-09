"""NBA My Results helpers: parse DK NBA standings lineups and build entry rows."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from nfldfs import entries as _e
from nfldfs.teams import normalize_name

from .config import NBA_CONTEST_TYPES
from .rules import ROSTER_SLOTS, SLOT_POSITIONS

NBA_SLOT_RE = re.compile(r"(?:^|\s)(PG|SG|SF|PF|C|G|F|UTIL)\s+")


def parse_lineup(text) -> list[tuple[str, str]]:
    parts = NBA_SLOT_RE.split(" " + str(text or "").strip())
    it = iter(parts[1:])
    return [(slot, name.strip()) for slot, name in zip(it, it)]


def match_lineup_ids(pairs, pool: pd.DataFrame) -> list[int | None]:
    keys = pool["name"].map(normalize_name)
    pos = pool["positions"].fillna("").map(lambda p: set(p.split("/")))
    ids = []
    for slot, name in pairs:
        ok = SLOT_POSITIONS.get(slot, set())
        hit = pool[(keys == normalize_name(name)) & pos.map(lambda s: bool(ok & s))]
        ids.append(int(hit["dk_id"].iloc[0]) if len(hit) else None)
    return ids


def build_entry_rows(mine: pd.DataFrame, pool: pd.DataFrame, slate_lineups, my_builds, slate_date: str,
                     contest_id: str, contest: dict | None = None) -> pd.DataFrame:
    contest = contest or {}
    name = str(contest.get("contest_name") or "")
    fee = contest.get("entry_fee")
    medians = pool.set_index("dk_id")["median"]
    rows = []
    for r in mine.itertuples(index=False):
        ids = match_lineup_ids(parse_lineup(r.lineup), pool)
        complete = len(ids) == len(ROSTER_SLOTS) and all(i is not None for i in ids)
        ctype = _e.guess_contest_type(name, r.field_size)
        rows.append({
            "entry_id": str(r.entry_id), "contest_id": str(contest_id), "slate_date": str(slate_date),
            "contest_name": name, "contest_type": ctype,
            "entry_fee": float(fee) if fee is not None and not pd.isna(fee) else np.nan, "winnings": np.nan,
            "place": float(r.place), "field_size": float(r.field_size), "points": float(r.points),
            "players": ",".join(str(i) for i in ids if i is not None),
            "projected": float(medians.reindex(ids).sum()) if complete else np.nan,
            "lineup_source": _e.lineup_source(ids, slate_lineups, my_builds, prefer=ctype,
                                              types=NBA_CONTEST_TYPES),
            "typed_fields": ""})
    return _e._coerce(pd.DataFrame(rows, columns=_e.ENTRY_COLUMNS)) if rows else _e.empty_entries()
