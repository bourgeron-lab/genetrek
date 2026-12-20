"""Describing gene sets: how each set differs from its background, property by property.

Pure: sets in, numbers out. No UI, no I/O. The same foundations as
:mod:`genetrek_server.services.compare`, so the two views cannot disagree on
which genes they count:

* **One joint universe**: the background, less the genes some set did not
  measure (:func:`~genetrek_server.services.compare.effective_universe`).
* **The reference** a set is compared with is that universe *without the set*
  by default, so the two samples are independent, as the rank test assumes.
  ``whole_background`` keeps the set's genes in the reference too -- what many
  papers do -- at the cost of a conservative test, more so as the set grows.
* **Null is "not measured"**: a gene with no value for a property is left out
  of that property only, and the counts say how many were measured.
* **Crude and adjusted side by side**, as in Compare. A numeric property is
  tested by Wilcoxon rank-sum, then by van Elteren's stratified version within
  the covariate's strata (:mod:`genetrek_server.services.ranks`); each value of a
  categorical property by Fisher's exact test, then Mantel-Haenszel.
* **The covariate guard**: a property that *is* the covariate, or is derived
  from it, gets no adjusted result (gene length adjusted for gene length says
  nothing), and neither does a set cut from the covariate; a set the covariate
  largely determines keeps its adjusted results with a caveat.

FDR (Benjamini-Hochberg) runs over one family per kind of test: every numeric
row of the panel (all sets x all numeric properties), and every value of one
categorical property (all sets x all values). Crude and adjusted p-values are
separate families, as in Compare: they answer different questions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import polars as pl

from genetrek_server.services import compare as cmp
from genetrek_server.services import ranks
from genetrek_server.services.enrichment import fisher_2x2
from genetrek_server.services.odds import mantel_haenszel

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date

    from genetrek_server.backgrounds import Covariate, Property
    from genetrek_server.schema import FieldMeta

#: Fewest and most sets one description takes: one set is the point; past five
#: an ECDF with the background is too crowded to read.
MIN_SETS = 1
MAX_SETS = 5
#: A set with fewer measured genes than this gets a note: its medians and
#: p-values rest on very few values.
FEW_GENES = 10

#: A Mantel-Haenszel result: odds ratio, CI lower, CI upper, p-value, strata.
_Adjusted = tuple[float, float, float, float, int]

Reference = Literal["background_without_set", "whole_background"]
REFERENCES: tuple[Reference, ...] = ("background_without_set", "whole_background")


@dataclass(frozen=True)
class AdjustedRank:
    """A numeric property re-tested within the covariate's strata (van Elteren)."""

    z: float
    p_value: float
    fdr: float
    #: Strata with set and reference genes, which contributed.
    strata: int


@dataclass(frozen=True)
class NumericResult:
    """One set against its reference on one numeric property."""

    set_index: int
    prop: str
    #: The set's genes in the analysed universe, and how many have a value.
    n_set: int
    n_measured: int
    #: Reference genes with a value.
    n_reference: int
    median_set: float
    median_reference: float
    #: median_set / median_reference; NaN unless both medians are positive.
    median_ratio: float
    #: From -1 (every set value lower) to 1 (every one higher); 0 = no shift.
    rank_biserial: float
    z: float
    p_value: float
    fdr: float
    adjusted: AdjustedRank | None = None
    #: Why there is no adjusted result although one was asked for, or a caveat
    #: on the one given. ``""`` otherwise.
    adjusted_note: str = ""


@dataclass(frozen=True)
class CategoryResult:
    """One set against its reference on one value of a categorical property."""

    set_index: int
    prop: str
    value: str
    #: Set genes with this value, and set genes with any value.
    n_set_with: int
    n_set_measured: int
    n_reference_with: int
    n_reference_measured: int
    odds_ratio: float
    ci_lower: float
    ci_upper: float
    p_value: float
    fdr: float
    adjusted: cmp.AdjustedStat | None = None
    adjusted_note: str = ""

    @property
    def share_set(self) -> float:
        return (
            self.n_set_with / self.n_set_measured if self.n_set_measured else math.nan
        )

    @property
    def share_reference(self) -> float:
        n = self.n_reference_measured
        return self.n_reference_with / n if n else math.nan


