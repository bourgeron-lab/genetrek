## The API

Everything the table shows is also available over HTTP, read-only and without a
key. Responses are JSON unless stated otherwise. The generated reference, with
every parameter and an in-page console, is at [`/docs`](/docs).

A gene is addressed by **any identifier it carries** — an approved symbol, an
`HGNC:` id, an Ensembl gene id, an NCBI gene id or an OMIM id — and GeneTrek works
out which is which. Withdrawn and alternative symbols resolve too: `KIAA1650`
answers as `SHANK3`.

**From Python or the shell**, the `genetrek` package wraps all of this:
`pip install genetrek`, then

```python
from genetrek import GeneTrek, Set
gt = GeneTrek()
gt.genes(["SHANK3", "CHD8"], columns=["loeuf", "hc_ndd"])   # a polars DataFrame
gt.compare([Set.field("hc_ndd"), Set.file("my_genes.txt")]).pairs
gt.describe(["hc_ndd"]).numeric     # gene length, GC, constraint... against the background
```

or `genetrek list hc_ndd`, `genetrek genes my_genes.txt --columns loeuf`, `genetrek
compare hc_ndd my_genes.txt`, `genetrek describe hc_ndd`. It sends your genes in request bodies only, and says which
server answered (`genetrek info`). See its [page on PyPI](https://pypi.org/project/genetrek/)
for the details.

Columns are addressed by name, and a versioned gene list can be addressed by its
stable short name: `hc_ndd` reaches `hc_ndd_v7`. The response always names the
real column it used, so a file you download is never ambiguous about which
version it holds.

### Listing the columns

```
GET /api/fields
GET /api/fields?value_type=boolean&category=Gene%20lists
GET /api/fields?include_counts=true
```

Columns come back in the order the table shows them. Some columns are not shown
in the table by default; add `include_hidden=true` to list those as well. They
are always retrievable by name whether or not they are listed.

`include_counts=true` adds `n_genes` — for a gene list, how many genes are on it.

One column's metadata and coverage, including how many genes have a value and the
range of those values:

```
GET /api/fields/loeuf
GET /api/fields/hc_ndd
```

**Licences.** Each column's metadata carries `licence`: the terms its values are
redistributed under, an SPDX id where one exists (`CC0-1.0`, `CC-BY-4.0`). The
sources' terms differ, so no single licence covers the database; reuse a column on
its own terms and cite its source. `DATA_LICENCES.md` in the source repository lists
every column.

**Measured, not measured.** A column computed from a measurement (an expression
level, a constraint score, a call made from either) only covers the genes its
source measured. For every other gene the value is `null`, which means *not
measured*: it is neither `false` nor `0`. The metadata's `universe` says which genes
were measured, in words, and `coverage.n_measured` says how many.

For a yes/no column, `n_true + n_false == n_measured`.

### Getting a gene list, or any column

```
GET /api/fields/hc_ndd/genes?drop_empty=true
GET /api/fields/hc_ndd/genes/tsv?drop_empty=true
```

`drop_empty=true` omits genes with no value. For a yes/no column that also omits
the genes where the answer is no — so what you get back is the list's membership,
which is usually the point. Without it you get every gene (45,083 in this release) and its
value.

Add `/tsv` for a two-column tab-separated file instead of JSON. A gene that was not
measured is written `NA` there (and `null` in JSON), never left blank, so it
cannot be read as "no".

Genes are named by their symbol by default. Ask for a different identifier with
`id_type`, one of `symbol`, `hgnc`, `ensg`, `ncbi` or `omim`:

```
GET /api/fields/hc_ndd/genes?drop_empty=true&id_type=ensg
```

Genes that have no value for the identifier you chose cannot be named, so they are
not returned; the count of them is reported as `n_without_identifier`.

Use `limit` and `offset` to page through a large column.

### Getting the universe of a list

```
GET /api/fields/gtex_v11_brain_enriched/universe
GET /api/fields/gtex_v11_brain_enriched/universe/tsv?id_type=ensg
```

The genes the column measured: every gene with a value, whether that value is
`true`, `false` or `0`. The response gives the `universe` text, `total`, and
`n_not_measured`.

If you test a GeneTrek list for enrichment anywhere else, use this as the
background. A gene the source never measured cannot be counted as "not on the list".

### Getting one gene

```
GET /api/genes/SHANK3
GET /api/genes/HGNC:14294
GET /api/genes/85358
GET /api/genes/SHANK3?columns=loeuf,inheritance,eagle_score
```

Without `columns` you get every column the table can show. Naming columns
explicitly also reaches the ones the table does not show, which is how measures
like `moeuf` and `soeuf` are retrieved. The [Column reference](/columns) marks
those columns "API only".

**Many genes at once.** `POST /api/genes` takes a list of identifiers in the body
(up to 50,000, any mix of types) and returns one row per gene, in the order you sent
them, with the identifiers and the columns you name:

```
POST /api/genes
{"ids": ["SHANK3", "KIAA1650", "85358", "NOPE"], "columns": ["loeuf", "hc_ndd"]}
```

`from` and `include_hidden` work as above; without `columns` you get every column
the table can show. A gene named twice — `SHANK3` and its NCBI id, say — comes back
once, under the first input. Inputs that name no gene are listed in `not_found`, and
ones that name several in `ambiguous`, rather than being dropped silently.

Which gene lists a gene is on:

```
GET /api/genes/SHANK3/genesets
```

Every yes/no column that is true for that gene, each with its category. Two things
to expect. Versions of a list coexist, so a gene on the current high-confidence
NDD list is usually on the previous ones too — the entry carrying an alias is the
current one. And some columns are roll-ups of others; those report what they were
combined from in `derived_from`.

### Searching as the table does

```
POST /api/search
{"tokens": ["SHANK3", "chr22:50674408-50733212", "NOPE"], "genome": "GRCh38"}
{"text": "['SHANK3', 'CHD8']"}
{"filters": ["hc_ndd"], "tokens": ["SHANK3", "CHD8"], "merge": "intersection"}
```

The search box over HTTP: genes by any identifier, loci in either assembly, and
the annotation filter, combined the way the search drawer combines them. It runs
the same code, so it returns the same genes.

- `tokens` is a list; `text` is cut as the search box cuts it, so a pasted list
  (with commas, brackets or quotes) reads as its genes. Send one or the other.
- `genome` is the assembly loci are read in; it defaults to the table's.
- `exact` (default true) matches symbols exactly, and through their aliases;
  false matches symbols as prefixes.
- `filters` are gene lists (yes/no columns) and `filter_mode` combines several of
  them (`union` or `intersection`); `merge` combines the tokens' genes with the
  filters' genes (`union` or `intersection`).
- `columns`, `limit` and `offset` choose what comes back and which page of it.

`total` counts every match before paging, and `unmatched` lists the tokens that
found nothing on their own. A `POST` because a search can be a patient's genes:
the body is not written to access logs.

### Converting identifiers

```
GET /api/convert?ids=SHANK3,KIAA1650,ENSG00000251322,85358
GET /api/convert?ids=SHANK3&to=hgnc,ensg
GET /api/convert?ids=1,2,3&from=ncbi
```

Up to 1000 identifiers per call, separated by commas, spaces or newlines; brackets
and quotes are ignored, so a Python or R list can be passed as it is. For more
than that, download the whole table from
[`/api/download/database`](/api/download/database?file_format=tsv) and join
locally.

Every input comes back in the order you sent it, with `matched_by` saying how it
was recognised, so nothing is silently dropped:

- `symbol`, `hgnc_id`, `ensg`, `ncbi_id`, `omim_id` — matched directly
- `alias_symbol`, `prev_symbol` — an alternative or withdrawn symbol; `note` names
  the current one
- `unmatched` — not in GeneTrek
- `ambiguous` — the identifier names more than one gene, so no answer is given
  rather than an arbitrary one

Bare numbers are assumed to be NCBI gene ids, since they could equally be HGNC or
OMIM ids; pass `from=hgnc` or `from=omim` to be certain. Anything worth knowing
about a result appears in `warnings`.

**Keeping a list out of the logs.** With `GET` the identifiers are part of the URL,
and URLs are written to the server's and the proxy's access logs. `POST
/api/convert` takes the same request in the body, which is not logged, and accepts
up to 50,000 identifiers:

```
POST /api/convert
{"ids": ["SHANK3", "KIAA1650", "85358"], "from": "auto", "to": ["hgnc", "ensg"]}
```

The response is identical to the `GET` form's.

### Comparing gene sets

```
POST /api/compare
GET  /api/backgrounds
```

`POST /api/compare` runs the comparison the **Compare gene sets** tab runs, with
the same statistics, so anything done in the browser can be reproduced from a
script. Every *Download tables* bundle from that tab includes `request.json`, the
exact body that regenerates it:

```
curl -X POST "$GENETREK/api/compare" \
     -H "Content-Type: application/json" \
     -d @request.json
```

where `$GENETREK` is this site's address.

**The request.** Between 2 and 12 `sets`, each one of:

- `field`: a gene list in the database, by name or short name (`"hc_ndd"`);
- `genes`: identifiers of any kind, resolved as `/api/convert` does. `id_type`
  (default `auto`) pins how they are read. Up to 50,000 per set;
- `lists_file`: a file exported from **My lists**, pasted in as JSON;
- `share`: a My lists share token, the part of a share link after `#lists=`.

For `lists_file` and `share`, `list_index` (default 0) picks which list of
several. Each set can take a `label`, used in the response and the methods text.
Then:

- `background`: the universe of genes. Either a preset by name from `GET
  /api/backgrounds` (omitted means the default, protein-coding genes), or a gene
  list given exactly as a set is (`field`, `genes`, `lists_file` or `share`, with
  `label`). With `field` the universe is that list's genes; otherwise it is your
  own, never stored, and replayed from `request.json` as its genes. A supplied
  background needs at least 200 genes, and under 1,000 a warning says so;
- `adjust_for`: the covariates to stratify by, from `GET /api/backgrounds`, at
  most two. Omitted means the first configured one (LOEUF decile); `[]` means
  crude results only. Two are crossed: each is cut into its `joint_bins` (5) and
  every combination is a stratum;
- `include_genes`: also list the genes in each region, not just count them.

Two database lists, adjusted for constraint by default:

```
{"sets": [{"field": "hc_ndd"}, {"field": "syngo_v1_3"}]}
```

Two lists within the genes expressed in brain, adjusted for constraint and gene
length together:

```
{
  "sets": [{"field": "autism_genes"}, {"field": "epilepsy_genes"}],
  "background": "Brain-expressed protein-coding genes",
  "adjust_for": ["LOEUF decile", "Gene length decile"]
}
```

Two lists within a third, here the genes of the high-confidence NDD list, or
within your own (`{"label": "My panel", "genes": [...]}`):

```
{"sets": [{"field": "autism_genes"}, {"field": "epilepsy_genes"}], "background": {"field": "hc_ndd"}}
```

A list of your own against one, crude only, within all genes. Identifiers can be
mixed: `KIAA1650` is a former symbol of SHANK3, and `ENSG00000171862` is PTEN:

```
{
  "sets": [
    {"label": "Candidates", "genes": ["KIAA1650", "MECP2", "CHD8", "ENSG00000171862", "SCN2A"]},
    {"field": "sfari_1_20260322"}
  ],
  "background": "All genes",
  "adjust_for": []
}
```

**The response:**

- `release` and `key`: the database release and the key column genes are named
  by;
- `background`: the name, `kind` (`preset`, `gene_list` or `user`), definition
  and `size` of the background. It also gives
  `effective_size`, the N actually tested: the background less every gene that some
  set did not measure. `restricted_by` names the sets responsible (see
  [Comparing gene sets](/documentation)). When every set covers the whole
  background, the two sizes are equal;
- `sets`: what each set resolved to:
  - every set gives `n_genes`, then `n_in_background` (left in the analysed
    universe), `n_outside_background`, and `n_not_measured` (inside the background
    but not measured by some set);
  - pasted identifiers also report `unmatched` and `ambiguous`;
  - a list file or link reports `n_not_in_database`: genes withdrawn since the list
    was made;
- `pairs`, one per pair of sets:
  - `overlap`, `expected_overlap` and `fold_enrichment`;
  - `odds_ratio` with `ci95`: the conditional maximum-likelihood estimate and its
    exact 95% interval, as R's `fisher.test` reports;
  - `p_value` from the two-sided Fisher's exact test, and `fdr` from
    Benjamini–Hochberg across all pairs;
  - `jaccard` and `overlap_coefficient`;
  - `overlap_by_construction`, which names the reason when the overlap is built
    in;
  - `adjusted`, when a covariate applies: the Mantel–Haenszel `odds_ratio` and
    `ci95` (Robins–Breslow–Greenland), and the Cochran–Mantel–Haenszel `p_value`
    with its own `fdr`. See [Comparing gene sets](/documentation) for what
    these mean. Its `caveat` is set when the covariate largely determines one of
    the two sets: at least 20% of its genes sit in strata it fills;
  - `adjusted_unavailable`, the reason `adjusted` is null although a covariate
    applies: one of the sets is defined from the covariate (a LOEUF threshold
    adjusted for LOEUF), so adjusting it would be circular;
- `regions`: every non-empty exclusive region (genes in exactly those sets), with
  its `size`, and its `genes` if asked for;
- `methods`: the methods paragraph the browser's downloads carry. It names any
  coverage restriction and the resulting N;
- `warnings`: anything to read before quoting the numbers, for instance that
  coverage removed more than a fifth of the background, that a supplied background
  is small, or which sets the covariate check caught.

JSON has no infinity: an odds ratio or interval end that is infinite, because a
cell of the table is zero, is the string `"Inf"`. A value that is undefined is
`null`. A `p_value` of 0 means below about 1e-300.

**Errors.** A request that cannot be answered as asked returns 422 with the
reason: fewer than 2 or more than 12 sets, a set naming more than one source, an
unknown field, background or covariate, a column that is not a gene list, a damaged
link or file, a list made for a database keyed differently, or a supplied background
under 200 genes (`invalid_background`).

**Your lists are not kept.** The API stores nothing. A list sent in the body of
`POST /api/compare`, `POST /api/describe` or `POST /api/convert` is used to compute the response and
then discarded. It is not written to disk or logged; access logs record the URL,
not the body. This is the same promise **My lists** makes in the browser. See
[My lists & your data](/my-lists).

`GET /api/backgrounds` lists the preset backgrounds, with their definitions and
sizes; the covariates, with how their strata are built (a `column`, or `span` for
gene length from an assembly's coordinates; `bins`, and `joint_bins` when
crossed); the `combinations` the Compare tab offers for a joint adjustment; and the
`properties` that `POST /api/describe` tests.

### Describing gene sets

```
POST /api/describe
```

`POST /api/describe` asks what kind of genes a set holds: are they longer, richer
in GC, more constrained or more brain-expressed than the background? Each set is
tested against the background alone, property by property; sets are never tested
against each other (that is `POST /api/compare`).

**The request.** Between 1 and 5 `sets`, each given exactly as for `POST
/api/compare` (`field`, `genes`, `lists_file` or `share`, with `label`). Then:

- `background` and `adjust_for`: as for `POST /api/compare`. The adjusted results
  are stratified by the same covariate strata;
- `properties`: the property names to test, from `GET /api/backgrounds`. Omitted
  means all of them;
- `reference`: what each set is compared with. `background_without_set` (the
  default) is the background's genes outside the set, so the two groups are
  disjoint; `whole_background` is every gene of the background, the set included.

```
{"sets": [{"field": "hc_ndd"}], "properties": ["Gene length", "GC content, gene"]}
```

**The response:**

- `release`, `key`, `background`, `sets` and `adjusted_for`: as for `POST
  /api/compare`. The analysed universe is the background less the genes that a
  set with partial coverage did not measure;
- `reference`: which reference was used;
- `properties`: each property tested, with its `kind` (`numeric` or
  `categorical`), its `column` (or `span` for gene length), `unit` and
  `description`;
- `numeric`, one row per set and numeric property:
  - `n_set` (the set's genes in the universe), `n_measured` (those with a value)
    and `n_reference`;
  - `median_set`, `median_reference` and `median_ratio` (null unless both
    medians are positive: a log2 bias or a centred score has no ratio);
  - `rank_biserial`: the effect size, from −1 (every set gene below every
    reference gene) to +1, 0 meaning no shift;
  - `z` and `p_value` from the two-sided Wilcoxon rank-sum (Mann–Whitney) test,
    normal approximation with ties corrected; `fdr` from Benjamini–Hochberg across
    every numeric row of the response;
  - `adjusted`: the van Elteren stratified rank-sum test within the covariate's
    strata, each stratum weighted by 1/(n + 1): `z`, `p_value` and its own `fdr`,
    `strata_used`, and a `caveat` when the covariate largely determines the set;
  - `adjusted_unavailable`: why `adjusted` is null although a covariate applies,
    for instance a property that is the covariate itself, or a set defined from it;
- `categorical`, one row per set, property and value (a locus group, a
  chromosome):
  - `n_set_with` of `n_set_measured`, `share_set`, and the same for the
    reference;
  - `odds_ratio`, `ci95` and `p_value` from Fisher's exact test, as in `POST
    /api/compare`; `fdr` across the values of that property;
  - `adjusted`: Mantel–Haenszel odds ratio and Cochran–Mantel–Haenszel test over
    the covariate's strata, as in Compare, and `adjusted_unavailable`;
- `methods` and `warnings`: as for `POST /api/compare`. A set left with fewer than
  10 genes in the analysed universe is flagged.

**Errors.** As for `POST /api/compare`, plus fewer than 1 or more than 5 sets, and
`unknown_property` for a property not listed by `GET /api/backgrounds`.

### Downloading everything

```
GET /api/download/database?file_format=tsv
GET /api/download/database?file_format=parquet
```

The whole table, every column, serialised on request.

### Versions and errors

`GET /api/health` reports the server's `api_version`, and every `/api` response
carries it in an `X-GeneTrek-API-Version` header. A minor version adds endpoints,
fields or error codes and breaks nothing; a major version would break existing
callers. This page describes version 1.3. Version 1.1 added `POST /api/genes`, `POST
/api/search`, error codes and `database_release` (the database's release stamp,
beside `release`, the build); 1.2 added gene-list and supplied backgrounds, two
covariates at once, and the covariate check (`adjusted_unavailable`, `caveat`); 1.3
added `POST /api/describe` and `properties` in `GET /api/backgrounds`.

Every error is `{"detail": ..., "code": ...}`. `detail` is a message for people and
may change; `code` is for programs and does not. A 422 for a malformed request keeps
FastAPI's list of problems in `detail`.

| Code | Meaning |
|------|---------|
| `unknown_field` | No column has this name or alias. |
| `not_a_gene_list` | The column is not a gene list (a Boolean column). |
| `unknown_gene` | No gene matches the identifier. |
| `ambiguous_gene` | The identifier matches several genes. |
| `unknown_id_type` | The identifier type is not one this database carries. |
| `no_identifiers` | The request named no identifiers. |
| `too_many_ids` | More identifiers than one request accepts. |
| `no_columns` | None of the requested columns exists. |
| `unknown_format` | The download format is not offered. |
| `unknown_genome` | The genome assembly is not one this database carries. |
| `unknown_background` | No comparison background has this name. |
| `unknown_covariate` | No covariate has this name. |
| `unknown_property` | No Describe property has this name. |
| `invalid_background` | A supplied background cannot be used (too small, or unreadable). |
| `invalid_set` | A comparison set cannot be read (see detail). |
| `invalid_request` | The request body or parameters are malformed. |
| `unavailable` | The server cannot do this now (see detail). |
