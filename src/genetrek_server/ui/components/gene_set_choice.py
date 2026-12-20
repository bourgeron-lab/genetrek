"""What Compare and Describe share: choosing sets, a background and covariates.

Both tabs work on the page's own state, so the current search results are a set
without saving them first:

* ``state["filtered_df"]`` -- the current results, offered while a search is
  active;
* ``state["base_df"]`` -- the database's Boolean gene lists (and, as
  ``mylist:`` columns, the visitor's lists);
* ``state["user_lists"]`` -- the visitor's lists themselves.

A subclass builds its own controls -- it must create ``self.picker``,
``self.background_select`` and ``self.label_row`` -- and implements
``_compute`` and ``_rerender``. Nothing is computed
while the tab is hidden: a change only marks it stale.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import polars as pl
from nicegui import ui

from genetrek_server.backgrounds import (
    MIN_USER_BACKGROUND,
    gene_list_background,
    user_background,
)
from genetrek_server.services import compare as cmp

if TYPE_CHECKING:
    from collections.abc import Sequence

    from genetrek_server.backgrounds import Background, Covariate
    from genetrek_server.config.loader import AppConfig

RESULTS = "results"
DB = "db:"
LIST = "list:"
#: Background choices that are presets from backgrounds.yaml; any other choice
#: is a set id (a database list, a My list, the current results).
PRESET = "preset:"
_RESULTS, _DB, _LIST, _PRESET = RESULTS, DB, LIST, PRESET


class GeneSetChoice:
    """Sets, background and covariates for one tab, and when to recompute."""

    #: Most sets the tab takes at once.
    max_sets = cmp.MAX_SETS
    #: Built by the subclass's controls.
    picker: ui.select
    background_select: ui.select
    label_row: ui.row

    def __init__(self, config: AppConfig, state: dict[str, Any]) -> None:
        self.config = config
        self.state = state
        self.key = config.roles.primary_key
        self.symbol = config.roles.symbol
        self.selected: list[str] = []
        self.labels: dict[str, str] = {}
        self.background: Background = config.backgrounds[0]
        #: The background as chosen: ``preset:<name>`` or a set id.
        self.background_choice = f"{_PRESET}{self.background.name}"
        #: How a reproduction asks for that background (``request.json``).
        self.background_spec: str | dict[str, object] = self.background.name
        #: The covariates results are stratified by -- the first configured
        #: one, or a declared pair, or none.
        self.covariates: list[Covariate] = config.covariates[:1]
        #: Keyed by preset background, covariates and the partial-coverage
        #: columns: the strata are computed within the analysed universe, which
        #: they shrink. A list background is never cached.
        self._strata: dict[tuple[str, str, tuple[str, ...]], dict[str, str]] = {}
        self.visible = False
        self.stale = True
        self._database_sets: dict[str, frozenset[str]] = {}
        self._measured: dict[str, frozenset[str] | None] = {}
        self._universes: dict[str, frozenset[str]] = {}
        state.setdefault("on_filter_change", []).append(self._sources_changed)
        state.setdefault("on_lists_change", []).append(self._sources_changed)

    # -- to implement -------------------------------------------------------

    def _compute(self) -> None:
        raise NotImplementedError

    def _rerender(self) -> None:
        """Redraw the results (a subclass's refreshable ``_render_results``)."""
        raise NotImplementedError

    def _selection_changed(self) -> None:
        """Called after the chosen sets change, before recomputing."""
        self._render_label_inputs()

    # -- sources ------------------------------------------------------------

    def _available(self) -> dict[str, str]:
        """Every set that can be compared now, id -> option text."""
        options: dict[str, str] = {}
        if self.key is None:
            return options
        results = self.state["filtered_df"]
        if 0 < results.height < self.state["base_df"].height:
            options[_RESULTS] = f"Current search results ({results.height:,} genes)"
        for column in self.config.boolean_columns:
            options[f"{_DB}{column}"] = (
                f"Database · {self.config.boolean_column_names.get(column, column)}"
            )
        for column, text in self.state.get("list_labels", {}).items():
            list_id = column.removeprefix("mylist:")
            options[f"{_LIST}{list_id}"] = f"My list · {text}"
        return options

    def _default_label(self, set_id: str) -> str:
        if set_id == _RESULTS:
            return "Search results"
        if set_id.startswith(_DB):
            column = set_id.removeprefix(_DB)
            return self.config.boolean_column_names.get(column, column)
        lst = self.state["user_lists"].get(set_id.removeprefix(_LIST))
        return lst.name if lst is not None else set_id

    def _genes(self, set_id: str) -> frozenset[str]:
        key = self.key
        if key is None:
            return frozenset()
        if set_id == _RESULTS:
            return cmp.keys_where(self.state["filtered_df"][key])
        if set_id.startswith(_DB):
            column = set_id.removeprefix(_DB)
            if column not in self._database_sets:
                frame = self.state["base_df"]
                self._database_sets[column] = cmp.keys_where(
                    frame.filter(pl.col(column))[key],
                )
            return self._database_sets[column]
        lst = self.state["user_lists"].get(set_id.removeprefix(_LIST))
        return lst.genes if lst is not None else frozenset()

    def _gene_set(self, set_id: str) -> cmp.GeneSet:
        label = self.labels.get(set_id) or self._default_label(set_id)
        if set_id == _RESULTS:
            return cmp.GeneSet(
                set_id, label, "Current search results", "results", self._genes(set_id)
            )
        if set_id.startswith(_DB):
            column = set_id.removeprefix(_DB)
            meta = self.config.fields.get(column)
            details = (
                {
                    "update": meta.update,
                    "doi": meta.doi,
                    "description": meta.description,
                    "universe": meta.universe,
                }
                if meta is not None
                else {}
            )
            if column not in self._measured and self.key is not None:
                self._measured[column] = cmp.measured_keys(
                    self.state["base_df"],
                    column,
                    self.key,
                )
            return cmp.GeneSet(
                set_id,
                label,
                self.config.boolean_column_names.get(column, column),
                "database",
                self._genes(set_id),
                column=column,
                details=details,
                measured=self._measured.get(column),
            )
        lst = self.state["user_lists"].get(set_id.removeprefix(_LIST))
        return cmp.GeneSet(
            set_id,
            label,
            lst.name if lst is not None else label,
            "my_list",
            self._genes(set_id),
            details={"created": lst.created} if lst is not None else {},
        )

    def _universe(self) -> frozenset[str]:
        if self.background.genes is not None:
            return self.background.genes
        name = self.background.name
        if name not in self._universes and self.key is not None:
            self._universes[name] = cmp.keys_where(
                self.config.df.filter(self.background.expr())[self.key],
            )
        return self._universes.get(name, frozenset())

    def _background_options(self) -> dict[str, str]:
        """The presets, then every set that can serve as the universe instead."""
        options = {f"{_PRESET}{b.name}": b.name for b in self.config.backgrounds}
        options.update(
            {set_id: f"Within · {text}" for set_id, text in self._available().items()},
        )
        return options

    def _sources_changed(self) -> None:
        """A search or a list changed: re-offer, drop what vanished, recompute."""
        options = self._available()
        self.picker.set_options(options)
        kept = [s for s in self.selected if s in options]
        if kept != self.selected:
            self.selected = kept
            self.picker.set_value(kept)
        backgrounds = self._background_options()
        self.background_select.set_options(backgrounds)
        if self.background_choice not in backgrounds:
            self.background_select.set_value(
                f"{_PRESET}{self.config.backgrounds[0].name}"
            )
        elif not self.background_choice.startswith(_PRESET):
            # The list or the results it was made from may have changed.
            self._set_background(self.background_choice, refresh=False)
        self.stale = True
        if self.visible:
            self.refresh()

    # -- controls -----------------------------------------------------------

    def _render_label_inputs(self) -> None:
        self.label_row.clear()
        if not self.selected:
            return
        with self.label_row:
            ui.label("Labels in figures:").classes("text-sm text-grey-8")
            for set_id in self.selected:
                field = (
                    ui.input(
                        value=self.labels.get(set_id) or self._default_label(set_id)
                    )
                    .props("dense outlined maxlength=40")
                    .style("width: 200px;")
                )
                field.on(
                    "blur",
                    lambda _, f=field, i=set_id: self._set_label(i, f.value),
                )
                field.on(
                    "keydown.enter",
                    lambda _, f=field, i=set_id: self._set_label(i, f.value),
                )

    def _set_selection(self, values: Sequence[str]) -> None:
        values = list(values)
        if len(values) > self.max_sets:
            ui.notify(f"At most {self.max_sets} sets at once.")
            values = values[: self.max_sets]
            self.picker.set_value(values)
            return
        self.selected = values
        self._selection_changed()
        self._render_label_inputs()
        self.refresh()

    def _set_background(self, choice: str, *, refresh: bool = True) -> None:
        """Use a preset, or a set's genes, as the universe."""
        if choice.startswith(_PRESET):
            name = choice.removeprefix(_PRESET)
            self.background = next(
                (b for b in self.config.backgrounds if b.name == name),
                self.config.backgrounds[0],
            )
            self.background_spec = self.background.name
        else:
            label = self._default_label(choice)
            genes = self._genes(choice)
            try:
                if choice.startswith(_DB):
                    if len(genes) < MIN_USER_BACKGROUND:
                        msg = (
                            f"a background needs at least {MIN_USER_BACKGROUND} "
                            f"genes; {label!r} has {len(genes)}"
                        )
                        raise ValueError(msg)  # noqa: TRY301 -- one message for both
                    self.background = gene_list_background(label, genes)
                    self.background_spec = {"field": choice.removeprefix(_DB)}
                else:
                    self.background = user_background(label, genes)
                    self.background_spec = {"label": label, "genes": sorted(genes)}
            except ValueError as exc:
                ui.notify(f"Not used as the background: {exc}.", type="warning")
                self.background_select.set_value(self.background_choice)
                return
        self.background_choice = choice
        if refresh:
            self.refresh()

    def _covariate_options(self) -> dict[str, str]:
        """No adjustment, each covariate, and each declared pair."""
        options = {"": "No adjustment"}
        options.update({c.name: c.name for c in self.config.covariates})
        options.update(
            {
                " + ".join(pair): " + ".join(pair)
                for pair in self.config.covariate_combinations
            },
        )
        return options

    def _set_covariates(self, value: str) -> None:
        by_name = {c.name: c for c in self.config.covariates}
        self.covariates = [by_name[n] for n in value.split(" + ") if n in by_name]
        self.refresh()

    def _set_label(self, set_id: str, value: str) -> None:
        text = " ".join(str(value or "").split())[:40]
        if not text or self.labels.get(set_id) == text:
            return
        if text == self._default_label(set_id) and set_id not in self.labels:
            return
        self.labels[set_id] = text
        self.refresh()

    # -- computing ----------------------------------------------------------

    def set_visible(self, *, visible: bool) -> None:
        self.visible = visible
        if visible and self.stale:
            self.refresh()

    def refresh(self) -> None:
        self.stale = True
        if not self.visible:
            return
        self._compute()
        self._rerender()
        self.stale = False

    def _strata_map(self, sets: Sequence[cmp.GeneSet]) -> dict[str, str] | None:
        """Gene -> stratum of the covariates, within the analysed universe."""
        if not self.covariates or self.key is None:
            return None
        partial = tuple(
            sorted(s.column for s in sets if s.measured is not None and s.column)
        )
        names = " + ".join(c.name for c in self.covariates)
        cache_key = (self.background_choice, names, partial)
        cached = self.background_choice.startswith(_PRESET)
        if cached and cache_key in self._strata:
            return self._strata[cache_key]
        analysed = cmp.effective_universe(sets, self._universe())
        frame = self.config.df.filter(
            pl.col(self.key).cast(pl.String).is_in(list(analysed)),
        )
        crossed = len(self.covariates) > 1
        strata = cmp.joint_strata(
            [
                cmp.strata_for(
                    frame, self.key, c.expr(), c.joint_bins if crossed else c.bins
                )
                for c in self.covariates
            ],
        )
        if cached:
            self._strata[cache_key] = strata
        return strata
