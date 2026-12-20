"""The readers behind the gene-structure, GC and mutability columns.

GENCODE transcript structure, base composition from a FASTA, and the gnomAD
transcript pick -- all on small synthetic files, offline.
"""

from __future__ import annotations

import gzip
from typing import TYPE_CHECKING

import polars as pl
import pytest

from genetrek_server.db.sources import gencode, gnomad, local, sequence

if TYPE_CHECKING:
    from pathlib import Path


# ------------------------------------------------------------------ GENCODE


def _line(feature: str, start: int, end: int, attrs: str, chrom: str = "chr1") -> str:
    return f"{chrom}\tHAVANA\t{feature}\t{start}\t{end}\t.\t+\t.\t{attrs}"


def _attrs(gene: str, tx: str, kind: str = "protein_coding", *, mane: bool = False):
    tag = ' tag "MANE_Select";' if mane else ""
    return f'gene_id "{gene}"; transcript_id "{tx}"; transcript_type "{kind}";{tag}'


GTF = [
    "##description: test",
    # Gene A: a MANE transcript (2 exons, CDS 3 + 6 bp) and a second coding one.
    _line("gene", 1, 500, 'gene_id "ENSG00000000001.4";'),
    _line("transcript", 100, 400, _attrs("ENSG00000000001.4", "ENST1.1", mane=True)),
    _line("exon", 100, 149, _attrs("ENSG00000000001.4", "ENST1.1", mane=True)),
    _line("CDS", 147, 149, _attrs("ENSG00000000001.4", "ENST1.1", mane=True)),
    _line("exon", 301, 400, _attrs("ENSG00000000001.4", "ENST1.1", mane=True)),
    _line("CDS", 301, 306, _attrs("ENSG00000000001.4", "ENST1.1", mane=True)),
    _line("stop_codon", 307, 309, _attrs("ENSG00000000001.4", "ENST1.1", mane=True)),
    _line("transcript", 100, 500, _attrs("ENSG00000000001.4", "ENST2.1")),
    _line("exon", 100, 500, _attrs("ENSG00000000001.4", "ENST2.1")),
    # Gene B: a lncRNA, no MANE transcript.
    _line("transcript", 1, 50, _attrs("ENSG00000000002.1", "ENST3.1", "lncRNA")),
    _line("exon", 1, 50, _attrs("ENSG00000000002.1", "ENST3.1", "lncRNA")),
    # Gene C: the reference carries a LoF allele; its MANE is on a patch, where
    # the gene has another id.
    _line(
        "transcript",
        1,
        90,
        _attrs("ENSG00000000003.1", "ENST4.1", "protein_coding_LoF"),
    ),
    _line(
        "transcript",
        1,
        9,
        _attrs("ENSG00000000009.1", "ENST5.1", mane=True),
        chrom="MU273385.1",
    ),
    _line(
        "exon",
        1,
        9,
        _attrs("ENSG00000000009.1", "ENST5.1", mane=True),
        chrom="MU273385.1",
    ),
    _line(
        "CDS",
        1,
        6,
        _attrs("ENSG00000000009.1", "ENST5.1", mane=True),
        chrom="MU273385.1",
    ),
    # Gene A's chrY PAR copy: skipped, it would double gene A.
    _line(
        "transcript",
        100,
        400,
        _attrs("ENSG00000000001.4_PAR_Y", "ENST1.1_PAR_Y", mane=True),
        chrom="chrY",
    ),
]


@pytest.fixture
def structure() -> gencode.Structure:
    return gencode.gene_structure(GTF)


def test_structure_reads_each_mane_transcript(structure):
    mane = {row["transcript_id"]: row for row in structure.mane.iter_rows(named=True)}
    assert set(mane) == {"ENST1.1", "ENST5.1"}
    a = mane["ENST1.1"]
    assert (a["ensg"], a["chrom"], a["length"], a["exons"]) == (
        "ENSG00000000001",
        "1",
        150,
        2,
    )
    # The stop codon is its own feature, so the CDS is 3 x the protein.
    assert a["cds_length"] == 9


def test_structure_keeps_a_mane_transcript_on_a_patch(structure):
    patch = structure.mane.filter(pl.col("transcript_id") == "ENST5.1").row(
        0, named=True
    )
    assert patch["chrom"] == "MU273385.1"
    assert patch["cds_length"] == 6


def test_structure_counts_coding_transcripts_including_lof(structure):
    coding = dict(structure.coding.rows())
    assert coding["ENSG00000000001"] == 2
    assert coding["ENSG00000000002"] == 0
    assert coding["ENSG00000000003"] == 1


