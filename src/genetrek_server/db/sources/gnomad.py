"""Per-gene values from the gnomAD constraint metrics table.

The table has one row per transcript, Ensembl (``ENST``, gene id ``ENSG``) and
RefSeq (``NM_``/``XM_``, gene id the NCBI number). One transcript per gene id is
kept, by the rule ``loeuf`` was built with: the MANE Select transcript, else the
canonical one. RefSeq *model* transcripts (``XM_``, predicted rather than
curated) are never picked: ``loeuf`` has no value from one, and with them nine
genes would gain a value from a predicted transcript. A gene id with neither,
or with two of the deciding kind, keeps nothing rather than an arbitrary row.

Resolution onto the database is left to the caller: Ensembl gene ids first, NCBI
ones only for genes Ensembl did not reach.
"""

from __future__ import annotations

import gzip
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

_KEYS = ("gene", "gene_id", "transcript", "canonical", "mane_select")


def read_constraint(path: Path, columns: Sequence[str]) -> pl.DataFrame:
    """Read the transcript table, keeping ``columns`` as Float64."""
    wanted = [*_KEYS, *columns]
    with gzip.open(path, "rb") as handle:
        frame = pl.read_csv(
            handle.read(),
            separator="\t",
            columns=wanted,
            infer_schema_length=0,
            null_values=["NA", ""],
        )
    return frame.with_columns(pl.col(list(columns)).cast(pl.Float64))


def per_gene(frame: pl.DataFrame) -> pl.DataFrame:
    """One row per gene id: MANE Select, else canonical.

    Returns:
        ``frame``'s columns plus ``id_type`` (``ensg`` or ``ncbi``), unique on
        ``gene_id``.
    """
    flagged = frame.filter(~pl.col("transcript").str.starts_with("XM_")).with_columns(
        mane=pl.col("mane_select") == "true",
        canon=pl.col("canonical") == "true",
    )
    counts = flagged.group_by("gene_id").agg(
        n_mane=pl.col("mane").sum(),
        n_canon=pl.col("canon").sum(),
    )
    picked = flagged.join(counts, on="gene_id").filter(
        pl.when(pl.col("n_mane") > 0)
        .then(pl.col("mane") & (pl.col("n_mane") == 1))
        .otherwise(pl.col("canon") & (pl.col("n_canon") == 1)),
    )
    return picked.drop("mane", "canon", "n_mane", "n_canon").with_columns(
        id_type=pl.when(pl.col("gene_id").str.starts_with("ENSG"))
        .then(pl.lit("ensg"))
        .otherwise(pl.lit("ncbi")),
    )
