"""The Describe view: what kind of genes a set holds, beside Compare.

One to five sets, each against the background alone -- never against each
other, which is Compare's job -- property by property: gene structure, GC
content, mutability, constraint, brain expression. Every number comes from
:mod:`genetrek_server.services.describe`, every figure from
:mod:`genetrek_server.services.describe_figures` and every file from
:mod:`genetrek_server.services.describe_export`; this module only wires them to
the page. Sets, background and covariates are chosen as in Compare
(:class:`~genetrek_server.ui.components.gene_set_choice.GeneSetChoice`).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Any

from nicegui import ui

from genetrek_server.backgrounds import MIN_USER_BACKGROUND, background_warning
from genetrek_server.services import compare_export as export
from genetrek_server.services import compare_figures as figures
from genetrek_server.services import describe as ds
from genetrek_server.services import describe_export as dexport
from genetrek_server.services import describe_figures as dfigures
from genetrek_server.ui.components.gene_set_choice import PRESET, GeneSetChoice

if TYPE_CHECKING:
    import polars as pl

    from genetrek_server.backgrounds import Property
    from genetrek_server.config.loader import AppConfig

_TEAL = "#38ada9"
_NAVY = "#1a365d"

_FORMATS = {
    "SVG (vector)": ("svg", None),
    "PNG, 300 dpi": ("png", 300),
    "PNG, 600 dpi": ("png", 600),
}

_REFERENCES: dict[str, str] = {
    "background_without_set": "Background without the set",
    "whole_background": "Whole background",
}

#: Quasar column formatters (JavaScript). A p-value of 0 is below ~1e-300.
_SCI = (
    "v => (v === null || v === undefined || Number.isNaN(v)) ? 'n/a' "
    ": v === 0 ? '< 1e-300' "
    ": (v < 0.001 ? v.toExponential(2) : v.toFixed(3))"
)
_VALUE = (
    "v => (v === null || v === undefined) ? 'n/a' "
    ": Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en') "
    ": (v !== 0 && Math.abs(v) < 0.01) ? v.toExponential(2) "
    ": Number(v.toPrecision(3)).toString()"
)
_SIGNED = (
    "v => (v === null || v === undefined) ? 'n/a' : (v > 0 ? '+' : '') + v.toFixed(2)"
)
_SHARE = "v => (v === null || v === undefined) ? 'n/a' : (100 * v).toFixed(1) + '%'"


def _none(value: float) -> float | None:
    return None if value != value else value  # noqa: PLR0124 -- NaN check


class DescribeView(GeneSetChoice):
    """The Describe tab's content and behaviour."""

    max_sets = ds.MAX_SETS

    def __init__(self, config: AppConfig, state: dict[str, Any]) -> None:
        super().__init__(config, state)
        self.properties: list[Property] = list(config.properties)
        self.reference: ds.Reference = "background_without_set"
        self.description: ds.Description | None = None
        numeric = [p for p in self.properties if p.kind == "numeric"]
        categorical = [p for p in self.properties if p.kind == "categorical"]
        #: The property drawn as an ECDF, and the categorical one shown.
        self.numeric_shown = numeric[0].name if numeric else ""
        self.category_shown = categorical[0].name if categorical else ""
        #: Whether the visitor picked the categorical property themselves.
        self._category_chosen = False
        self._build_export_dialog()
        self.container = ui.column().classes("w-full gap-3")
        with self.container:
            self._build_controls()
            self._render_results()

    def _rerender(self) -> None:
        self._render_results.refresh()

    # -- controls -----------------------------------------------------------

    def _build_controls(self) -> None:
        with ui.card().classes("w-full"), ui.column().classes("w-full gap-2"):
            ui.label("Describe gene sets").classes("text-lg font-bold").style(
                f"color: {_NAVY};",
            )
            ui.label(
                f"Pick 1 to {self.max_sets} sets to see how their genes differ from "
                "the background's: length, GC content, mutability, constraint, "
                "brain expression. Each set is tested against the background only.",
            ).classes("text-sm text-grey-8")
            with ui.row().classes("w-full items-start gap-4"):
                self.picker = (
                    ui.select(
                        self._available(),
                        multiple=True,
                        with_input=True,
                        label="Sets to describe",
                        on_change=lambda e: self._set_selection(e.value or []),
                    )
                    .props("outlined use-chips")
                    .classes("flex-grow")
                )
                self.background_select = (
                    ui.select(
                        self._background_options(),
                        value=self.background_choice,
                        label="Background",
                        on_change=lambda e: self._set_background(e.value),
                    )
                    .props("outlined")
                    .style("min-width: 260px;")
                    .tooltip(
                        "The genes each set is compared with: a preset, or any gene "
                        "list, one of your lists or the current results (at least "
                        f"{MIN_USER_BACKGROUND} genes)",
                    )
                )
                if self.config.covariates:
                    ui.select(
                        self._covariate_options(),
                        value=" + ".join(c.name for c in self.covariates),
                        label="Adjust for",
                        on_change=lambda e: self._set_covariates(e.value or ""),
                    ).props("outlined").style("min-width: 220px;").tooltip(
                        "Constrained genes are longer, so a list rich in constrained "
                        "genes is long for that reason alone. The adjusted test "
                        "compares the set with the background within strata of the "
                        "covariate (van Elteren).",
                    )
            with ui.row().classes("w-full items-center gap-2"):
                ui.label("Compare each set with:").classes("text-sm text-grey-8")
                ui.toggle(
                    _REFERENCES,
                    value=self.reference,
                    on_change=lambda e: self._set_reference(e.value),
                ).props(
                    "dense no-caps color=grey-4 text-color=dark toggle-color=teal",
                ).tooltip(
                    "Without the set (the default), the two groups share no gene, "
                    "as the test assumes. The whole background keeps the set's own "
                    "genes in it, as many papers do: a more conservative test, the "
                    "more so the larger the set.",
                )
            self.label_row = ui.row().classes("w-full items-center gap-2")

    def _set_reference(self, value: str) -> None:
        if value in ds.REFERENCES:
            self.reference = value  # type: ignore[assignment]
            self.refresh()

    def open_with(
        self,
        set_ids: list[str],
        *,
        background: str | None = None,
    ) -> bool:
        """Preselect sets, as the drawer's "Describe" does; False if none exist.

        ``background`` names a preset to use, as the drawer's enrichment does.
        """
        available = self._available()
        wanted = [s for s in set_ids if s in available][: self.max_sets]
        if not wanted:
            return False
        self.picker.set_options(available)
        if background is not None:
            choice = f"{PRESET}{background}"
            if choice in self._background_options() and choice != (
                self.background_choice
            ):
                self.background_select.set_value(choice)
        self.picker.set_value(wanted)
        self._set_selection(wanted)
        return True

    # -- computing ----------------------------------------------------------

    def _compute(self) -> None:
        if not self.selected or self.key is None or not self.properties:
            self.description = None
            return
        sets = [self._gene_set(s) for s in self.selected]
        unique = export.unique_headers([s.label for s in sets], [])
        sets = [replace(s, label=u) for s, u in zip(sets, unique, strict=True)]
        self.description = ds.describe(
            sets,
            self._universe(),
            self.config.df,
            self.key,
            self.properties,
            background=self.background.name,
            reference=self.reference,
            strata=self._strata_map(sets),
            covariates=self.covariates,
            fields=self.config.fields,
            background_spec=self.background_spec,
        )
        if not self._category_chosen:
            # Open on a property with more than one value: within protein-coding
            # genes, the locus group is the same for every gene.
            values: dict[str, set[str]] = {}
            for r in self.description.categorical:
                values.setdefault(r.prop, set()).add(r.value)
            varied = [name for name, seen in values.items() if len(seen) > 1]
            if varied and self.category_shown not in varied:
                self.category_shown = varied[0]

    def _property(self, name: str) -> Property | None:
        return next((p for p in self.properties if p.name == name), None)

    # -- rendering ----------------------------------------------------------

    @ui.refreshable_method
    def _render_results(self) -> None:
        description = self.description
        if not self.properties:
            ui.label(
                "This database declares no properties to describe "
                "(properties: in backgrounds.yaml).",
            ).classes("text-sm italic text-grey-7 p-4")
            return
        if description is None:
            ui.label("Choose at least one set above to describe it.").classes(
                "text-sm italic text-grey-7 p-4",
            )
            return
        self._render_notes(description)
        within = description.background + (
            " ∩ measured by every set" if description.restricted_by else ""
        )
        if description.numeric:
            with ui.card().classes("w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label(
                        f"Numeric properties within {within} "
                        f"(N = {description.universe_size:,})",
                    ).classes("font-bold")
                    self._tables_menu()
                self._numeric_table(description)
                ui.label(self._numeric_legend(description)).classes(
                    "text-xs text-grey-7",
                )
            with ui.card().classes("w-full"):
                self._render_ecdf()
        if description.categorical:
            with ui.card().classes("w-full"):
                self._render_categories()

    def _render_notes(self, description: ds.Description) -> None:
        notes = [
            f"{s.label}: {outside:,} of {len(given.genes):,} genes are outside "
            f"“{description.background}” and were left out."
            for s, given, outside in zip(
                description.sets,
                description.inputs,
                description.outside_background,
                strict=True,
            )
            if outside
        ]
        if description.restricted_by:
            notes.append(
                f"Not every gene was measured by "
                f"{', '.join(description.restricted_by)}: the description uses the "
                f"{description.universe_size:,} of the {description.background_size:,} "
                f"background genes that every set measured.",
            )
        if small := background_warning(self.background):
            notes.append(f"Warning: {small}")
        notes += list(description.notes)
        if not notes:
            return
        with (
            ui.column()
            .classes("w-full gap-0 p-2 rounded")
            .style("background-color: #fff8e1; border: 1px solid #f0c36d;")
        ):
            for note in notes:
                ui.label(note).classes("text-xs").style("color: #5f4b16;")

    def _numeric_legend(self, description: ds.Description) -> str:
        reference = (
            "the background without the set"
            if description.reference == "background_without_set"
            else "the whole background"
        )
        text = (
            f"Each set against {reference}. Effect: rank-biserial correlation, "
            "from -1 (every set gene lower) to +1 (every one higher). Ratio: "
            "median of the set / median of the reference. p from the two-sided "
            "Wilcoxon rank-sum test; FDR: Benjamini-Hochberg across every row."
        )
        if description.covariate:
            text += (
                f" Adjusted: van Elteren's stratified test within strata of "
                f"{description.covariate}, its own FDR; n/a where the note above "
                f"says why."
            )
        return text + " Click a row to draw its distribution."

    def _numeric_table(self, description: ds.Description) -> None:
        rows = [
            {
                "id": f"{r.prop}\t{r.set_index}",
                "prop": r.prop,
                "set": description.sets[r.set_index].label,
                "n": r.n_measured,
                "median_set": _none(r.median_set),
                "median_ref": _none(r.median_reference),
                "ratio": _none(r.median_ratio),
                "effect": _none(r.rank_biserial),
                "fdr": _none(r.fdr),
                "adj_fdr": _none(r.adjusted.fdr) if r.adjusted else None,
            }
            for r in description.numeric
        ]
        adjusted: list[dict[str, Any]] = (
            [
                {
                    "name": "adj_fdr",
                    "label": f"FDR adj. ({description.covariate})",
                    "field": "adj_fdr",
                    "sortable": True,
                    ":format": _SCI,
                },
            ]
            if description.covariate
            else []
        )
        columns: list[dict[str, Any]] = [
            {"name": "prop", "label": "Property", "field": "prop", "align": "left"},
            {"name": "set", "label": "Set", "field": "set", "align": "left"},
            {"name": "n", "label": "n", "field": "n", "sortable": True},
            {
                "name": "median_set",
                "label": "Median, set",
                "field": "median_set",
                ":format": _VALUE,
            },
            {
                "name": "median_ref",
                "label": "Median, reference",
                "field": "median_ref",
                ":format": _VALUE,
            },
            {
                "name": "ratio",
                "label": "Ratio",
                "field": "ratio",
                "sortable": True,
                ":format": _VALUE,
            },
            {
                "name": "effect",
                "label": "Effect",
                "field": "effect",
                "sortable": True,
                ":format": _SIGNED,
            },
            {
                "name": "fdr",
                "label": "FDR",
                "field": "fdr",
                "sortable": True,
                ":format": _SCI,
            },
            *adjusted,
        ]
        table = (
            ui.table(columns=columns, rows=rows, row_key="id", pagination=0)
            .props("dense flat wrap-cells")
            .classes("w-full")
        )
        table.on(
            "rowClick",
            lambda e: self._show_numeric(str(e.args[1].get("prop", ""))),
        )

    def _show_numeric(self, name: str) -> None:
        if self._property(name) is None:
            return
        self.numeric_shown = name
        self._render_ecdf.refresh()

    @ui.refreshable_method
    def _render_ecdf(self) -> None:
        description = self.description
        prop = self._property(self.numeric_shown)
        if description is None or prop is None or self.key is None:
            return
        numeric = [p.name for p in self.properties if p.kind == "numeric"]
        with ui.row().classes("w-full items-center justify-between"):
            ui.select(
                numeric,
                value=prop.name,
                label="Distribution of",
                on_change=lambda e: self._show_numeric(e.value or ""),
            ).props("outlined dense").style("min-width: 280px;")
            ui.button(
                "Download figure",
                icon="image",
                on_click=lambda: self._open_export("ecdf"),
            ).props("dense no-caps outline").style(f"color: {_TEAL};")
        if prop.description:
            ui.label(prop.description).classes("text-xs text-grey-7")
        drawn = ds.samples(description, self.config.df, self.key, prop)
        ui.plotly(_interactive(dfigures.ecdf_figure(drawn, prop))).classes("w-full")

    @ui.refreshable_method
    def _render_categories(self) -> None:
        description = self.description
        prop = self._property(self.category_shown)
        if description is None or prop is None:
            return
        categorical = [p.name for p in self.properties if p.kind == "categorical"]
        rows = [r for r in description.categorical if r.prop == prop.name]
        with ui.row().classes("w-full items-center justify-between"):
            ui.select(
                categorical,
                value=prop.name,
                label="Categorical property",
                on_change=lambda e: self._show_category(e.value or ""),
            ).props("outlined dense").style("min-width: 280px;")
            ui.button(
                "Download figure",
                icon="image",
                on_click=lambda: self._open_export("shares"),
            ).props("dense no-caps outline").style(f"color: {_TEAL};")
        ui.plotly(
            _interactive(dfigures.shares_figure(rows, description, prop)),
        ).classes("w-full")
        table_rows = [
            {
                "id": f"{r.set_index}\t{r.value}",
                "set": description.sets[r.set_index].label,
                "value": r.value,
                "share_set": _none(r.share_set),
                "share_ref": _none(r.share_reference),
                "or": _none(r.odds_ratio),
                "fdr": _none(r.fdr),
                "adj_or": _none(r.adjusted.odds_ratio) if r.adjusted else None,
                "adj_fdr": _none(r.adjusted.fdr) if r.adjusted else None,
            }
            for r in rows
        ]
        adjusted: list[dict[str, Any]] = (
            [
                {
                    "name": "adj_or",
                    "label": "OR adj.",
                    "field": "adj_or",
                    "sortable": True,
                    ":format": _VALUE,
                },
                {
                    "name": "adj_fdr",
                    "label": "FDR adj.",
                    "field": "adj_fdr",
                    "sortable": True,
                    ":format": _SCI,
                },
            ]
            if description.covariate
            else []
        )
        columns: list[dict[str, Any]] = [
            {"name": "set", "label": "Set", "field": "set", "align": "left"},
            {"name": "value", "label": prop.name, "field": "value", "align": "left"},
            {
                "name": "share_set",
                "label": "Share, set",
                "field": "share_set",
                "sortable": True,
                ":format": _SHARE,
            },
            {
                "name": "share_ref",
                "label": "Share, reference",
                "field": "share_ref",
                "sortable": True,
                ":format": _SHARE,
            },
            {
                "name": "or",
                "label": "OR",
                "field": "or",
                "sortable": True,
                ":format": _VALUE,
            },
            {
                "name": "fdr",
                "label": "FDR",
                "field": "fdr",
                "sortable": True,
                ":format": _SCI,
            },
            *adjusted,
        ]
        ui.table(
            columns=columns,
            rows=table_rows,
            row_key="id",
            pagination=10,
        ).props("dense flat").classes("w-full")
        ui.label(
            "OR: conditional maximum-likelihood odds ratio of having this value, "
            "set against reference, from the two-sided Fisher's exact test; FDR "
            "across the values of this property"
            + (
                f"; adjusted: Mantel-Haenszel OR and Cochran-Mantel-Haenszel test "
                f"within strata of {description.covariate}."
                if description.covariate
                else "."
            ),
        ).classes("text-xs text-grey-7")

    def _show_category(self, name: str) -> None:
        if self._property(name) is None:
            return
        self.category_shown = name
        self._category_chosen = True
        self._render_categories.refresh()

    # -- downloads ------------------------------------------------------------

    def _tables(self) -> tuple[dict[str, pl.DataFrame], str] | None:
        description = self.description
        if description is None:
            return None
        tables = {
            "numeric": dexport.numeric_table(description),
            "sets": dexport.sets_table(description, self.config.release),
        }
        if description.categorical:
            tables["categorical"] = dexport.categorical_table(description)
        methods = ds.methods_text(
            description,
            release=self.config.release,
            background_definition=self.background.describe(),
            covariate_definition="; ".join(
                c.describe(bins=c.joint_bins if len(self.covariates) > 1 else c.bins)
                for c in self.covariates
            ),
            properties=self.properties,
            today=date.today(),  # noqa: DTZ011
        )
        return tables, methods

    def _tables_menu(self) -> None:
        with (
            ui.button("Download tables", icon="table_view")
            .props("dense no-caps outline")
            .style(f"color: {_TEAL};"),
            ui.menu(),
        ):
            for name, text in (
                ("numeric", "Numeric properties (TSV)"),
                ("categorical", "Categorical properties (TSV)"),
                ("sets", "Sets — what each set is (TSV)"),
            ):
                ui.menu_item(text, on_click=lambda _, n=name: self._download_table(n))
            ui.separator()
            ui.menu_item(
                "All tables + methods + API request (XLSX)",
                on_click=lambda: self._download_bundle("xlsx"),
            )
            ui.menu_item(
                "All tables + README + request.json (ZIP)",
                on_click=lambda: self._download_bundle("zip"),
            )

    def _download_table(self, name: str) -> None:
        built = self._tables()
        if built is None or name not in built[0]:
            ui.notify("Nothing to download.")
            return
        ui.download.content(
            export.tsv_bytes(built[0][name]),
            f"genetrek-describe-{name}-{date.today():%Y%m%d}.tsv",  # noqa: DTZ011
            "text/tab-separated-values",
        )

    def _download_bundle(self, kind: str) -> None:
        built = self._tables()
        if built is None or self.description is None:
            return
        tables, methods = built
        request = dexport.request_body(self.description)
        stem = f"genetrek-describe-{date.today():%Y%m%d}"  # noqa: DTZ011
        if kind == "xlsx":
            ui.download.content(
                export.xlsx_bytes(
                    tables, methods, request=request, endpoint="/api/describe"
                ),
                f"{stem}.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        else:
            ui.download.content(
                export.zip_bytes(tables, methods, request=request),
                f"{stem}.zip",
                "application/zip",
            )

    def _build_export_dialog(self) -> None:
        self._export_kind = "ecdf"
        self.export_dialog = ui.dialog()
        with self.export_dialog, ui.card().style("width: 560px; max-width: 94vw;"):
            ui.label("Download figure").classes("text-lg font-bold").style(
                f"color: {_NAVY};",
            )
            self._export_width = (
                ui.select(
                    list(figures.WIDTH_PRESETS_MM),
                    value=next(iter(figures.WIDTH_PRESETS_MM)),
                    label="Width",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            self._export_format = (
                ui.select(list(_FORMATS), value=next(iter(_FORMATS)), label="Format")
                .props("outlined dense")
                .classes("w-full")
            )
            ui.label(
                "Arial 7 pt labels, 0.5 pt lines, colour-blind-safe palette, RGB.",
            ).classes("text-xs text-grey-7")
            self._export_alt = (
                ui.textarea("Alt text for this figure")
                .props("outlined dense readonly autogrow")
                .classes("w-full text-xs")
            )
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=self.export_dialog.close).props("flat")
                ui.button("Download", icon="download", on_click=self._export).style(
                    f"background-color: {_TEAL}; color: white;",
                )

    def _open_export(self, kind: str) -> None:
        self._export_kind = kind
        description = self.description
        prop = self._property(
            self.numeric_shown if kind == "ecdf" else self.category_shown,
        )
        alt = ""
        if description is not None and prop is not None and self.key is not None:
            if kind == "ecdf":
                alt = dfigures.ecdf_alt_text(
                    ds.samples(description, self.config.df, self.key, prop),
                    prop,
                )
            else:
                alt = f"Grouped bar chart of the share of genes by {prop.name}."
        self._export_alt.set_value(alt)
        self.export_dialog.open()

    def _export(self) -> None:
        description = self.description
        kind = self._export_kind
        prop = self._property(
            self.numeric_shown if kind == "ecdf" else self.category_shown,
        )
        if description is None or prop is None or self.key is None:
            return
        width_mm = figures.WIDTH_PRESETS_MM[self._export_width.value]
        fmt, dpi = _FORMATS[self._export_format.value]
        style = figures.export_style(width_mm)
        if kind == "ecdf":
            figure = dfigures.ecdf_figure(
                ds.samples(description, self.config.df, self.key, prop),
                prop,
                style,
            )
        else:
            rows = [r for r in description.categorical if r.prop == prop.name]
            figure = dfigures.shares_figure(rows, description, prop, style)
        options = {
            "format": fmt,
            "scale": figures.png_scale(dpi) if dpi else 1,
            "filename": f"genetrek-{kind}-{_slug(prop.name)}-{int(width_mm)}mm"
            + (f"-{dpi}dpi" if dpi else ""),
        }
        self.export_dialog.close()
        # compare.js (injected by the Compare view) draws and downloads it.
        ui.run_javascript(
            f"window.gtCompare && window.gtCompare.download({figure.to_json()}, "
            f"{json.dumps(options)});",
        )


def _interactive(figure: Any) -> dict:  # noqa: ANN401
    """As NiceGUI's plotly element takes it, without Plotly's toolbar."""
    return {
        **figure.to_plotly_json(),
        "config": {"displayModeBar": False, "responsive": True},
    }


def _slug(text: str) -> str:
    out = "".join(c.lower() if c.isalnum() else "-" for c in text)
    return "-".join(part for part in out.split("-") if part)[:60] or "figure"
