"""Response models for the HTTP API.

Two conventions run through the lookup models, both to keep a client's parsing
code stable across databases:

* A gene identifier is addressed by its **role** -- ``symbol``, ``hgnc``,
  ``ensg``, ``ncbi``, ``omim`` -- not by the column name, because the real
  database's symbol lives in ``hgnc_symbol`` and one built by ``genetrek-db
  init`` calls it something else. Each response reports the role-to-column
  mapping it used, so the column names are never guessed at.
* A field requested by an alias is echoed back as both ``field`` (the real
  column, which is what the values came from) and ``requested_as`` (what was
  asked for). Downloaded data is then never ambiguous about its own provenance.
"""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DataResponse(BaseModel):
    data: list[dict[str, Any]]
    total: int
    page: int
    per_page: int


class FieldSummary(BaseModel):
    """One column's metadata.

    ``name`` is injected by the API: ``FieldMeta`` has no such key, because a
    column's name is its mapping key in ``fields_description.yaml``.
    """

    name: str
    fullname: str
    description: str
    category: str
    subcategory: str
    visibility: str
    value_type: str | None
    id_type: str | None
    assembly: str
    source: str
    doi: str
    #: The terms the column's values are redistributed under (see
    #: ``DATA_LICENCES.md``). Empty only for a column nobody has reviewed.
    licence: str = ""
    #: Which genes were measured, in words. Empty for a curated list or a
    #: column with no notion of coverage.
    universe: str
    update: str
    aliases: list[str]
    derived_op: str | None
    derived_from: list[str]
    #: How many genes carry a value, present only when asked for -- it costs a
    #: pass over the frame.
    n_genes: int | None = None


class FieldListResponse(BaseModel):
    total: int
    fields: list[FieldSummary]


class FieldCoverage(BaseModel):
    """Only the block matching the column's type is populated."""

    dtype: str
    n_rows: int
    n_null: int
    #: Rows with a value -- the column's universe. Null means "not measured",
    #: so ``n_true + n_false == n_measured`` for a boolean column.
    n_measured: int
    n_unique: int
    n_true: int | None = None
    n_false: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    mean: float | None = None
    median: float | None = None
    std: float | None = None
    top_values: list[tuple[str, int]] | None = None
    #: Values equal to the literal string ``"None"``, a missing-value marker
    #: that came in with the imported data.
    n_missing_marker: int | None = None


class FieldDetailResponse(BaseModel):
    field: str
    requested_as: str
    metadata: FieldSummary
    coverage: FieldCoverage


class GenePair(BaseModel):
    gene: str
    value: Any


class FieldGenesResponse(BaseModel):
    field: str
    requested_as: str
    id_type: str
    id_column: str
    value_type: str | None
    drop_empty: bool
    #: Rows in this response.
    total: int
    #: Rows dropped because the gene has no value for the chosen identifier --
    #: a pair with a null gene names nothing, so it is never returned.
    n_without_identifier: int
    genes: list[GenePair]


class FieldUniverseResponse(BaseModel):
    """The genes a column measured: where its value is not null."""

    field: str
    requested_as: str
    universe: str
    id_type: str
    id_column: str
    #: Genes in this response.
    total: int
    #: Genes the column did not measure (null).
    n_not_measured: int
    #: Measured genes left out because they have no value for ``id_type``.
    n_without_identifier: int
    genes: list[str]


class GeneMatch(BaseModel):
    """How a user-supplied identifier was resolved onto one gene."""

    input: str
    matched_by: str
    note: str
    key: str
    key_column: str


class GeneResponse(BaseModel):
    gene: GeneMatch
    id_columns: dict[str, str]
    identifiers: dict[str, Any]
    values: dict[str, Any]


class GeneGenesetsResponse(BaseModel):
    gene: GeneMatch
    total: int
    genesets: list[FieldSummary]


class ConversionResult(BaseModel):
    input: str
    matched_by: str
    note: str
    ids: dict[str, Any]


class ConvertResponse(BaseModel):
    #: What the caller asked for, which may be ``"auto"``.
    requested_id_type: str
    #: The identifier type actually used, or ``"mixed"`` when the inputs did
    #: not agree on one and each was classified on its own.
    id_type: str
    #: Whether ``id_type`` was guessed rather than specified.
    detected: bool
    n_input: int
    n_resolved: int
    counts: dict[str, int]
    #: How far symbol resolution reaches: ``hgnc`` (the complete set itself),
    #: ``alias-index`` (the precomputed distillation of it, which is what a
    #: deployment ships) or ``exact-only`` (no alias source, so a retired
    #: symbol resolves to nothing).
    symbol_coverage: str
    #: Verbatim from the resolver. This is where a caller learns that bare
    #: integers were assumed to be NCBI ids, or that retired symbols cannot
    #: resolve because no alias source is loaded.
    warnings: list[str]
    id_columns: dict[str, str]
    results: list[ConversionResult]