@dataclass(frozen=True)
class Description:
    """Every set, described against one background."""

    #: The sets, restricted to the analysed universe.
    sets: tuple[cmp.GeneSet, ...]
    #: The sets as given: what reproduces this description.
    inputs: tuple[cmp.GeneSet, ...]
    background: str
    background_size: int
    #: Genes in the analysed universe: the background, measured by every set.
    universe_size: int
    reference: Reference
    numeric: tuple[NumericResult, ...]
    categorical: tuple[CategoryResult, ...]
    #: Per set: genes outside the background / inside it but not measured.
    outside_background: tuple[int, ...] = ()
    not_measured: tuple[int, ...] = ()
    restricted_by: tuple[str, ...] = ()
    #: The covariate label (``"LOEUF decile"``, or two joined by `` + ``).
    covariate: str = ""
    covariate_names: tuple[str, ...] = ()
    #: One sentence per thing the reader should know (guard, small sets...).
    notes: tuple[str, ...] = ()
    background_spec: str | Mapping[str, object] | None = None
    #: The analysed universe's gene keys (``universe_size`` of them).
    universe: frozenset[str] = frozenset()


# -- the covariate guard -----------------------------------------------------------


def property_is_covariate(
    prop: Property,
    covariates: Sequence[Covariate],
    fields: Mapping[str, FieldMeta],
) -> str:
    """The covariate a property is, or descends from, by name; ``""`` if none.

    A span is the covariate when it spans the same assembly; a column when it
    is the covariate's column or has it in its ``derived_from`` lineage.
    """
    for covariate in covariates:
        if prop.span and prop.span == covariate.span:
            return covariate.name
        if prop.column and covariate.column:
            lineage = {prop.column, *cmp.ancestors(prop.column, fields)}
            if covariate.column in lineage:
                return covariate.name
    return ""


def _guard(
    sets: Sequence[cmp.GeneSet],
    groups: Mapping[str, frozenset[str]],
    *,
    covariate: str,
    defined: Mapping[int, str],
) -> tuple[dict[int, str], dict[int, str]]:
    """Sets whose adjusted results are withheld, and sets that get a caveat.

    The rule of :mod:`compare`'s guard, in this view's words.
    """
    if not groups:
        return {}, {}
    withheld = {
        i: (
            f"{sets[i].label} is defined from {column}, which the adjustment for "
            f"{covariate} stratifies on: adjusting it would be circular, so it has "
            f"no adjusted results"
        )
        for i, column in defined.items()
    }
    caveats: dict[int, str] = {}
    for i, gene_set in enumerate(sets):
        if i in withheld:
            continue
        share = cmp.filled_share(gene_set.genes, groups)
        if share >= cmp.DETERMINED_SHARE:
            caveats[i] = (
                f"{covariate} largely determines {gene_set.label}: {share:.0%} of "
                f"its genes are in strata it fills, so its adjusted results rest "
                f"on the remaining strata"
            )
    return withheld, caveats


# -- the computation ---------------------------------------------------------------


@dataclass(frozen=True)
class _Values:
    """One property over the analysed universe: the genes with a value."""

    keys: np.ndarray
    values: np.ndarray
    strata: np.ndarray | None


def _values(
    frame: pl.DataFrame,
    key: str,
    prop: Property,
    universe: frozenset[str],
    strata: Mapping[str, str] | None,
) -> _Values:
    measured = (
        frame.select(pl.col(key).cast(pl.String).alias("_key"), prop.expr().alias("_v"))
        .filter(pl.col("_key").is_in(list(universe)))
        .drop_nulls("_v")
    )
    if prop.kind == "numeric":
        measured = measured.filter(pl.col("_v").is_not_nan())
    keys = measured["_key"].to_numpy()
    groups = (
        np.array([strata.get(k, "none") for k in keys], dtype=object)
        if strata is not None
        else None
    )
    return _Values(keys, measured["_v"].to_numpy(), groups)


def _median(values: np.ndarray) -> float:
    return float(np.median(values)) if values.size else math.nan


def _split(
    data: _Values,
    genes: frozenset[str],
    reference: Reference,
) -> tuple[np.ndarray, np.ndarray]:
    """Masks of the set's genes and of the reference's, over ``data``."""
    # A set lookup per key, not np.isin: the keys are an object array, which
    # np.isin sorts on every call (about 0.15 s on the real database, and a
    # request makes one call per set, property and category value).
    in_set = np.fromiter((k in genes for k in data.keys), bool, data.keys.size)
    in_reference = (
        ~in_set if reference == "background_without_set" else np.ones_like(in_set)
    )
    return in_set, in_reference


