"""The rank tests, held to references.

* The crude test is scipy's Mann-Whitney U (asymptotic, tie-corrected, no
  continuity correction), on data with and without ties.
* Van Elteren's stratified test has no implementation in our dependencies (R's
  ``coin`` blocked Wilcoxon weights strata differently), so its definition is
  checked from first principles: its numerator has mean 0 and exactly the
  stated variance under the stratified permutation null, enumerated in full on
  small data with ties; and with one stratum it is the crude test.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from scipy.stats import mannwhitneyu

from genetrek_server.services import ranks

RNG = np.random.default_rng(20261220)


@pytest.mark.parametrize(
    ("n_set", "n_reference", "ties"),
    [(5, 40, False), (30, 300, True), (200, 4000, True), (12, 12, True)],
)
def test_mann_whitney_matches_scipy(n_set: int, n_reference: int, *, ties: bool):
    draw = (
        (lambda n: RNG.integers(0, 15, n).astype(float))
        if ties
        else (lambda n: RNG.normal(size=n))
    )
    a, b = draw(n_set) + 0.5, draw(n_reference)
    result, test = ranks.mann_whitney(a, b)
    reference = mannwhitneyu(a, b, method="asymptotic", use_continuity=False)
    assert result.u == pytest.approx(reference.statistic)
    assert test.p_value == pytest.approx(reference.pvalue, rel=1e-10)


def test_the_sign_of_z_follows_the_set():
    _, higher = ranks.mann_whitney([5, 6, 7], [1, 2, 3, 4])
    _, lower = ranks.mann_whitney([1, 2, 3], [4, 5, 6, 7])
    assert higher.z > 0 > lower.z
    assert higher.p_value == pytest.approx(lower.p_value)


def test_rank_biserial_runs_from_minus_one_to_one():
    up, _ = ranks.mann_whitney([5, 6, 7], [1, 2, 3, 4])
    down, _ = ranks.mann_whitney([1, 2], [3, 4, 5])
    even, _ = ranks.mann_whitney([1, 2], [1, 2])
    assert ranks.rank_biserial(up) == 1
    assert ranks.rank_biserial(down) == -1
    assert ranks.rank_biserial(even) == 0


def test_undefined_tests_are_nan_not_errors():
    _, empty = ranks.mann_whitney([], [1, 2, 3])
    _, tied = ranks.mann_whitney([2, 2], [2, 2, 2])
    assert math.isnan(empty.z)
    assert math.isnan(empty.p_value)
    assert math.isnan(tied.p_value)
    assert math.isnan(ranks.van_elteren([([], [1.0])]).p_value)


def test_van_elteren_with_one_stratum_is_the_crude_test():
    a, b = RNG.normal(0.3, size=40), RNG.normal(size=400)
    _, crude = ranks.mann_whitney(a, b)
    stratified = ranks.van_elteren([(a, b)])
    assert stratified.z == pytest.approx(crude.z)
    assert stratified.p_value == pytest.approx(crude.p_value)
    assert stratified.strata == 1


#: Small strata with ties: (all values in the stratum, how many belong to the set).
STRATA = [
    ([1.0, 2.0, 2.0, 3.0, 5.0, 8.0], 2),
    ([4.0, 4.0, 4.0, 6.0, 7.0], 3),
    ([1.0, 1.0, 9.0, 9.0], 1),
]


def _numerator(choice: tuple[tuple[int, ...], ...]) -> float:
    """Van Elteren's numerator when ``choice`` picks each stratum's set genes."""
    total = 0.0
    for (values, _), picked in zip(STRATA, choice, strict=True):
        chosen = [values[i] for i in picked]
        rest = [values[i] for i in range(len(values)) if i not in picked]
        result = ranks.rank_sum(chosen, rest)
        total += (result.rank_sum - result.expected) / (len(values) + 1)
    return total


def test_van_elteren_moments_are_the_exact_permutation_moments():
    every = list(
        itertools.product(
            *(itertools.combinations(range(len(v)), k) for v, k in STRATA),
        ),
    )
    assert len(every) == 15 * 10 * 4
    numerators = np.array([_numerator(c) for c in every])
    stated = sum(
        ranks.rank_sum(v[:k], v[k:]).variance / (len(v) + 1) ** 2 for v, k in STRATA
    )
    assert numerators.mean() == pytest.approx(0, abs=1e-12)
    # Population variance over the equally likely assignments.
    assert numerators.var() == pytest.approx(stated, rel=1e-12)


def test_van_elteren_weights_strata_by_one_over_n_plus_one():
    # Two strata shifted the same way: equal per-gene weight, so the small
    # stratum is not drowned and the statistic is positive.
    small = ([3.0, 4.0], [1.0, 2.0])
    large = (RNG.normal(0.5, size=50), RNG.normal(size=500))
    test = ranks.van_elteren([small, large])
    assert test.strata == 2
    assert test.z > 0


def test_van_elteren_skips_strata_without_both_samples():
    test = ranks.van_elteren([([], [1.0, 2.0]), ([5.0], []), ([3.0, 4.0], [1.0, 2.0])])
    assert test.strata == 1
