"""Gene sets and backgrounds from an API request: shared by Compare and Describe.

A set or a background in a request body is a database gene list (``field``),
identifiers (``genes``), a My lists export file or a share token, and both
endpoints read it the same way, cache the same universes and strata, and
refuse the same mistakes with the same error codes. Nothing here stores or
logs a gene: a visitor's genes live as long as the request.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import polars as pl

from genetrek_server.api.errors import ApiError
from genetrek_server.backgrounds import (
    MIN_USER_BACKGROUND,
    gene_list_background,
    user_background,
)
from genetrek_server.models.schemas import (
    BackgroundInfo,
    CompareSet,
    CompareSetResult,
    Ratio,
)
from genetrek_server.services import compare as cmp
from genetrek_server.services import lookup
from genetrek_server.services import user_lists as ul

if TYPE_CHECKING:
    from collections.abc import Callable

    from genetrek_server.backgrounds import Background, Covariate
    from genetrek_server.config.loader import AppConfig
    from genetrek_server.db.gene_index import GeneIndex


def ratio(value: float) -> Ratio:
    if value != value:  # noqa: PLR0124 -- NaN
        return None
    if value in (float("inf"), float("-inf")):
        return "Inf" if value > 0 else "-Inf"
    return value


def number(value: float) -> float | None:
    return None if value != value or value in (float("inf"), float("-inf")) else value  # noqa: PLR0124


def place(index: int) -> str:
    """How an error names the entry it is about: a set, or the background."""
    return "background" if index < 0 else f"set {index + 1}"


@dataclass(frozen=True)
class SetSources:
    """What an endpoint needs to turn request specs into sets and a universe."""

    #: The primary key column, or ``None`` when the database has none.
    key: str | None
    #: A background's genes (cached for presets).
    universe: Callable[[Background], frozenset[str]]
    #: Gene -> stratum for covariates, within the sets' analysed universe.
    strata: Callable[[Background, list[Covariate], list[cmp.GeneSet]], dict[str, str]]
    background_info: Callable[[Background], BackgroundInfo]
    #: A set spec, and its 0-based place in the request, into a set.
    build: Callable[[CompareSet, int], tuple[cmp.GeneSet, CompareSetResult]]
    #: The universe a request asks for, and how to ask for it again.
    background: Callable[
        [str | CompareSet | None], tuple[Background, str | dict[str, object]]
    ]
    #: ``adjust_for`` checked and resolved: omitted is the first covariate.
    covariates: Callable[[list[str] | None], list[Covariate]]


def set_sources(
    config: AppConfig,
    resolver: tuple[GeneIndex | None, str],
) -> SetSources:
    """Build the shared readers once per router, with their caches."""
    gene_index, index_problem = resolver
    key = config.roles.primary_key
    universes: dict[str, frozenset[str]] = {}
    measured_cache: dict[str, frozenset[str] | None] = {}
    #: Keyed by background, covariate and the partial-coverage columns in the
    #: comparison: the strata are computed within the analysed universe, which
    #: those columns shrink.
    strata_cache: dict[tuple[str, str, tuple[str, ...]], dict[str, str]] = {}
    database_keys = cmp.keys_where(config.df[key]) if key is not None else frozenset()

    def _universe(background: Background) -> frozenset[str]:
        if background.genes is not None:
            return background.genes
        if background.name not in universes and key is not None:
            universes[background.name] = cmp.keys_where(
                config.df.filter(background.expr())[key],
            )
        return universes[background.name]

    def _measured(column: str) -> frozenset[str] | None:
        """The genes a column measured, or ``None`` when it has no nulls."""
        if column not in measured_cache:
            assert key is not None  # noqa: S101 -- checked by the caller
            measured_cache[column] = cmp.measured_keys(config.df, column, key)
        return measured_cache[column]

    def _strata(
        background: Background,
        covariates: list[Covariate],
        sets: list[cmp.GeneSet],
    ) -> dict[str, str]:
        """Gene -> stratum, crossing the covariates, within the analysed universe."""
        partial = tuple(
            sorted(s.column for s in sets if s.measured is not None and s.column)
        )
        names = "|".join(c.name for c in covariates)
        cache_key = (background.name, names, partial)
        # A supplied background is a visitor's genes: computed, never kept.
        cached = background.kind == "preset"
        if cached and cache_key in strata_cache:
            return strata_cache[cache_key]
        assert key is not None  # noqa: S101 -- checked by the caller
        analysed = cmp.effective_universe(sets, _universe(background))
        frame = config.df.filter(pl.col(key).cast(pl.String).is_in(list(analysed)))
        crossed = len(covariates) > 1
        strata = cmp.joint_strata(
            [
                cmp.strata_for(
                    frame, key, c.expr(), c.joint_bins if crossed else c.bins
                )
                for c in covariates
            ],
        )
        if cached:
            strata_cache[cache_key] = strata
        return strata

    def _background_info(background: Background) -> BackgroundInfo:
        return BackgroundInfo(
            name=background.name,
            kind=background.kind,
            definition=background.describe(),
            description=background.description,
            size=len(_universe(background)),
        )

    def _from_field(
        spec: CompareSet, index: int
    ) -> tuple[cmp.GeneSet, CompareSetResult]:
        assert spec.field is not None  # noqa: S101 -- guaranteed by the model
        try:
            column = lookup.resolve_field_name(
                spec.field,
                config.fields,
                config.field_aliases,
            )
        except lookup.FieldNotFoundError as exc:
            raise ApiError(422, "unknown_field", f"{place(index)}: {exc}") from exc
        if column not in config.all_boolean_columns:
            raise ApiError(
                422,
                "not_a_gene_list",
                f"{place(index)}: {column!r} is not a gene list (a Boolean column)",
            )
        assert key is not None  # noqa: S101 -- checked by the caller
        # A filter keeps only True rows: null ("not measured") is not membership,
        # and the set's measured genes restrict the comparison's universe.
        genes = cmp.keys_where(config.df.filter(pl.col(column))[key])
        meta = config.fields[column]
        gene_set = cmp.GeneSet(
            id=f"db:{column}",
            label=spec.label or meta.fullname,
            name=meta.fullname,
            kind="database",
            genes=genes,
            column=column,
            details={
                "update": meta.update,
                "doi": meta.doi,
                "description": meta.description,
                "universe": meta.universe,
            },
            measured=_measured(column),
        )
        return gene_set, CompareSetResult(
            label=gene_set.label,
            name=meta.fullname,
            source="database",
            field=column,
            n_input=len(genes),
            n_genes=len(genes),
            n_in_background=0,
            n_outside_background=0,
        )

    def _from_genes(
        spec: CompareSet, index: int
    ) -> tuple[cmp.GeneSet, CompareSetResult]:
        if gene_index is None:
            raise ApiError(
                503,
                "unavailable",
                f"gene resolution unavailable: {index_problem}",
            )
        values = [v.strip() for v in spec.genes or [] if v and v.strip()]
        if not values:
            raise ApiError(422, "invalid_set", f"{place(index)}: no genes given")
        try:
            report = gene_index.resolve(values, spec.id_type)
        except (ValueError, LookupError) as exc:
            raise ApiError(422, "invalid_set", f"{place(index)}: {exc}") from exc
        genes = cmp.keys_where(report.resolved()[report.key])
        label = spec.label or f"Set {index + 1}"
        gene_set = cmp.GeneSet(f"genes:{index}", label, label, "my_list", genes)
        return gene_set, CompareSetResult(
            label=label,
            name=label,
            source="genes",
            n_input=len(values),
            n_genes=len(genes),
            n_in_background=0,
            n_outside_background=0,
            unmatched=report.unmatched,
            ambiguous=report.ambiguous,
        )

    def _from_list(
        spec: CompareSet, index: int
    ) -> tuple[cmp.GeneSet, CompareSetResult]:
        assert key is not None  # noqa: S101 -- checked by the caller
        list_key = key
        try:
            if spec.share is not None:
                shared = ul.decode_share(spec.share)
                list_key = shared.key
                lists = list(shared.lists)
                source = "share"
            else:
                lists = ul.from_export_json(
                    json.dumps(spec.lists_file),
                    key=key,
                    release=config.release,
                    now=datetime.now(UTC),
                )
                source = "lists_file"
        except ul.UserListError as exc:
            raise ApiError(422, "invalid_set", f"{place(index)}: {exc}") from exc
        if list_key != key:
            raise ApiError(
                422,
                "invalid_set",
                (
                    f"{place(index)}: the link was made for a database keyed on "
                    f"{list_key!r}, not {key!r}"
                ),
            )
        if spec.list_index >= len(lists):
            raise ApiError(
                422,
                "invalid_set",
                (
                    f"{place(index)}: list_index {spec.list_index}, but it holds "
                    f"{len(lists)} list(s)"
                ),
            )
        chosen = lists[spec.list_index]
        label = spec.label or chosen.name
        missing = ul.missing(chosen, database_keys)
        gene_set = cmp.GeneSet(
            f"list:{index}",
            label,
            chosen.name,
            "my_list",
            chosen.genes,
            details={"created": chosen.created},
        )
        return gene_set, CompareSetResult(
            label=label,
            name=chosen.name,
            source=source,
            n_input=len(chosen.genes),
            n_genes=len(chosen.genes),
            n_in_background=0,
            n_outside_background=0,
            n_not_in_database=missing,
        )

    def _background(
        spec: str | CompareSet | None,
    ) -> tuple[Background, str | dict[str, object]]:
        """The universe a request asks for, and how to ask for it again.

        A preset by name, or -- built exactly as a set is -- a database gene
        list or a visitor's genes. Supplied genes are replayed as their keys,
        like a supplied set, since nothing here is kept.
        """
        if spec is None or isinstance(spec, str):
            presets = {b.name: b for b in config.backgrounds}
            name = spec or config.backgrounds[0].name
            if name not in presets:
                raise ApiError(
                    422,
                    "unknown_background",
                    f"unknown background {name!r}; available: {list(presets)}",
                )
            return presets[name], name
        try:
            if spec.field is not None:
                gene_set, _ = _from_field(spec, -1)
            elif spec.genes is not None:
                gene_set, _ = _from_genes(spec, -1)
            else:
                gene_set, _ = _from_list(spec, -1)
        except ApiError as exc:
            if exc.code in {"unknown_field", "unavailable"}:
                raise
            raise ApiError(422, "invalid_background", str(exc.detail)) from exc
        genes = gene_set.genes & database_keys
        try:
            if gene_set.column is not None:
                if len(genes) < MIN_USER_BACKGROUND:
                    msg = (
                        f"a background needs at least {MIN_USER_BACKGROUND} genes; "
                        f"{gene_set.label!r} has {len(genes)}"
                    )
                    raise ValueError(msg)  # noqa: TRY301 -- one message for both kinds
                return (
                    gene_list_background(gene_set.name, genes),
                    {"field": gene_set.column},
                )
            # Pasted genes have no name of their own; a My list does.
            label = spec.label or (
                "Supplied list" if spec.genes is not None else gene_set.name
            )
            return (
                user_background(label, genes),
                {"label": label, "genes": sorted(genes)},
            )
        except ValueError as exc:
            raise ApiError(422, "invalid_background", str(exc)) from exc

    def _build(spec: CompareSet, index: int) -> tuple[cmp.GeneSet, CompareSetResult]:
        if spec.field is not None:
            return _from_field(spec, index)
        if spec.genes is not None:
            return _from_genes(spec, index)
        return _from_list(spec, index)

    def _covariates(adjust_for: list[str] | None) -> list[Covariate]:
        covariates = {c.name: c for c in config.covariates}
        wanted = list(covariates)[:1] if adjust_for is None else list(adjust_for)
        if unknown := [w for w in wanted if w not in covariates]:
            raise ApiError(
                422,
                "unknown_covariate",
                f"unknown covariate(s) {unknown}; available: {list(covariates)}",
            )
        if len(set(wanted)) != len(wanted):
            raise ApiError(422, "invalid_request", "adjust_for names a covariate twice")
        return [covariates[w] for w in wanted]

    return SetSources(
        key=key,
        universe=_universe,
        strata=_strata,
        background_info=_background_info,
        build=_build,
        background=_background,
        covariates=_covariates,
    )
