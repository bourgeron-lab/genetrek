"""The visitor's own default columns: what is stored, and how it is read back."""

from __future__ import annotations

from pathlib import Path

import pytest

from genetrek_server.services import column_defaults as cd

OFFERED = ["hc_ndd_v7", "loeuf", "adhd_demontis2026", "mylist:abc123"]
ALIASES = {"adhd_demontis2023": "adhd_demontis2026", "hc_ndd": "hc_ndd_v7"}


def _store(columns: list[object], **extra: object) -> dict[str, object]:
    return {"format": cd.FORMAT, "columns": columns, **extra}


class TestToStore:
    def test_names_release_and_date_only(self) -> None:
        store = cd.to_store(["loeuf", "hc_ndd_v7"], "20260918", "2026-12-19")
        assert store == {
            "format": cd.FORMAT,
            "columns": ["loeuf", "hc_ndd_v7"],
            "release": "20260918",
            "saved": "2026-12-19",
        }

    def test_round_trip(self) -> None:
        store = cd.to_store(["loeuf", "mylist:abc123"], "r1", "2026-12-19")
        got = cd.read_store(store, OFFERED, ALIASES)
        assert got == cd.SavedColumns(
            columns=["loeuf", "mylist:abc123"], release="r1", saved="2026-12-19"
        )


class TestReadStore:
    def test_a_renamed_column_follows_its_alias(self) -> None:
        got = cd.read_store(_store(["adhd_demontis2023", "loeuf"]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == ["adhd_demontis2026", "loeuf"]
        assert got.dropped == []

    def test_a_removed_column_is_dropped_and_reported(self) -> None:
        got = cd.read_store(_store(["loeuf", "pli"]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == ["loeuf"]
        assert got.dropped == ["pli"]

    def test_a_deleted_list_is_dropped_quietly(self) -> None:
        got = cd.read_store(_store(["mylist:gone", "loeuf"]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == ["loeuf"]
        assert got.dropped == []

    def test_duplicates_through_an_alias_count_once(self) -> None:
        got = cd.read_store(_store(["hc_ndd", "hc_ndd_v7", "hc_ndd"]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == ["hc_ndd_v7"]

    def test_an_empty_selection_is_a_valid_default(self) -> None:
        got = cd.read_store(_store([]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == []

    def test_non_strings_are_ignored(self) -> None:
        got = cd.read_store(_store(["loeuf", 3, None, {"x": 1}]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == ["loeuf"]
        assert got.dropped == []

    def test_length_is_bounded(self) -> None:
        names: list[object] = ["nope"] * (cd.MAX_SAVED_COLUMNS + 50)
        got = cd.read_store(_store([*names, "loeuf"]), OFFERED, ALIASES)
        assert got is not None
        assert got.columns == []

    @pytest.mark.parametrize(
        "store",
        [
            None,
            "loeuf",
            [],
            {"columns": ["loeuf"]},
            {"format": cd.FORMAT, "columns": "loeuf"},
            {"format": cd.FORMAT + 1, "columns": ["loeuf"]},
        ],
    )
    def test_nothing_usable(self, store: object) -> None:
        assert cd.read_store(store, OFFERED, ALIASES) is None

    def test_bad_metadata_is_blanked(self) -> None:
        got = cd.read_store(_store(["loeuf"], release=7, saved=None), OFFERED, ALIASES)
        assert got is not None
        assert (got.release, got.saved) == ("", "")


def test_the_browser_uses_its_own_key() -> None:
    """A second key, so saving columns can never overwrite the lists."""
    js = (Path(cd.__file__).parent.parent / "ui" / "js" / "my_lists.js").read_text(
        encoding="utf-8"
    )
    assert "var COLUMNS_KEY = 'genetrek.columns';" in js
    assert "var KEY = 'genetrek.my_lists';" in js
    assert "emit('savedColumnsLoaded'" in js