# -- POST bodies -------------------------------------------------------------------
#
# Gene lists reach the API in request *bodies*, never in a URL: query strings
# are written to the server's and the proxy's access logs, bodies are not. A
# visitor's list sent here is used for the response and kept nowhere -- the
# same promise My lists makes in the browser.

#: Most identifiers one set, or one POST /api/convert, may carry. Every gene in
#: the database is ~45,000.
MAX_LIST_IDS = 50_000


class ConvertRequest(BaseModel):
    """``POST /api/convert``: the GET form's parameters, with the ids in the body."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    ids: list[str] = Field(min_length=1, max_length=MAX_LIST_IDS)
    from_id_type: str = Field("auto", alias="from")
    to: list[str] | None = None


class GenesRequest(BaseModel):
    """``POST /api/genes``: many genes at once, with the columns to return."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    ids: list[str] = Field(min_length=1, max_length=MAX_LIST_IDS)
    from_id_type: str = Field("auto", alias="from")
    #: Columns to return, by name or alias; hidden columns are reachable by
    #: name. Unset, every visible column (or every column with include_hidden).
    columns: list[str] | None = None
    include_hidden: bool = False


class GeneRow(BaseModel):
    """One gene of ``POST /api/genes``, with the input that found it."""

    input: str
    matched_by: str
    note: str
    key: str
    identifiers: dict[str, Any]
    values: dict[str, Any]


class GenesResponse(BaseModel):
    requested_id_type: str
    id_type: str
    detected: bool
    n_input: int
    #: Distinct genes found; an input repeated, or two inputs naming one gene,
    #: return that gene once, under the first input.
    n_found: int
    key_column: str
    id_columns: dict[str, str]
    #: The value columns, in the table's display order.
    columns: list[str]
    symbol_coverage: str
    warnings: list[str]
    not_found: list[str]
    ambiguous: list[str]
    genes: list[GeneRow]


#: Most tokens one ``POST /api/search`` takes. Each token is checked on its own
#: to report the ones that found nothing, which is the cost this bounds.
MAX_SEARCH_TOKENS = 5_000


class SearchRequest(BaseModel):
    """``POST /api/search``: the table's search, over HTTP.

    Exactly one of ``tokens`` and ``text``. ``text`` is cut as the search box
    cuts it, so a Python or R list pasted whole reads as its genes.
    """

    model_config = ConfigDict(extra="forbid")

    tokens: list[str] | None = Field(None, max_length=MAX_SEARCH_TOKENS)
    text: str | None = Field(None, max_length=1_000_000)
    #: The assembly loci are read in; unset, the table's default.
    genome: str | None = None
    #: Symbols match exactly (and through aliases) rather than as prefixes.
    exact: bool = True
    #: Boolean columns to filter on, as the drawer's annotation filter.
    filters: list[str] = Field(default_factory=list)
    #: How several filters combine.
    filter_mode: Literal["union", "intersection"] = "union"
    #: How the tokens' genes and the filters' genes combine.
    merge: Literal["union", "intersection"] = "union"
    #: Columns to return besides the identifiers; unset, the visible ones.
    columns: list[str] | None = None
    limit: int | None = Field(None, ge=1)
    offset: int = Field(0, ge=0)

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if self.tokens is not None and self.text is not None:
            msg = "give tokens or text, not both"
            raise ValueError(msg)
        return self


class SearchResponse(BaseModel):
    genome: str | None
    #: Matching genes before ``limit``/``offset``.
    total: int
    #: Tokens that find no gene on their own.
    unmatched: list[str]
    key_column: str
    id_columns: dict[str, str]
    columns: list[str]
    rows: list[dict[str, Any]]


