"""``POST /api/describe`` and the ``properties`` of ``GET /api/backgrounds``.

The endpoint is a thin mapping of :func:`genetrek_server.services.describe.describe`
(tested in ``test_describe.py``); what is pinned here is that the HTTP layer
reads sets and backgrounds as Compare does, refuses what it cannot answer with
the right codes, and reports the service's numbers unchanged.
"""

from __future__ import annotations

import polars as pl
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from genetrek_server.api.routes import create_router
from genetrek_server.config.loader import load_config
from genetrek_server.paths import ENV_VAR
from genetrek_server.services import ranks

BACKGROUNDS = {
    "backgrounds": [
        {"name": "All genes"},
        {"name": "Coding", "column": "gene_type", "equals": "protein-coding"},
    ],
    "covariates": [{"name": "Score tertile", "column": "score", "bins": 3}],
    "properties": [
        {"name": "Gene length", "span": "hg38", "unit": "bp"},
        {"name": "Score", "column": "score"},
        {"name": "Chromosome", "column": "hg38_chr", "kind": "categorical"},
    ],
}


def _client(resources, monkeypatch, backgrounds: dict) -> TestClient:
    (resources.root / "config" / "backgrounds.yaml").write_text(
        yaml.safe_dump(backgrounds, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setenv(ENV_VAR, str(resources.root))
    app = FastAPI()
    app.include_router(create_router(load_config(resources.root)))
    return TestClient(app)


@pytest.fixture
def client(aliased_resources, monkeypatch) -> TestClient:
    return _client(aliased_resources, monkeypatch, BACKGROUNDS)


def _row(body: dict, prop: str) -> dict:
    (row,) = [r for r in body["numeric"] if r["property"] == prop]
    return row


def test_backgrounds_lists_the_properties(client):
    body = client.get("/api/backgrounds").json()
    assert [(p["name"], p["kind"]) for p in body["properties"]] == [
        ("Gene length", "numeric"),
        ("Score", "numeric"),
        ("Chromosome", "categorical"),
    ]
    assert body["properties"][0]["span"] == "hg38"


def test_numeric_row_is_the_rank_sum_test(client, aliased_resources):
    body = client.post(
        "/api/describe",
        json={"sets": [{"field": "flag_a"}], "properties": ["Score"], "adjust_for": []},
    )
    assert body.status_code == 200, body.text
    row = _row(body.json(), "Score")
    frame = aliased_resources.frame
    in_set = frame.filter(pl.col("flag_a"))["score"].to_numpy()
    rest = frame.filter(~pl.col("flag_a"))["score"].to_numpy()
    result, test = ranks.mann_whitney(in_set, rest)
    assert (row["n_set"], row["n_measured"], row["n_reference"]) == (10, 10, 10)
    assert row["p_value"] == pytest.approx(test.p_value)
    assert row["z"] == pytest.approx(test.z)
    assert row["rank_biserial"] == pytest.approx(ranks.rank_biserial(result))
    assert row["adjusted"] is None
    assert row["adjusted_unavailable"] == ""


def test_whole_background_keeps_the_set_in_the_reference(client):
    body = client.post(
        "/api/describe",
        json={
            "sets": [{"field": "flag_a"}],
            "properties": ["Score"],
            "reference": "whole_background",
        },
    ).json()
    assert body["reference"] == "whole_background"
    assert _row(body, "Score")["n_reference"] == 20


def test_all_properties_by_default_with_categorical_rows(client):
    body = client.post("/api/describe", json={"sets": [{"field": "flag_b"}]}).json()
    assert {r["property"] for r in body["numeric"]} == {"Gene length", "Score"}
    chromosomes = [r for r in body["categorical"] if r["property"] == "Chromosome"]
    assert chromosomes
    assert all(0 <= r["share_set"] <= 1 for r in chromosomes)
    assert body["methods"]


def test_the_covariate_itself_is_not_adjusted(client):
    body = client.post(
        "/api/describe",
        json={"sets": [{"field": "flag_a"}], "properties": ["Gene length", "Score"]},
    ).json()
    assert body["adjusted_for"] == ["Score tertile"]
    score = _row(body, "Score")
    assert score["adjusted"] is None
    assert score["adjusted_unavailable"]
    length = _row(body, "Gene length")
    assert length["adjusted"] is not None
    assert length["adjusted"]["adjusted_for"] == "Score tertile"


def test_labels_name_the_rows(client):
    body = client.post(
        "/api/describe",
        json={
            "sets": [
                {"field": "flag_a", "label": "Evens"},
                {"genes": ["1", "2", "3", "4", "5"], "label": "Mine"},
            ],
            "properties": ["Score"],
        },
    ).json()
    assert [r["set"] for r in body["numeric"]] == ["Evens", "Mine"]
    assert [s["label"] for s in body["sets"]] == ["Evens", "Mine"]
    assert any("Mine has only 5 genes" in w for w in body["warnings"])


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"sets": [{"field": "flag_a"}], "properties": ["Nope"]}, "unknown_property"),
        ({"sets": [{"field": "flag_a"}], "adjust_for": ["Nope"]}, "unknown_covariate"),
        ({"sets": [{"field": "flag_a"}], "background": "Nope"}, "unknown_background"),
        ({"sets": [{"field": "nope"}]}, "unknown_field"),
    ],
)
def test_refusals_carry_their_code(client, body, code):
    response = client.post("/api/describe", json=body)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


def test_set_count_is_bounded(client):
    for sets in ([], [{"field": "flag_a"}] * 6):
        response = client.post("/api/describe", json={"sets": sets})
        assert response.status_code == 422


def test_no_declared_properties_is_unavailable(aliased_resources, monkeypatch):
    bare = {k: v for k, v in BACKGROUNDS.items() if k != "properties"}
    client = _client(aliased_resources, monkeypatch, bare)
    response = client.post("/api/describe", json={"sets": [{"field": "flag_a"}]})
    assert response.status_code == 503
    assert client.get("/api/backgrounds").json()["properties"] == []
