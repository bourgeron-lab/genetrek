"""A visitor's own default column selection, kept in their browser.

The browser half is ``ui/js/my_lists.js`` (``localStorage`` key
``genetrek.columns``): it holds a list of column names and the database
release they were saved with, never genes. This module builds that record and
reads it back against the current database, which may have renamed or removed
columns since.

Pure functions, no NiceGUI: the selector (``ui/components/column_selector.py``)
calls them.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from genetrek_server.services.user_lists import is_list_column

#: Bump only for a change an older reader would misread; a newer format is
#: ignored rather than guessed at, as for My lists.
FORMAT = 1

#: Far above any real selection (the table has under a hundred columns), so a
#: tampered store cannot make the server walk an unbounded list.
MAX_SAVED_COLUMNS = 2000


@dataclass(frozen=True)
class SavedColumns:
    """A saved default, resolved against the current database.

    Attributes:
        columns: The columns to show, current names, in saved order, deduplicated.
        dropped: Saved names that match no offered column now (removed, hidden,
            or never existed). Deleted My lists are left out: losing a list's
            column is expected, not news.
        release: The database release it was saved with, ``""`` if unknown.
        saved: When it was saved (``YYYY-MM-DD``), ``""`` if unknown.
    """

    columns: list[str]
    dropped: list[str] = field(default_factory=list)
    release: str = ""
    saved: str = ""


def to_store(columns: Collection[str], release: str, saved: str) -> dict[str, Any]:
    """The record the browser stores: column names only."""
    return {
        "format": FORMAT,
        "columns": list(columns),
        "release": release,
        "saved": saved,
    }


def read_store(
    store: object,
    offered: Collection[str],
    aliases: Mapping[str, str],
) -> SavedColumns | None:
    """Resolve a stored default against the columns offered now.

    A name is kept if it is offered, or if it is an alias of an offered column
    -- which is how a default saved before a rename keeps working
    (``adhd_demontis2023`` -> ``adhd_demontis2026``). Anything else is dropped
    and reported.

    Returns:
        ``None`` when there is nothing usable: no store, a damaged one, or a
        newer format than this server understands.
    """
    if not isinstance(store, Mapping):
        return None
    names = store.get("columns")
    form = store.get("format")
    if not isinstance(names, list) or not isinstance(form, int) or form > FORMAT:
        return None

    offered_set = set(offered)
    columns: list[str] = []
    dropped: list[str] = []
    for name in names[:MAX_SAVED_COLUMNS]:
        if not isinstance(name, str):
            continue
        current = name if name in offered_set else aliases.get(name)
        if current in offered_set:
            if current not in columns:
                columns.append(current)
        elif not is_list_column(name) and name not in dropped:
            dropped.append(name)

    release = store.get("release")
    saved = store.get("saved")
    return SavedColumns(
        columns=columns,
        dropped=dropped,
        release=release if isinstance(release, str) else "",
        saved=saved if isinstance(saved, str) else "",
    )
