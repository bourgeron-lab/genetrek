"""Describing gene sets over HTTP: ``POST /api/describe``.

Each set against its background, property by property (gene length, GC
content, constraint, brain expression...), with the statistics of
:mod:`genetrek_server.services.describe`. Sets and backgrounds are read exactly as
``POST /api/compare`` reads them (:mod:`genetrek_server.api.gene_sets`), so a body
that works there works here, and nothing is stored or logged.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

from genetrek_server.api.errors import ApiError
from genetrek_server.api.gene_sets import number, ratio
from genetrek_server.backgrounds import background_warning
from genetrek_server.models.schemas import (
    AdjustedPairResult,
    AdjustedRankResult,
    DescribeCategoryResult,
    DescribeNumericResult,
    DescribeRequest,
    DescribeResponse,
    PropertyInfo,
)
from genetrek_server.services import compare_export as export
from genetrek_server.services import describe as ds

if TYPE_CHECKING:
    from fastapi import APIRouter

    from genetrek_server.api.gene_sets import SetSources
    from genetrek_server.backgrounds import Property
    from genetrek_server.config.loader import AppConfig


def property_info(prop: Property) -> PropertyInfo:
    return PropertyInfo(
        name=prop.name,
        kind=prop.kind,
        column=prop.column,
        span=prop.span,
        unit=prop.unit,
        description=prop.description,
    )


def register_describe_routes(
    router: APIRouter,
    config: AppConfig,
    sources: SetSources,
) -> None:
    """Register ``POST /api/describe`` onto the ``/api`` router."""
    key = sources.key
    by_name = {p.name: p for p in config.properties}

    def _properties(wanted: list[str] | None) -> list[Property]:
        if not config.properties:
            raise ApiError(
                503,
                "unavailable",
                "this database declares no properties (backgrounds.yaml)",
            )
        if wanted is None:
            return list(config.properties)
        if unknown := [w for w in wanted if w not in by_name]:
            raise ApiError(
                422,
                "unknown_property",
                f"unknown property(ies) {unknown}; available: {list(by_name)}",
            )
        if len(set(wanted)) != len(wanted):
            raise ApiError(422, "invalid_request", "properties names one twice")
        return [by_name[w] for w in wanted]

    @router.post("/describe", response_model=DescribeResponse)
    def describe(body: DescribeRequest) -> DescribeResponse:
        """Describe 1 to 5 gene sets against a background, property by property."""
        if key is None:
            raise ApiError(
                503,
                "unavailable",
                "this database has no primary key; sets cannot be described",
            )
        properties = _properties(body.properties)
        background, background_spec = sources.background(body.background)
        chosen = sources.covariates(body.adjust_for)
        built = [sources.build(spec, index) for index, spec in enumerate(body.sets)]
        labels = export.unique_headers([s.label for s, _ in built], [])
        sets = [
            replace(s, label=label) for (s, _), label in zip(built, labels, strict=True)
        ]
        description = ds.describe(
            sets,
            sources.universe(background),
            config.df,
            key,
            properties,
            background=background.name,
            reference=body.reference,
            strata=sources.strata(background, chosen, sets) if chosen else None,
            covariates=chosen,
            fields=config.fields,
            background_spec=background_spec,
        )
        adjusted_for = description.covariate

        set_results = [
            result.model_copy(
                update={
                    "label": label,
                    "n_in_background": len(restricted.genes),
                    "n_outside_background": outside,
                    "n_not_measured": unmeasured,
                },
            )
            for (_, result), label, restricted, outside, unmeasured in zip(
                built,
                labels,
                description.sets,
                description.outside_background,
                description.not_measured,
                strict=True,
            )
        ]
        numeric = [
            DescribeNumericResult(
                set=labels[r.set_index],
                property=r.prop,
                n_set=r.n_set,
                n_measured=r.n_measured,
                n_reference=r.n_reference,
                median_set=number(r.median_set),
                median_reference=number(r.median_reference),
                median_ratio=number(r.median_ratio),
                rank_biserial=number(r.rank_biserial),
                z=number(r.z),
                p_value=number(r.p_value),
                fdr=number(r.fdr),
                adjusted=(
                    AdjustedRankResult(
                        adjusted_for=adjusted_for,
                        z=number(r.adjusted.z),
                        p_value=number(r.adjusted.p_value),
                        fdr=number(r.adjusted.fdr),
                        strata_used=r.adjusted.strata,
                        caveat=r.adjusted_note,
                    )
                    if r.adjusted is not None
                    else None
                ),
                adjusted_unavailable=(
                    r.adjusted_note if r.adjusted is None and adjusted_for else ""
                ),
            )
            for r in description.numeric
        ]
        categorical = [
            DescribeCategoryResult(
                set=labels[r.set_index],
                property=r.prop,
                value=r.value,
                n_set_with=r.n_set_with,
                n_set_measured=r.n_set_measured,
                share_set=number(r.share_set),
                n_reference_with=r.n_reference_with,
                n_reference_measured=r.n_reference_measured,
                share_reference=number(r.share_reference),
                odds_ratio=ratio(r.odds_ratio),
                ci95=[ratio(r.ci_lower), ratio(r.ci_upper)],
                p_value=number(r.p_value),
                fdr=number(r.fdr),
                adjusted=(
                    AdjustedPairResult(
                        adjusted_for=adjusted_for,
                        odds_ratio=ratio(r.adjusted.odds_ratio),
                        ci95=[ratio(r.adjusted.ci_lower), ratio(r.adjusted.ci_upper)],
                        p_value=number(r.adjusted.p_value),
                        fdr=number(r.adjusted.fdr),
                        strata_used=r.adjusted.strata,
                        caveat=r.adjusted_note,
                    )
                    if r.adjusted is not None
                    else None
                ),
                adjusted_unavailable=(
                    r.adjusted_note if r.adjusted is None and adjusted_for else ""
                ),
            )
            for r in description.categorical
        ]
        return DescribeResponse(
            release=config.release,
            key=key,
            background=sources.background_info(background).model_copy(
                update={
                    "effective_size": description.universe_size,
                    "restricted_by": list(description.restricted_by),
                },
            ),
            reference=description.reference,
            adjusted_for=[adjusted_for] if adjusted_for else [],
            sets=set_results,
            properties=[property_info(p) for p in properties],
            numeric=numeric,
            categorical=categorical,
            methods=ds.methods_text(
                description,
                release=config.release,
                background_definition=background.describe(),
                covariate_definition="; ".join(
                    c.describe(bins=c.joint_bins if len(chosen) > 1 else c.bins)
                    for c in chosen
                ),
                properties=properties,
                today=date.today(),  # noqa: DTZ011
            ),
            warnings=[
                w for w in (background_warning(background), *description.notes) if w
            ],
        )
