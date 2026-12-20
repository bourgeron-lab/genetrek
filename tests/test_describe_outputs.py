"""What the Describe tab draws and downloads: ECDF samples, figures, tables.

The numbers themselves are pinned in ``test_describe.py``; here, that the
figures and files show those numbers and the genes they were computed from.
"""

from __future__ import annotations

import io
import json
import zipfile

import numpy as np
import polars as pl
import pytest
from test_describe import FRAME, KIND, LENGTH, LONG, RANDOM, SCORE, run

from genetrek_server.backgrounds import Property
from genetrek_server.services import compare as cmp
from genetrek_server.services import compare_export as export
from genetrek_server.services import compare_figures as figures
from genetrek_server.services import describe as ds
from genetrek_server.services import describe_export as dexport
from genetrek_server.services import describe_figures as dfigures


def _values(keys: frozenset[str], column: str) -> np.ndarray:
    return FRAME.filter(pl.col("id").is_in(list(keys)))[column].drop_nulls().to_numpy()


class TestSamples:
    def test_one_set_draws_exactly_what_was_tested(self):
        description = run()
        set_sample, reference = ds.samples(description, FRAME, "id", LENGTH)
        row = description.numeric[0]
        assert set_sample.values.size == row.n_measured
        assert reference.reference
        assert reference.values.size == row.n_reference
        assert np.median(reference.values) == pytest.approx(row.median_reference)

    def test_several_sets_share_one_reference_without_any_of_them(self):
        description = run((LONG, RANDOM))
        *sets, reference = ds.samples(description, FRAME, "id", LENGTH)
        assert [s.label for s in sets] == ["Long", "Random"]
        every = LONG.genes | RANDOM.genes
        assert reference.values.size == len(FRAME) - len(every)
        assert "without the sets" in reference.label

    def test_whole_background_draws_every_gene(self):
        description = run(reference="whole_background")
        _, reference = ds.samples(description, FRAME, "id", LENGTH)
        assert reference.values.size == len(FRAME)
        assert reference.label == "All"

    def test_unmeasured_genes_are_not_drawn(self):
        description = run(properties=(SCORE,))
        set_sample, _ = ds.samples(description, FRAME, "id", SCORE)
        assert set_sample.values.size == _values(LONG.genes, "score").size == 20


class TestFigures:
    def test_ecdf_has_one_curve_per_sample_reference_first(self):
        drawn = ds.samples(run((LONG, RANDOM)), FRAME, "id", LENGTH)
        figure = dfigures.ecdf_figure(drawn, LENGTH)
        names = [t.name for t in figure.data]
        assert len(names) == 3
        assert names[0].startswith("All, without the sets")
        assert figure.data[0].line.color == dfigures.REFERENCE_COLOUR

    def test_ecdf_is_thinned_but_keeps_its_ends(self):
        values = np.arange(10_000, dtype=float)
        x, y = dfigures.ecdf_points(values)
        assert x.size == dfigures.MAX_POINTS
        assert (x[0], x[-1], y[-1]) == (0, 9_999, 1)

    def test_small_samples_keep_every_point(self):
        x, y = dfigures.ecdf_points(np.array([3.0, 1.0, 2.0]))
        assert list(x) == [1, 2, 3]
        assert list(y) == pytest.approx([1 / 3, 2 / 3, 1])

    @pytest.mark.parametrize(
        ("values", "log"),
        [
            (np.geomspace(100, 1e6, 500), True),  # gene lengths
            (np.linspace(35, 65, 500), False),  # GC content
            (np.linspace(-1, 1, 500), False),  # anything below zero
            (np.r_[0, 0, np.geomspace(0.1, 1e4, 500)], True),  # TPM, a few zeros
            (np.r_[np.zeros(100), np.geomspace(0.1, 1e4, 400)], False),  # many
        ],
    )
    def test_log_axis_only_for_wide_positive_values(self, values, log):
        assert dfigures.use_log_axis([ds.Sample("x", values)]) is log

    def test_export_style_reaches_the_ecdf(self):
        drawn = ds.samples(run(), FRAME, "id", LENGTH)
        figure = dfigures.ecdf_figure(drawn, LENGTH, figures.export_style(89))
        assert figure.layout.width == pytest.approx(figures.mm_to_px(89))
        assert figure.layout.font.family.startswith("Arial")

    def test_shares_figure_draws_every_value_for_every_set(self):
        description = run((LONG, RANDOM), properties=(KIND,))
        figure = dfigures.shares_figure(
            list(description.categorical), description, KIND
        )
        assert len(figure.data) == 3  # reference + two sets
        assert set(figure.data[0].y) == {"a", "b", "c"}

    def test_alt_text_states_each_curve(self):
        drawn = ds.samples(run(), FRAME, "id", LENGTH)
        text = dfigures.ecdf_alt_text(drawn, LENGTH)
        assert "Long: 40 genes" in text
        assert "360 genes" in text


