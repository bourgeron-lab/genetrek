"""Base composition of genomic intervals, from a reference FASTA.

Built for GC content: the share of G and C among the A, C, G and T bases of an
interval. Ambiguous bases (``N`` and the few IUPAC codes in GRCh38) count in
neither the numerator nor the denominator, so a gap does not dilute a value.

The FASTA is streamed once, one chromosome in memory at a time (~250 MB for
chr1), and every interval on that chromosome is counted before it is dropped.
"""

from __future__ import annotations

import gzip
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_GZIP_MAGIC = b"\x1f\x8b"

#: Column layout of :func:`base_counts`.
COUNTS_SCHEMA: dict[str, pl.DataType] = {
    "key": pl.String(),
    "gc": pl.Int64(),
    "acgt": pl.Int64(),
}


def chrom_name(header: str) -> str:
    """The chromosome name a FASTA header stands for, in the database's style.

    ``>chr1 1`` -> ``1``, ``>chrM`` -> ``M``: the ``chr`` prefix goes, as it does
    for the GTF and the database's ``grch38_chr``.
    """
    return header.removeprefix(">").split()[0].removeprefix("chr")


def iter_fasta(path: Path) -> Iterator[tuple[str, bytes]]:
    """Yield ``(chromosome, upper-cased sequence)`` for each record of a FASTA."""
    with path.open("rb") as probe:
        compressed = probe.read(2) == _GZIP_MAGIC
    opener = gzip.open if compressed else open
    name: str | None = None
    chunks: list[bytes] = []
    with opener(path, "rb") as handle:
        for line in handle:
            if line.startswith(b">"):
                if name is not None:
                    yield name, b"".join(chunks).upper()
                name = chrom_name(line.decode("ascii"))
                chunks = []
            else:
                chunks.append(line.rstrip())
    if name is not None:
        yield name, b"".join(chunks).upper()


def count_bases(sequence: bytes, start: int, end: int) -> tuple[int, int]:
    """``(G + C, A + C + G + T)`` over 1-based inclusive ``[start, end]``.

    The interval is clipped to the sequence, so a window reaching past a
    chromosome end counts only the bases that exist.
    """
    lo = max(start, 1) - 1
    hi = min(end, len(sequence))
    if hi <= lo:
        return 0, 0
    gc = sequence.count(b"G", lo, hi) + sequence.count(b"C", lo, hi)
    at = sequence.count(b"A", lo, hi) + sequence.count(b"T", lo, hi)
    return gc, gc + at


def base_counts(fasta: Path, intervals: pl.DataFrame) -> pl.DataFrame:
    """Sum G+C and A+C+G+T over each key's intervals.

    Args:
        fasta: A reference FASTA, gzip or not.
        intervals: ``key``, ``chrom``, ``start``, ``end`` (1-based, inclusive).
            A key may have several rows (a CDS's exons); they are summed.

    Returns:
        One row per key with at least one interval on a chromosome of the FASTA
        (:data:`COUNTS_SCHEMA`). A key whose chromosomes are all absent is left
        out, so it stays "not measured" downstream.
    """
    by_chrom = {
        chrom: group.select("key", "start", "end").rows()
        for (chrom,), group in intervals.drop_nulls(["chrom", "start", "end"]).group_by(
            "chrom"
        )
    }
    totals: dict[str, list[int]] = {}
    for chrom, sequence in iter_fasta(fasta):
        for key, start, end in by_chrom.get(chrom, ()):
            gc, acgt = count_bases(sequence, start, end)
            entry = totals.setdefault(key, [0, 0])
            entry[0] += gc
            entry[1] += acgt
    return pl.DataFrame(
        [(key, gc, acgt) for key, (gc, acgt) in totals.items()],
        schema=COUNTS_SCHEMA,
        orient="row",
    )


def gc_percent() -> pl.Expr:
    """GC content in percent, over a :func:`base_counts` frame; null with no A/C/G/T."""
    return (
        pl.when(pl.col("acgt") > 0)
        .then(100 * pl.col("gc") / pl.col("acgt"))
        .otherwise(None)
    )
