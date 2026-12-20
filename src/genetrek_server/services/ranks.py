"""Rank tests for one gene set against its background: crude and stratified.

**Crude**: the Wilcoxon rank-sum (Mann-Whitney) test, by its normal
approximation with the tie correction and no continuity correction -- equal to
``scipy.stats.mannwhitneyu(..., method="asymptotic", use_continuity=False)``,
which ``tests/test_ranks.py`` holds it to. The sets here run from tens to
thousands of genes against a background of thousands, where the exact
distribution and the approximation agree to the digits that get reported.

**Stratified**: van Elteren's test (1960), the rank-sum test combined over
strata of a covariate -- what the Cochran-Mantel-Haenszel test is to Compare's
2x2 tables. Ranks are taken within each stratum and each stratum's rank-sum
deviation is weighted by ``1 / (N_s + 1)``, which makes the weights roughly
equal per *gene* rather than per stratum (the locally most powerful choice
when the shift is the same in every stratum). So the question it answers is
"is the set higher than background genes of the same covariate stratum?".
No library in our dependencies implements it; the tests check that its mean
and variance are the exact moments of the stratified permutation distribution,
by enumeration, and that it reduces to the crude test with one stratum.

Reference: van Elteren PH (1960). On the combination of independent two-sample
tests of Wilcoxon. Bull Int Stat Inst 37:351-361.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from scipy import special, stats

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


@dataclass(frozen=True)
class RankSum:
    """One two-sample rank sum, with its null mean and tie-corrected variance."""

    n_set: int
    n_reference: int
    #: Sum of the set's mid-ranks in the pooled sample.
    rank_sum: float
    expected: float
    variance: float

    @property
    def u(self) -> float:
        """Mann-Whitney U of the set: pairs (set, reference) where the set is higher."""
        return self.rank_sum - self.n_set * (self.n_set + 1) / 2


@dataclass(frozen=True)
class RankTest:
    """A rank test of a set against a reference sample."""

    #: Standardised statistic: positive when the set's values are higher.
    z: float
    #: Two-sided p-value from the normal approximation.
    p_value: float
    #: Strata that contributed (both samples present, not all tied). 1 when crude.
    strata: int


def rank_sum(
    set_values: Sequence[float] | np.ndarray,
    reference: Sequence[float] | np.ndarray,
) -> RankSum:
    """The set's rank sum in the pooled sample, its null mean and variance.

    Variance with the tie correction: ``n1 n2 / 12 * ((N + 1) - sum(t^3 - t) /
    (N (N - 1)))`` over the tie groups ``t`` of the pooled sample.
    """
    a = np.asarray(set_values, dtype=float)
    b = np.asarray(reference, dtype=float)
    n1, n2 = a.size, b.size
    n = n1 + n2
    if n1 == 0 or n2 == 0:
        return RankSum(n1, n2, 0.0, 0.0, 0.0)
    pooled = np.concatenate([a, b])
    ranks = stats.rankdata(pooled)
    _, counts = np.unique(pooled, return_counts=True)
    ties = float(np.sum(counts.astype(float) ** 3 - counts))
    variance = n1 * n2 / 12 * ((n + 1) - ties / (n * (n - 1)))
    return RankSum(
        n_set=n1,
        n_reference=n2,
        rank_sum=float(ranks[:n1].sum()),
        expected=n1 * (n + 1) / 2,
        variance=variance,
    )


def _two_sided(z: float) -> float:
    # 2 * (1 - Phi(|z|)) = erfc(|z| / sqrt 2), exact in the far tail.
    return float(special.erfc(abs(z) / math.sqrt(2)))


def mann_whitney(
    set_values: Sequence[float] | np.ndarray,
    reference: Sequence[float] | np.ndarray,
) -> tuple[RankSum, RankTest]:
    """The crude test. ``z`` and ``p_value`` are NaN when undefined (an empty
    sample, or every value tied)."""
    result = rank_sum(set_values, reference)
    if result.variance <= 0:
        return result, RankTest(math.nan, math.nan, 0)
    z = (result.rank_sum - result.expected) / math.sqrt(result.variance)
    return result, RankTest(z, _two_sided(z), 1)


def rank_biserial(result: RankSum) -> float:
    """``2U / (n1 n2) - 1``: from -1 (every set value lower) to 1 (every one higher).

    The probability that a set gene outranks a reference gene, rescaled so 0
    means no difference. NaN for an empty sample.
    """
    pairs = result.n_set * result.n_reference
    return 2 * result.u / pairs - 1 if pairs else math.nan


def van_elteren(
    strata: Iterable[tuple[Sequence[float] | np.ndarray, Sequence[float] | np.ndarray]],
) -> RankTest:
    """The stratified test over ``(set values, reference values)`` per stratum.

    ``Z = sum w_s (W_s - E_s) / sqrt(sum w_s^2 V_s)`` with ``w_s = 1 / (N_s + 1)``.
    A stratum with no set gene, no reference gene, or only ties has zero
    variance and contributes nothing.
    """
    numerator = 0.0
    variance = 0.0
    used = 0
    for set_values, reference in strata:
        result = rank_sum(set_values, reference)
        if result.variance <= 0:
            continue
        weight = 1 / (result.n_set + result.n_reference + 1)
        numerator += weight * (result.rank_sum - result.expected)
        variance += weight**2 * result.variance
        used += 1
    if variance <= 0:
        return RankTest(math.nan, math.nan, 0)
    z = numerator / math.sqrt(variance)
    return RankTest(z, _two_sided(z), used)