class TestExport:
    def test_numeric_table_matches_the_rows(self):
        description = run((LONG, RANDOM), properties=(LENGTH, SCORE))
        table = dexport.numeric_table(description)
        assert table.height == len(description.numeric) == 4
        assert table["p_value"].to_list() == pytest.approx(
            [r.p_value for r in description.numeric],
        )
        assert set(table["set"]) == {"Long", "Random"}

    def test_categorical_table_has_shares(self):
        description = run(properties=(KIND,))
        table = dexport.categorical_table(description)
        assert table.height == 3
        assert (table["share_set"] <= 1).all()

    def test_sets_table_counts_what_was_analysed(self):
        table = dexport.sets_table(run(), "2026-12-20")
        assert table.row(0, named=True)["genes_analysed"] == 40

    def test_request_body_inlines_visitor_lists(self):
        body = dexport.request_body(run(reference="whole_background"), ["Length"])
        assert body["reference"] == "whole_background"
        assert body["properties"] == ["Length"]
        (only,) = body["sets"]  # type: ignore[misc]
        assert only["genes"] == sorted(LONG.genes)

    def test_bundle_names_the_describe_endpoint(self):
        description = run()
        tables = {"numeric": dexport.numeric_table(description)}
        request = dexport.request_body(description)
        content = export.xlsx_bytes(
            tables, "methods", request=request, endpoint="/api/describe"
        )
        assert content[:2] == b"PK"
        archive = zipfile.ZipFile(
            io.BytesIO(export.zip_bytes(tables, "methods", request=request)),
        )
        assert json.loads(archive.read("request.json")) == request


def test_a_signed_property_has_no_median_ratio():
    """log2(set / rest) of -0.5 against 0.2 is not "minus two and a half times"."""
    keys = [f"K{i}" for i in range(40)]
    frame = pl.DataFrame(
        {"id": keys, "bias": [-1.0 + i / 20 for i in range(40)]},
    )
    prop = Property("Bias", column="bias")
    low = ds.describe(
        [cmp.GeneSet("s", "Low", "Low", "my_list", frozenset(keys[:10]))],
        frozenset(keys),
        frame,
        "id",
        [prop],
        background="All",
    ).numeric[0]
    assert low.median_set < 0 < low.median_reference
    assert np.isnan(low.median_ratio)
    assert not np.isnan(low.rank_biserial)


def test_the_unit_is_not_repeated():
    assert dfigures.axis_title(Property("Length", column="x", unit="bp")) == (
        "Length (bp)"
    )
    named = Property("Brain expression (GTEx max TPM)", column="x", unit="TPM")
    assert dfigures.axis_title(named) == named.name


def test_a_declared_scale_wins_over_the_guess():
    values = np.r_[np.zeros(300), np.geomspace(0.1, 1e4, 200)]
    sample = [ds.Sample("x", values)]
    auto = Property("TPM", column="x")
    log1p = Property("TPM", column="x", unit="TPM", scale="log1p")
    assert dfigures.axis_scale(sample, auto) == "linear"
    figure = dfigures.ecdf_figure(sample, log1p)
    assert figure.data[0].x.max() == pytest.approx(np.log10(1 + 1e4))
    assert figure.layout.xaxis.title.text.startswith("log10(1 + TPM)")
    assert "log10(1 + x)" in dfigures.ecdf_alt_text(sample, log1p)