class CompareSet(BaseModel):
    """One set to compare. Exactly one of ``field``, ``genes``, ``lists_file``,
    ``share`` says where its genes come from."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(None, max_length=60)
    #: A database gene list (a Boolean column), by name or alias.
    field: str | None = None
    #: Identifiers of any kind -- symbols, HGNC, NCBI, Ensembl, OMIM, mixed.
    genes: list[str] | None = Field(None, max_length=MAX_LIST_IDS)
    #: How to read ``genes``: ``auto`` (default), or one identifier type.
    id_type: str = "auto"
    #: A My lists export file, as downloaded from GeneTrek.
    lists_file: dict[str, Any] | None = None
    #: A My lists share token: the part after ``#lists=`` in a share link.
    share: str | None = None
    #: Which list of a file or share token, counting from 0.
    list_index: int = Field(0, ge=0)

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        given = [
            name
            for name in ("field", "genes", "lists_file", "share")
            if getattr(self, name) is not None
        ]
        if len(given) != 1:
            msg = (
                "each set needs exactly one of 'field', 'genes', 'lists_file', "
                f"'share' (got {given or 'none'})"
            )
            raise ValueError(msg)
        return self


class CompareRequest(BaseModel):
    """``POST /api/compare``."""

    model_config = ConfigDict(extra="forbid")

    sets: list[CompareSet] = Field(min_length=2, max_length=12)
    #: The universe: a preset's name from ``GET /api/backgrounds`` (the first
    #: when omitted), or -- like a set -- a database gene list (``field``),
    #: identifiers (``genes``), a My lists file or a share token. A supplied
    #: list needs at least 200 genes.
    background: str | CompareSet | None = None
    #: Covariates to stratify by, at most two (crossed). Omitted: the first
    #: configured covariate. ``[]``: crude results only.
    adjust_for: list[str] | None = Field(None, max_length=2)
    #: Whether each region in the response lists its genes, not just counts them.
    include_genes: bool = False


# -- compare responses -------------------------------------------------------------

#: A number that may be infinite: JSON has no infinity, so it is the string
#: ``"Inf"`` (an odds ratio or interval end with a zero cell); ``null`` when
#: undefined.
Ratio = float | str | None


class BackgroundInfo(BaseModel):
    name: str
    #: ``preset`` (from backgrounds.yaml), ``gene_list`` (a database gene
    #: list) or ``user`` (genes supplied with the request).
    kind: str = "preset"
    definition: str
    description: str = ""
    size: int
    #: In a comparison: the genes actually analysed -- the background less those
    #: some set did not measure. Equal to ``size`` when every set covers it.
    effective_size: int | None = None
    #: In a comparison: the sets whose coverage shrank the background.
    restricted_by: list[str] = Field(default_factory=list)


class CovariateInfo(BaseModel):
    name: str
    #: The column it bins, or ``""`` for a gene-length covariate (``span``).
    column: str
    #: For gene length: the assembly whose coordinates give it.
    span: str = ""
    bins: int
    #: Bins used when crossed with a second covariate.
    joint_bins: int = 5
    description: str = ""
    definition: str


class PropertyInfo(BaseModel):
    """A gene property ``POST /api/describe`` compares sets with their background on."""

    name: str
    #: ``numeric`` (rank tests) or ``categorical`` (one 2x2 table per value).
    kind: str
    #: The column it reads, or ``""`` for gene length (``span``).
    column: str
    #: For gene length: the assembly whose coordinates give it.
    span: str = ""
    unit: str = ""
    description: str = ""


class BackgroundsResponse(BaseModel):
    backgrounds: list[BackgroundInfo]
    covariates: list[CovariateInfo]
    #: Covariate pairs offered for a joint adjustment (``adjust_for``).
    combinations: list[list[str]] = Field(default_factory=list)
    #: The properties ``POST /api/describe`` offers, in display order.
    properties: list[PropertyInfo] = Field(default_factory=list)


class CompareSetResult(BaseModel):
    label: str
    name: str
    #: ``database``, ``genes``, ``lists_file`` or ``share``.
    source: str
    field: str | None = None
    n_input: int
    #: Distinct genes the set resolved to.
    n_genes: int
    #: Genes left in the analysed universe.
    n_in_background: int
    n_outside_background: int
    #: Genes inside the background that some set in the comparison did not
    #: measure, so they are left out of every pair.
    n_not_measured: int = 0
    #: Keys a list file or share token carries that this release does not have.
    n_not_in_database: int = 0
    unmatched: list[str] = Field(default_factory=list)
    ambiguous: list[str] = Field(default_factory=list)


class AdjustedPairResult(BaseModel):
    adjusted_for: str
    odds_ratio: Ratio
    ci95: list[Ratio]
    p_value: float | None
    fdr: float | None
    strata_used: int
    #: When the covariate largely determines one of the two sets (most of its
    #: genes in strata it fills), why to read this result with care.
    caveat: str = ""


class ComparePairResult(BaseModel):
    set_a: str
    set_b: str
    n_a: int
    n_b: int
    overlap: int
    expected_overlap: float | None
    fold_enrichment: float | None
    #: Conditional maximum-likelihood estimate, with the exact 95% interval.
    odds_ratio: Ratio
    ci95: list[Ratio]
    #: Two-sided Fisher's exact test. 0 means below ~1e-300.
    p_value: float | None
    fdr: float | None
    jaccard: float | None
    overlap_coefficient: float | None
    #: Why the overlap is expected by construction, or empty.
    overlap_by_construction: str = ""
    adjusted: AdjustedPairResult | None = None
    #: Why ``adjusted`` is null although the comparison has a covariate: one
    #: of the sets is defined from the covariate, so adjusting is circular.
    adjusted_unavailable: str = ""


class CompareRegionResult(BaseModel):
    #: Labels of the sets the region's genes are in -- and in no other.
    sets: list[str]
    size: int
    genes: list[str] | None = None


class CompareResponse(BaseModel):
    release: str
    #: The column gene keys are values of, e.g. ``hgnc_id``.
    key: str
    background: BackgroundInfo
    adjusted_for: list[str]
    sets: list[CompareSetResult]
    pairs: list[ComparePairResult]
    regions: list[CompareRegionResult]
    #: The methods paragraph the Compare view's downloads carry.
    methods: str
    #: Things a reader should know before quoting the numbers -- e.g. that
    #: one set's coverage removed a large share of the background.
    warnings: list[str] = Field(default_factory=list)


# -- describe ------------------------------------------------------------------------


class DescribeRequest(BaseModel):
    """``POST /api/describe``."""

    model_config = ConfigDict(extra="forbid")

    #: The sets to describe, each against the background: read exactly as
    #: ``POST /api/compare`` reads them.
    sets: list[CompareSet] = Field(min_length=1, max_length=5)
    #: As in ``POST /api/compare``: a preset's name (the first when omitted),
    #: or a database gene list, identifiers, a My lists file or a share token.
    background: str | CompareSet | None = None
    #: Covariates to stratify by, at most two (crossed). Omitted: the first
    #: configured covariate. ``[]``: crude results only.
    adjust_for: list[str] | None = Field(None, max_length=2)
    #: Property names from ``GET /api/backgrounds``. Omitted: all of them.
    properties: list[str] | None = Field(None, min_length=1)
    #: What a set is compared with: the background genes outside the set
    #: (default; independent samples, as the rank test assumes), or the whole
    #: background, the set included (a conservative test).
    reference: Literal["background_without_set", "whole_background"] = (
        "background_without_set"
    )


class AdjustedRankResult(BaseModel):
    adjusted_for: str
    #: Van Elteren's stratified rank-sum statistic: positive when the set is higher.
    z: float | None
    p_value: float | None
    fdr: float | None
    strata_used: int
    caveat: str = ""


class DescribeNumericResult(BaseModel):
    set: str
    property: str
    #: The set's genes in the analysed universe, and how many have a value.
    n_set: int
    n_measured: int
    #: Reference genes with a value.
    n_reference: int
    median_set: float | None
    median_reference: float | None
    #: ``median_set / median_reference``; null unless both medians are positive.
    median_ratio: float | None
    #: From -1 (every set value lower than every reference value) to 1.
    rank_biserial: float | None
    #: Two-sided Wilcoxon rank-sum test (normal approximation, tie-corrected).
    z: float | None
    p_value: float | None
    fdr: float | None
    adjusted: AdjustedRankResult | None = None
    #: Why ``adjusted`` is null although a covariate was asked for.
    adjusted_unavailable: str = ""


class DescribeCategoryResult(BaseModel):
    set: str
    property: str
    value: str
    n_set_with: int
    n_set_measured: int
    share_set: float | None
    n_reference_with: int
    n_reference_measured: int
    share_reference: float | None
    #: Conditional maximum-likelihood estimate, with the exact 95% interval.
    odds_ratio: Ratio
    ci95: list[Ratio]
    #: Two-sided Fisher's exact test.
    p_value: float | None
    fdr: float | None
    adjusted: AdjustedPairResult | None = None
    adjusted_unavailable: str = ""


class DescribeResponse(BaseModel):
    release: str
    key: str
    background: BackgroundInfo
    reference: str
    adjusted_for: list[str]
    sets: list[CompareSetResult]
    properties: list[PropertyInfo]
    numeric: list[DescribeNumericResult]
    categorical: list[DescribeCategoryResult]
    methods: str
    warnings: list[str] = Field(default_factory=list)