def _numeric(
    data: _Values,
    genes: frozenset[str],
    reference: Reference,
    *,
    adjust: bool,
) -> tuple[dict[str, Any], ranks.RankTest | None]:
    in_set, in_reference = _split(data, genes, reference)
    a, b = data.values[in_set], data.values[in_reference]
    rank_sum, test = ranks.mann_whitney(a, b)
    median_reference = _median(b)
    row: dict[str, Any] = {
        "n_measured": int(a.size),
        "n_reference": int(b.size),
        "median_set": _median(a),
        "median_reference": median_reference,
        # A ratio means something for a positive quantity only: a log2 bias
        # or a score centred on 0 has no "twice as large".
        "median_ratio": (
            _median(a) / median_reference
            if _median(a) > 0 and median_reference > 0
            else math.nan
        ),
        "rank_biserial": ranks.rank_biserial(rank_sum),
        "z": test.z,
        "p_value": test.p_value,
    }
    adjusted = None
    if adjust and data.strata is not None:
        adjusted = ranks.van_elteren(
            (
                data.values[in_set & (data.strata == s)],
                data.values[in_reference & (data.strata == s)],
            )
            for s in np.unique(data.strata)
        )
    return row, adjusted


def _categorical(
    data: _Values,
    genes: frozenset[str],
    reference: Reference,
    value: str,
    *,
    adjust: bool,
) -> tuple[dict[str, Any], _Adjusted | None]:
    in_set, in_reference = _split(data, genes, reference)
    has = data.values == value
    a, n_a = int((in_set & has).sum()), int(in_set.sum())
    c, n_c = int((in_reference & has).sum()), int(in_reference.sum())
    fisher = fisher_2x2(a, n_a - a, c, n_c - c)
    row: dict[str, Any] = {
        "n_set_with": a,
        "n_set_measured": n_a,
        "n_reference_with": c,
        "n_reference_measured": n_c,
        "odds_ratio": fisher.odds_ratio,
        "ci_lower": fisher.ci_lower,
        "ci_upper": fisher.ci_upper,
        "p_value": fisher.p_value,
    }
    adjusted = None
    if adjust and data.strata is not None:
        tables = []
        for stratum in np.unique(data.strata):
            here = data.strata == stratum
            s_set, s_ref = in_set & here, in_reference & here
            a_k, c_k = int((s_set & has).sum()), int((s_ref & has).sum())
            tables.append((a_k, int(s_set.sum()) - a_k, c_k, int(s_ref.sum()) - c_k))
        result = mantel_haenszel(tables)
        ratio = result.odds_ratio
        adjusted = (
            ratio.estimate,
            ratio.ci_lower,
            ratio.ci_upper,
            result.p_value,
            result.strata,
        )
    return row, adjusted


