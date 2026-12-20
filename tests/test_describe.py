"""The Describe service: sets against their background, property by property."""

from __future__ import annotations

import datetime as dt
import math

import numpy as np
import polars as pl
import pytest

from genetrek_server.backgrounds import Covariate, Property
from genetrek_server.services import compare as cmp
from genetrek_server.services import describe as ds
from genetrek_server.services import ranks
from genetrek_server.services.enrichment import fisher_2x2

N = 400
KEYS = [f"G{i:03d}" for i in range(N)]
RNG = np.random.default_rng(7)

FRAME = pl.DataFrame(
    {
        "id": KEYS,
        # Larger for the first 40 genes, which make up the "long" set.
        "length": [float(3000 + i if i < 40 else i) for i in range(N)],
        # Measured for half the genes only: null is "not measured".
        "score": [float(RNG.normal()) if i % 2 else None for i in range(N)],
        "kind": [
            "a" if i % 4 == 0 else ("b" if i % 4 in (1, 2) else "c") for i in range(N)
        ],
        "start": [1_000 * i for i in range(N)],
        "end": [1_000 * i + 100 + (5_000 if i < 40 else i) for i in range(N)],
        "flag": [i < 40 for i in range(N)],
    },
)
LENGTH = Property("Length", column="length")
SCORE = Property("Score", column="score")
KIND = Property("Kind", column="kind", kind="categorical")
SPAN = Property("Span", span="GRCh38", span_columns=("start", "end"))
BACKGROUND = frozenset(KEYS)
LONG = cmp.GeneSet("s0", "Long", "Long genes", "my_list", frozenset(KEYS[:40]))
RANDOM = cmp.GeneSet(
    "s1",
    "Random",
    "Random genes",
    "my_list",
    frozenset(RNG.choice(KEYS, 60, replace=False)),
)


def run(
    sets: tuple[cmp.GeneSet, ...] = (LONG,),
    properties: tuple[Property, ...] = (LENGTH,),
    **kwargs: object,
) -> ds.Description:
    return ds.describe(
        list(sets),
        BACKGROUND,
        FRAME,
        "id",
        list(properties),
        background="All",
        **kwargs,
    )


def test_a_numeric_row_is_the_rank_test_against_the_rest_of_the_background():
    row = run().numeric[0]
    inside = FRAME.filter(pl.col("id").is_in(list(LONG.genes)))["length"].to_numpy()
    outside = FRAME.filter(~pl.col("id").is_in(list(LONG.genes)))["length"].to_numpy()
    rank_sum, test = ranks.mann_whitney(inside, outside)
    assert (row.n_set, row.n_measured, row.n_reference) == (40, 40, 360)
    assert row.p_value == pytest.approx(test.p_value)
    assert row.rank_biserial == pytest.approx(ranks.rank_biserial(rank_sum)) == 1
    assert row.median_set == pytest.approx(np.median(inside))
    assert row.median_ratio == pytest.approx(np.median(inside) / np.median(outside))


def test_the_whole_background_keeps_the_set_in_the_reference():
    without = run().numeric[0]
    whole = run(reference="whole_background").numeric[0]
    assert whole.n_reference == N == without.n_reference + 40
    assert whole.p_value > without.p_value  # the conservative choice


def test_a_gene_without_a_value_is_left_out_of_that_property_only():
    description = run(sets=(RANDOM,), properties=(LENGTH, SCORE))
    length, score = description.numeric
    assert length.n_measured == 60
    assert score.n_measured == sum(1 for g in RANDOM.genes if int(g[1:]) % 2)
    assert score.n_reference == N // 2 - score.n_measured
    assert description.universe_size == N


def test_a_partially_measured_database_set_shrinks_the_universe():
    measured = frozenset(KEYS[:200])
    partial = cmp.GeneSet(
        "db:x",
        "X",
        "X",
        "database",
        frozenset(KEYS[:10]),
        column="x",
        measured=measured,
    )
    description = run(sets=(partial,))
    assert description.universe_size == 200
    assert description.restricted_by == ("X",)
    assert description.numeric[0].n_reference == 190


def test_each_value_of_a_categorical_property_is_a_fisher_test():
    description = run(sets=(LONG,), properties=(KIND,))
    rows = {r.value: r for r in description.categorical}
    # Most frequent value first.
    assert [r.value for r in description.categorical] == ["b", "a", "c"]
    a = rows["a"]
    assert (a.n_set_with, a.n_set_measured) == (10, 40)
    assert (a.n_reference_with, a.n_reference_measured) == (90, 360)
    expected = fisher_2x2(10, 30, 90, 270)
    assert a.p_value == pytest.approx(expected.p_value)
    assert a.odds_ratio == pytest.approx(expected.odds_ratio)
    assert a.share_set == pytest.approx(0.25)


