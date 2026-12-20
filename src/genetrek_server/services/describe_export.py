"""Describe's supplementary tables and the request that reproduces them.

The same files as Compare's downloads (TSV, an XLSX workbook, a ZIP with a
README), through :mod:`genetrek_server.services.compare_export`'s writers; the
tables here are Describe's own.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from genetrek_server.services.describe import Description


def _number(value: float) -> float | None:
    return None if math.isnan(value) else value


def numeric_table(description: Description) -> pl.DataFrame:
    """One row per set and numeric property."""
    rows = [
        {
            "set": description.sets[r.set_index].label,
            "property": r.prop,
            "n_set": r.n_set,
            "n_measured": r.n_measured,
            "n_reference": r.n_reference,
            "median_set": _number(r.median_set),
            "median_reference": _number(r.median_reference),
            "median_ratio": _number(r.median_ratio),
            "rank_biserial": _number(r.rank_biserial),
            "z": _number(r.z),
            "p_value": _number(r.p_value),
            "fdr": _number(r.fdr),
            "adjusted_for": description.covariate if r.adjusted else "",
            "adjusted_z": _number(r.adjusted.z) if r.adjusted else None,
            "adjusted_p_value": (_number(r.adjusted.p_value) if r.adjusted else None),
            "adjusted_fdr": _number(r.adjusted.fdr) if r.adjusted else None,
            "adjusted_strata": r.adjusted.strata if r.adjusted else None,
            "note": r.adjusted_note,
        }
        for r in description.numeric
    ]
    return pl.DataFrame(rows, infer_schema_length=None)


def categorical_table(description: Description) -> pl.DataFrame:
    """One row per set, categorical property and value."""
    rows = []
    for r in description.categorical:
        a = r.adjusted
        rows.append(
            {
                "set": description.sets[r.set_index].label,
                "property": r.prop,
                "value": r.value,
                "n_set_with": r.n_set_with,
                "n_set_measured": r.n_set_measured,
                "share_set": _number(r.share_set),
                "n_reference_with": r.n_reference_with,
                "n_reference_measured": r.n_reference_measured,
                "share_reference": _number(r.share_reference),
                "odds_ratio": _number(r.odds_ratio),
                "ci_lower": _number(r.ci_lower),
                "ci_upper": _number(r.ci_upper),
                "p_value": _number(r.p_value),
                "fdr": _number(r.fdr),
                "adjusted_for": description.covariate if a else "",
                "adjusted_odds_ratio": _number(a.odds_ratio) if a else None,
                "adjusted_ci_lower": _number(a.ci_lower) if a else None,
                "adjusted_ci_upper": _number(a.ci_upper) if a else None,
                "adjusted_p_value": _number(a.p_value) if a else None,
                "adjusted_fdr": _number(a.fdr) if a else None,
                "note": r.adjusted_note,
            },
        )
    return pl.DataFrame(rows, infer_schema_length=None)


def sets_table(description: Description, release: str) -> pl.DataFrame:
    """One row per described set, with its provenance."""
    rows = []
    for given, kept, outside, unmeasured in zip(
        description.inputs,
        description.sets,
        description.outside_background or (0,) * len(description.sets),
        description.not_measured or (0,) * len(description.sets),
        strict=True,
    ):
        rows.append(
            {
                "label": kept.label,
                "name": given.name,
                "column": given.column or "",
                "version_date": given.details.get("update", ""),
                "description": given.details.get("description", ""),
                "doi": given.details.get("doi", ""),
                "genes_total": len(given.genes),
                "genes_outside_background": outside,
                "genes_not_measured": unmeasured,
                "genes_analysed": len(kept.genes),
                "background": description.background,
                "reference": description.reference,
                "database_release": release,
            },
        )
    return pl.DataFrame(rows)


def request_body(
    description: Description,
    properties: list[str] | None = None,
) -> dict[str, object]:
    """The ``POST /api/describe`` body that reproduces ``description``.

    As for Compare: database lists by field name, anything else as its gene
    keys, since the server keeps no state a reproduction could refer to.
    """
    sets: list[dict[str, object]] = []
    for gene_set in description.inputs or description.sets:
        if gene_set.kind == "database" and gene_set.column:
            sets.append({"field": gene_set.column, "label": gene_set.label})
        else:
            sets.append({"label": gene_set.label, "genes": sorted(gene_set.genes)})
    body: dict[str, object] = {
        "sets": sets,
        "background": (
            description.background_spec
            if description.background_spec is not None
            else description.background
        ),
        "adjust_for": list(description.covariate_names),
        "reference": description.reference,
    }
    if properties is not None:
        body["properties"] = properties
    return body