def describe(  # noqa: PLR0913
    sets: Sequence[cmp.GeneSet],
    background_genes: frozenset[str],
    frame: pl.DataFrame,
    key: str,
    properties: Sequence[Property],
    *,
    background: str,
    reference: Reference = "background_without_set",
    strata: Mapping[str, str] | None = None,
    covariates: Sequence[Covariate] = (),
    fields: Mapping[str, FieldMeta] | None = None,
    background_spec: str | Mapping[str, object] | None = None,
) -> Description:
    """Describe each set against the analysed universe, property by property.

    ``strata`` (gene key -> stratum, :func:`compare.strata_for`) must be
    computed within the analysed universe, as for a comparison; with them,
    every row also gets an adjusted result unless the guard withholds it.

    Raises:
        ValueError: Fewer than :data:`MIN_SETS` or more than :data:`MAX_SETS`
            sets, or an unknown ``reference``.
    """
    if not MIN_SETS <= len(sets) <= MAX_SETS:
        msg = f"describe between {MIN_SETS} and {MAX_SETS} sets, not {len(sets)}"
        raise ValueError(msg)
    if reference not in REFERENCES:
        msg = f"reference must be one of {REFERENCES}, not {reference!r}"
        raise ValueError(msg)
    fields = fields or {}
    universe = cmp.effective_universe(sets, background_genes)
    restricted = tuple(replace(s, genes=s.genes & universe) for s in sets)
    covariate = " + ".join(c.name for c in covariates) if strata else ""

    # The guard, set by set (as in Compare) and property by property.
    groups: dict[str, frozenset[str]] = {}
    if strata:
        grouped: dict[str, set[str]] = {}
        for gene in universe:
            grouped.setdefault(strata.get(gene, "none"), set()).add(gene)
        groups = {name: frozenset(members) for name, members in grouped.items()}
    defined = (
        cmp.defined_from(restricted, fields, [c.column for c in covariates if c.column])
        if strata
        else {}
    )
    withheld, caveats = _guard(restricted, groups, covariate=covariate, defined=defined)
    is_covariate = {
        p.name: property_is_covariate(p, covariates, fields) if strata else ""
        for p in properties
    }

    def note(i: int, prop: Property) -> tuple[bool, str]:
        """Whether row (set i, prop) gets an adjusted result, and its note."""
        if not strata:
            return False, ""
        if (name := is_covariate[prop.name]) != "":
            return False, (
                f"{prop.name} is the covariate {name} or derived from it: adjusting "
                f"it for itself would be circular"
            )
        if i in withheld:
            return False, withheld[i]
        return True, caveats.get(i, "")

    numeric_raw: list[tuple[dict[str, Any], ranks.RankTest | None]] = []
    categorical_raw: dict[str, list[tuple[dict[str, Any], _Adjusted | None]]] = {}
    for prop in properties:
        data = _values(frame, key, prop, universe, strata if strata else None)
        if prop.kind == "numeric":
            for i, gene_set in enumerate(restricted):
                adjust, why = note(i, prop)
                row, adjusted = _numeric(data, gene_set.genes, reference, adjust=adjust)
                row |= {
                    "set_index": i,
                    "prop": prop.name,
                    "n_set": len(gene_set.genes),
                    "adjusted_note": why,
                }
                numeric_raw.append((row, adjusted))
            continue
        levels, counts = np.unique(data.values.astype(str), return_counts=True)
        ordered = [str(v) for _, v in sorted(zip(-counts, levels, strict=True))]
        family = categorical_raw.setdefault(prop.name, [])
        for i, gene_set in enumerate(restricted):
            adjust, why = note(i, prop)
            for value in ordered:
                row, adjusted_tuple = _categorical(
                    data, gene_set.genes, reference, value, adjust=adjust
                )
                row |= {
                    "set_index": i,
                    "prop": prop.name,
                    "value": value,
                    "adjusted_note": why,
                }
                family.append((row, adjusted_tuple))

    numeric = _numeric_results(numeric_raw)
    categorical = tuple(
        result
        for family in categorical_raw.values()
        for result in _category_results(family)
    )

    notes = [f"{n}." for _, n in sorted({**caveats, **withheld}.items())]
    notes += [
        f"{p.name} is not adjusted: {is_covariate[p.name]} is that property."
        for p in properties
        if strata and is_covariate[p.name]
    ]
    notes += [
        f"{s.label} has only {len(s.genes)} genes in the analysed universe: its "
        f"medians and p-values rest on very few values."
        for s in restricted
        if len(s.genes) < FEW_GENES
    ]
    return Description(
        sets=restricted,
        inputs=tuple(sets),
        background=background,
        background_size=len(background_genes),
        universe_size=len(universe),
        reference=reference,
        numeric=numeric,
        categorical=categorical,
        outside_background=tuple(len(s.genes - background_genes) for s in sets),
        not_measured=tuple(len((s.genes & background_genes) - universe) for s in sets),
        restricted_by=tuple(
            s.label
            for s in sets
            if s.measured is not None and not background_genes <= s.measured
        ),
        covariate=covariate,
        covariate_names=tuple(c.name for c in covariates) if strata else (),
        notes=tuple(notes),
        background_spec=background_spec,
        universe=universe,
    )


def _numeric_results(
    raw: Sequence[tuple[dict[str, Any], ranks.RankTest | None]],
) -> tuple[NumericResult, ...]:
    fdrs = cmp.benjamini_hochberg([row["p_value"] for row, _ in raw])
    computed = [a for _, a in raw if a is not None]
    adjusted_fdrs = iter(cmp.benjamini_hochberg([a.p_value for a in computed]))
    return tuple(
        NumericResult(
            **row,
            fdr=fdr,
            adjusted=(
                None
                if adjusted is None
                else AdjustedRank(
                    adjusted.z, adjusted.p_value, next(adjusted_fdrs), adjusted.strata
                )
            ),
        )
        for (row, adjusted), fdr in zip(raw, fdrs, strict=True)
    )