def test_structure_skips_the_par_y_copy(structure):
    assert structure.coding["ensg"].is_unique().all()
    assert "ENST1.1_PAR_Y" not in structure.mane["transcript_id"].to_list()


def test_structure_returns_the_cds_segments_without_chr(structure):
    assert structure.segments.sort("transcript_id", "start").rows() == [
        ("ENST1.1", "1", 147, 149),
        ("ENST1.1", "1", 301, 306),
        ("ENST5.1", "MU273385.1", 1, 6),
    ]


def test_local_lines_reads_gzip_and_plain_alike(tmp_path: Path):
    text = "a\nb\n"
    plain, packed = tmp_path / "x.txt", tmp_path / "x.txt.gz"
    plain.write_text(text)
    packed.write_bytes(gzip.compress(text.encode()))
    assert list(local.lines(plain)) == list(local.lines(packed)) == ["a", "b"]


# ------------------------------------------------------------------ sequence

FASTA = ">chr1 1\nACGTNNgcGC\nAT\n>chrM\nGGGG\n>chr1_KI270706v1_random\nCCCC\n"


@pytest.fixture(params=["plain", "gzip"])
def fasta(request, tmp_path: Path) -> Path:
    path = tmp_path / "genome.fa"
    if request.param == "gzip":
        path = path.with_suffix(".fa.gz")
        path.write_bytes(gzip.compress(FASTA.encode()))
    else:
        path.write_text(FASTA)
    return path


def test_iter_fasta_upper_cases_and_strips_chr(fasta: Path):
    records = dict(sequence.iter_fasta(fasta))
    assert records["1"] == b"ACGTNNGCGCAT"
    assert records["M"] == b"GGGG"
    assert "1_KI270706v1_random" in records


def test_count_bases_leaves_n_out_of_both_counts():
    assert sequence.count_bases(b"ACGTNNGCGCAT", 1, 12) == (6, 10)


def test_count_bases_clips_a_window_to_the_chromosome():
    assert sequence.count_bases(b"GGCCAA", -49, 56) == (4, 6)
    assert sequence.count_bases(b"GGCCAA", 10, 20) == (0, 0)


def test_base_counts_sums_a_keys_segments_and_omits_unknown_chromosomes(
    fasta: Path,
):
    intervals = pl.DataFrame(
        {
            "key": ["a", "a", "m", "z"],
            "chrom": ["1", "1", "M", "22"],
            "start": [1, 7, 1, 1],
            "end": [4, 10, 4, 5],
        },
    )
    counts = sequence.base_counts(fasta, intervals).sort("key")
    assert counts.rows() == [("a", 2 + 4, 4 + 4), ("m", 4, 4)]
    percent = counts.with_columns(gc=sequence.gc_percent())["gc"].to_list()
    assert percent == [75.0, 100.0]


def test_gc_percent_is_null_without_any_acgt():
    frame = pl.DataFrame({"gc": [0], "acgt": [0]})
    assert frame.select(sequence.gc_percent()).item() is None


# ------------------------------------------------------------------ gnomAD


def _constraint(rows: list[tuple[str, str, str, str, float]]) -> pl.DataFrame:
    return pl.DataFrame(
        rows,
        schema=["gene_id", "transcript", "canonical", "mane_select", "lof.mu"],
        orient="row",
    ).with_columns(gene=pl.col("gene_id"))


def test_per_gene_prefers_mane_then_canonical():
    picked = gnomad.per_gene(
        _constraint(
            [
                ("ENSG1", "ENST_a", "true", "false", 1.0),
                ("ENSG1", "ENST_b", "false", "true", 2.0),
                ("ENSG2", "ENST_c", "true", "false", 3.0),
                ("ENSG2", "ENST_d", "false", "false", 4.0),
            ],
        ),
    ).sort("gene_id")
    assert picked["lof.mu"].to_list() == [2.0, 3.0]
    assert picked["id_type"].to_list() == ["ensg", "ensg"]


def test_per_gene_never_picks_a_refseq_model_transcript():
    picked = gnomad.per_gene(
        _constraint(
            [
                ("26231", "XM_041680696.1", "true", "false", 1.0),
                ("29974", "NM_001198818.2", "true", "false", 2.0),
            ],
        ),
    )
    assert picked["gene_id"].to_list() == ["29974"]
    assert picked["id_type"].to_list() == ["ncbi"]


def test_per_gene_refuses_two_canonical_transcripts():
    picked = gnomad.per_gene(
        _constraint(
            [
                ("ENSG3", "ENST_e", "true", "false", 1.0),
                ("ENSG3", "ENST_f", "true", "false", 2.0),
            ],
        ),
    )
    assert picked.is_empty()