def test_fdr_runs_over_all_numeric_rows_together():
    description = run(sets=(LONG, RANDOM), properties=(LENGTH, SCORE))
    p = [r.p_value for r in description.numeric]
    assert [r.fdr for r in description.numeric] == pytest.approx(
        cmp.benjamini_hochberg(p)
    )


SIZE_DECILE = Covariate("Length decile", column="length", bins=5)
SPAN_DECILE = Covariate(
    "Span decile", span="GRCh38", bins=5, span_columns=("start", "end")
)


def strata(covariate: Covariate) -> dict[str, str]:
    return cmp.strata_for(FRAME, "id", covariate.expr(), covariate.bins)


def test_adjusted_results_use_van_elteren_within_the_strata():
    description = run(
        sets=(RANDOM,),
        properties=(SCORE,),
        strata=strata(SIZE_DECILE),
        covariates=[SIZE_DECILE],
    )
    row = description.numeric[0]
    assert row.adjusted is not None
    assert row.adjusted.strata == 5
    assert description.covariate == "Length decile"


def test_a_property_that_is_the_covariate_gets_no_adjusted_result():
    description = run(
        sets=(RANDOM,),
        properties=(LENGTH, SPAN, SCORE),
        strata=strata(SPAN_DECILE),
        covariates=[SPAN_DECILE],
    )
    length, span, score = description.numeric
    assert span.adjusted is None
    assert "circular" in span.adjusted_note
    assert length.adjusted is not None  # a column, not the span
    assert score.adjusted is not None
    assert any("Span is not adjusted" in n for n in description.notes)


def test_a_set_cut_from_the_covariate_gets_no_adjusted_results():
    cut = cmp.GeneSet(
        "db:length", "Cut", "Cut", "database", frozenset(KEYS[:40]), column="length"
    )
    description = run(
        sets=(cut, RANDOM),
        properties=(SCORE,),
        strata=strata(SIZE_DECILE),
        covariates=[SIZE_DECILE],
    )
    cut_row, random_row = description.numeric
    assert cut_row.adjusted is None
    assert "defined from length" in cut_row.adjusted_note
    assert random_row.adjusted is not None


def test_a_set_the_covariate_largely_determines_keeps_a_caveat():
    deciles = Covariate("Length decile", column="length", bins=10)
    description = run(
        sets=(LONG,),
        properties=(SCORE,),
        strata=strata(deciles),
        covariates=[deciles],
    )
    row = description.numeric[0]
    # LONG is the whole top length decile: 100% of it in a stratum it fills.
    assert row.adjusted is not None
    assert "largely determines" in row.adjusted_note


def test_a_small_set_gets_a_note():
    tiny = cmp.GeneSet("t", "Tiny", "Tiny", "my_list", frozenset(KEYS[:3]))
    assert any("only 3 genes" in n for n in run(sets=(tiny,)).notes)


def test_the_number_of_sets_and_the_reference_are_checked():
    with pytest.raises(ValueError, match="between 1 and 5"):
        run(sets=())
    with pytest.raises(ValueError, match="reference"):
        run(reference="everything")


def test_an_empty_property_gives_nan_not_an_error():
    nothing = Property("Nothing", column="score")
    odd = cmp.GeneSet("e", "Even", "Even", "my_list", frozenset(KEYS[0:10:2]))
    row = run(sets=(odd,), properties=(nothing,)).numeric[0]
    assert row.n_measured == 0
    assert math.isnan(row.p_value)
    assert math.isnan(row.median_set)


def test_methods_text_names_the_tests_and_the_reference():
    description = run(
        sets=(RANDOM,),
        properties=(SCORE, KIND),
        strata=strata(SIZE_DECILE),
        covariates=[SIZE_DECILE],
    )
    text = ds.methods_text(
        description,
        release="20260918",
        background_definition="all genes in the database",
        covariate_definition="5 quantile bins of length",
        properties=[SCORE, KIND],
        today=dt.date(2026, 12, 20),
    )
    for phrase in (
        "Wilcoxon rank-sum",
        "Fisher's exact test",
        "van Elteren",
        "outside the set",
        "Benjamini-Hochberg",
        "20260918",
    ):
        assert phrase in text