def _category_results(
    raw: Sequence[tuple[dict[str, Any], _Adjusted | None]],
) -> tuple[CategoryResult, ...]:
    fdrs = cmp.benjamini_hochberg([row["p_value"] for row, _ in raw])
    computed = [a for _, a in raw if a is not None]
    adjusted_fdrs = iter(cmp.benjamini_hochberg([a[3] for a in computed]))
    return tuple(
        CategoryResult(
            **row,
            fdr=fdr,
            adjusted=(
                None
                if adjusted is None
                else cmp.AdjustedStat(
                    adjusted[0],
                    adjusted[1],
                    adjusted[2],
                    adjusted[3],
                    next(adjusted_fdrs),
                    adjusted[4],
                )
            ),
        )
        for (row, adjusted), fdr in zip(raw, fdrs, strict=True)
    )


# -- the methods text ----------------------------------------------------------------


def methods_text(  # noqa: PLR0913
    description: Description,
    *,
    release: str,
    background_definition: str,
    covariate_definition: str,
    properties: Sequence[Property],
    today: date,
) -> str:
    """A paragraph for a methods section, saying exactly what was computed."""
    reference = (
        "the background genes outside the set"
        if description.reference == "background_without_set"
        else "every background gene, the set's own included (a conservative test)"
    )
    numeric = [p.name for p in properties if p.kind == "numeric"]
    categorical = [p.name for p in properties if p.kind == "categorical"]
    text = [
        f"Gene sets were described with GeneTrek (database release {release or 'n/a'}, "
        f"accessed {today.isoformat()}). The background was {background_definition} "
        f"({description.background_size:,} genes), restricted to the "
        f"{description.universe_size:,} genes measured by every set. Each set was "
        f"compared with {reference}; a gene without a value for a property was "
        f"left out of that property only.",
    ]
    if numeric:
        text.append(
            f"Numeric properties ({', '.join(numeric)}) were compared with a "
            f"two-sided Wilcoxon rank-sum test (normal approximation with tie "
            f"correction); effect sizes are the rank-biserial correlation and the "
            f"ratio of medians.",
        )
    if categorical:
        text.append(
            f"For categorical properties ({', '.join(categorical)}), each value was "
            f"tested with a two-sided Fisher's exact test (conditional maximum-"
            f"likelihood odds ratio, exact 95% confidence interval).",
        )
    if description.covariate:
        text.append(
            f"Each test was repeated within strata of {description.covariate} "
            f"({covariate_definition}): van Elteren's stratified rank-sum test for "
            f"numeric properties, the Mantel-Haenszel odds ratio and Cochran-"
            f"Mantel-Haenszel test for categorical ones. No adjusted result is "
            f"given for a property that is the covariate, nor for a set defined "
            f"from it.",
        )
    text.append(
        "P-values were adjusted with the Benjamini-Hochberg procedure, over all "
        "numeric tests together and over the values of each categorical property, "
        "crude and adjusted p-values separately.",
    )
    return " ".join(text)


# -- the samples behind one row --------------------------------------------------------


@dataclass(frozen=True)
class Sample:
    """The values one curve of an ECDF is drawn from."""

    label: str
    values: np.ndarray
    #: The reference rather than a set: drawn grey, behind the sets.
    reference: bool = False


def samples(
    description: Description,
    frame: pl.DataFrame,
    key: str,
    prop: Property,
) -> list[Sample]:
    """Each set's measured values for ``prop``, then the reference's.

    With ``whole_background`` the reference curve is exactly the reference
    tested. With ``background_without_set`` each set was tested against its
    own (the universe less that set); one curve stands for them all, the
    universe less *every* set, so the figure stays readable -- with one set,
    it too is exactly the reference tested.
    """
    data = _values(frame, key, prop, description.universe, None)
    out = []
    for gene_set in description.sets:
        in_set, _ = _split(data, gene_set.genes, "whole_background")
        out.append(Sample(gene_set.label, data.values[in_set]))
    if description.reference == "background_without_set":
        every = frozenset().union(*(s.genes for s in description.sets))
        in_any, _ = _split(data, every, "whole_background")
        reference = data.values[~in_any]
        label = (
            f"{description.background}, without the set"
            if len(description.sets) == 1
            else f"{description.background}, without the sets"
        )
    else:
        reference = data.values
        label = description.background
    out.append(Sample(label, reference, reference=True))
    return out
