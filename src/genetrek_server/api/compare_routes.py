"""Gene-set comparison over HTTP: ``POST /api/compare``, ``GET /api/backgrounds``.

The same statistics as the Compare view -- every number comes from
:mod:`genetrek_server.services.compare` -- so a comparison made in the browser can be
reproduced exactly from a script, which is what the ``request.json`` in every
Compare download is for.

**My lists, without storage.** The API keeps no state: a set is a database gene
list by name, a list of identifiers, a My lists export file, or a My lists
share token, and all of it arrives in the request **body**. Bodies are not
written to access logs (URLs are), and nothing here stores or logs a gene. A
visitor's list is therefore exactly as private here as in their browser.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

from genetrek_server.api.describe_routes import property_info
from genetrek_server.api.errors import ApiError
from genetrek_server.api.gene_sets import number, ratio
from genetrek_server.backgrounds import background_warning
from genetrek_server.models.schemas import (
    AdjustedPairResult,
    BackgroundsResponse,
    ComparePairResult,
    CompareRegionResult,
    CompareRequest,
    CompareResponse,
    CovariateInfo,
)
from genetrek_server.services import compare as cmp
from genetrek_server.services import compare_export as export

if TYPE_CHECKING:
    from fastapi import APIRouter

    from genetrek_server.api.gene_sets import SetSources
    from genetrek_server.config.loader import AppConfig


def register_compare_routes(
    router: APIRouter,
    config: AppConfig,
    sources: SetSources,
) -> None:
    """Register the comparison endpoints onto the ``/api`` router."""
    key = sources.key
    _universe = sources.universe
    _background_info = sources.background_info

    @router.get("/backgrounds", response_model=BackgroundsResponse)
    def backgrounds() -> BackgroundsResponse:
        """The universes and covariates ``POST /api/compare`` accepts."""
        return BackgroundsResponse(
            backgrounds=[_background_info(b) for b in config.backgrounds],
            covariates=[
                CovariateInfo(
                    name=c.name,
                    column=c.column,
                    span=c.span,
                    bins=c.bins,
                    joint_bins=c.joint_bins,
                    description=c.description,
                    definition=c.describe(),
                )
                for c in config.covariates
            ],
            combinations=[list(c) for c in config.covariate_combinations],
            properties=[property_info(p) for p in config.properties],
        )

    @router.post("/compare", response_model=CompareResponse)
    def compare(body: CompareRequest) -> CompareResponse:
        """Compare 2 to 12 gene sets: the Compare view's statistics, over HTTP."""
        if key is None:
            raise ApiError(
                503,
                "unavailable",
                "this database has no primary key; sets cannot be compared",
            )
        background, background_spec = sources.background(body.background)
        chosen = sources.covariates(body.adjust_for)
        covariate_label = " + ".join(c.name for c in chosen)

        built = [sources.build(spec, index) for index, spec in enumerate(body.sets)]

        labels = export.unique_headers([s.label for s, _ in built], [])
        sets = [
            replace(s, label=label) for (s, _), label in zip(built, labels, strict=True)
        ]
        comparison = cmp.compare(
            sets,
            _universe(background),
            background=background.name,
            construction=cmp.construction_reasons(
                sets, config.fields, config.field_aliases
            ),
            strata=sources.strata(background, chosen, sets) if chosen else None,
            covariate=covariate_label,
            defined=cmp.defined_from(
                sets, config.fields, [c.column for c in chosen if c.column]
            ),
            covariate_names=[c.name for c in chosen],
            background_spec=background_spec,
        )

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
                comparison.sets,
                comparison.outside_background,
                comparison.not_measured,
                strict=True,
            )
        ]
        pairs = [
            ComparePairResult(
                set_a=labels[p.a],
                set_b=labels[p.b],
                n_a=p.n_a,
                n_b=p.n_b,
                overlap=p.overlap,
                expected_overlap=number(p.expected),
                fold_enrichment=number(p.fold),
                odds_ratio=ratio(p.odds_ratio),
                ci95=[ratio(p.ci_lower), ratio(p.ci_upper)],
                p_value=number(p.p_value),
                fdr=number(p.fdr),
                jaccard=number(p.jaccard),
                overlap_coefficient=number(p.overlap_coefficient),
                overlap_by_construction=p.construction,
                adjusted=(
                    AdjustedPairResult(
                        adjusted_for=comparison.covariate,
                        odds_ratio=ratio(p.adjusted.odds_ratio),
                        ci95=[ratio(p.adjusted.ci_lower), ratio(p.adjusted.ci_upper)],
                        p_value=number(p.adjusted.p_value),
                        fdr=number(p.adjusted.fdr),
                        strata_used=p.adjusted.strata,
                        caveat=p.adjusted_note,
                    )
                    if p.adjusted is not None
                    else None
                ),
                adjusted_unavailable=(
                    p.adjusted_note
                    if p.adjusted is None and comparison.covariate
                    else ""
                ),
            )
            for p in comparison.pairs
        ]
        regions = [
            CompareRegionResult(
                sets=[labels[i] for i in r.members],
                size=r.size,
                genes=sorted(r.genes) if body.include_genes else None,
            )
            for r in comparison.regions
        ]
        return CompareResponse(
            release=config.release,
            key=key,
            background=_background_info(background).model_copy(
                update={
                    "effective_size": comparison.universe_size,
                    "restricted_by": list(comparison.restricted_by),
                },
            ),
            warnings=[
                w
                for w in (
                    background_warning(background),
                    comparison.coverage_warning,
                    *comparison.adjustment_notes,
                )
                if w
            ],
            adjusted_for=[comparison.covariate] if comparison.covariate else [],
            sets=set_results,
            pairs=pairs,
            regions=regions,
            methods=export.methods_text(
                comparison,
                release=config.release,
                background_definition=background.describe(),
                today=date.today(),  # noqa: DTZ011
                covariate_definition="; ".join(
                    c.describe(bins=c.joint_bins if len(chosen) > 1 else c.bins)
                    for c in chosen
                ),
            ),
        )
