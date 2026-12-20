"""Retries, error mapping and old servers, against a mocked server."""

from __future__ import annotations

import httpx
import pytest
import respx

import genetrek.client as client_module
from genetrek import (
    AmbiguousGene,
    ApiError,
    ConnectionFailed,
    GeneTrek,
    ServerTooOld,
    UnknownField,
)

URL = "https://genetrek.example.org"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)


@pytest.fixture
def gt():
    with GeneTrek(URL) as client:
        yield client


@respx.mock
def test_retries_a_503_then_succeeds(gt):
    route = respx.get(f"{URL}/api/health").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"status": "ok"})]
    )
    assert gt.info()["status"] == "ok"
    assert route.call_count == 2


@respx.mock
def test_gives_up_on_a_dead_server(gt):
    respx.get(f"{URL}/api/health").mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(ConnectionFailed, match=URL):
        gt.info()


@respx.mock
def test_never_retries_a_client_error(gt):
    route = respx.get(f"{URL}/api/fields/nope").mock(
        return_value=httpx.Response(
            404, json={"detail": "unknown", "code": "unknown_field"}
        )
    )
    with pytest.raises(UnknownField):
        gt.field("nope")
    assert route.call_count == 1


@respx.mock
def test_an_unlisted_code_is_an_api_error(gt):
    respx.get(f"{URL}/api/backgrounds").mock(
        return_value=httpx.Response(503, json={"detail": "x", "code": "unavailable"})
    )
    with pytest.raises(ApiError) as caught:
        gt.backgrounds()
    assert caught.value.code == "unavailable"


@respx.mock
def test_an_api_1_0_server(gt):
    """Today's public instance: no api_version, no codes, no POST /api/genes."""
    respx.get(f"{URL}/api/health").mock(
        return_value=httpx.Response(200, json={"status": "ok", "release": "v2"})
    )
    assert gt.api_version() == (1, 0)
    assert gt.release() is None
    with pytest.raises(ServerTooOld, match="GeneTrek v8"):
        gt.genes(["SHANK3"])
    with pytest.raises(ServerTooOld):
        gt.search("SHANK3")
    # gene() falls back to the GET that 1.0 has.
    respx.get(f"{URL}/api/genes/SHANK3").mock(
        return_value=httpx.Response(
            200,
            json={
                "gene": {"input": "SHANK3", "matched_by": "symbol", "key": "85358"},
                "identifiers": {"symbol": "SHANK3"},
                "values": {"loeuf": 0.37},
            },
        )
    )
    assert gt.gene("SHANK3")["values"] == {"loeuf": 0.37}
    # 1.0 sends a 409 with no code: still an AmbiguousGene.
    respx.get(f"{URL}/api/genes/X").mock(
        return_value=httpx.Response(409, json={"detail": "ambiguous"})
    )
    with pytest.raises(AmbiguousGene):
        gt.gene("X")


@respx.mock
def test_genes_travel_in_the_body_only(gt):
    respx.get(f"{URL}/api/health").mock(
        return_value=httpx.Response(200, json={"api_version": "1.1"})
    )
    route = respx.post(f"{URL}/api/genes").mock(
        return_value=httpx.Response(
            200,
            json={
                "id_columns": {"symbol": "symbol"},
                "genes": [],
                "not_found": ["PATIENTGENE"],
                "ambiguous": [],
            },
        )
    )
    with pytest.warns(UserWarning, match="PATIENTGENE"):
        gt.genes(["PATIENTGENE"])
    request = route.calls.last.request
    assert "PATIENTGENE" not in str(request.url)
    assert b"PATIENTGENE" in request.content


def test_user_agent_names_the_package():
    with GeneTrek(URL, user_agent="mytool/1") as gt:
        agent = gt._http.headers["User-Agent"]
    assert agent.startswith("genetrek-python/")
    assert agent.endswith("mytool/1")


@respx.mock
def test_a_set_background_needs_api_1_2(gt):
    from genetrek import Set  # noqa: PLC0415

    respx.get(f"{URL}/api/health").mock(
        return_value=httpx.Response(200, json={"api_version": "1.1"})
    )
    with pytest.raises(ServerTooOld, match="gene-set background"):
        gt.compare(["a", "b"], background=Set.field("hc_ndd"))
    with pytest.raises(ServerTooOld, match="two covariates"):
        gt.compare(["a", "b"], adjust_for=["LOEUF decile", "Gene length decile"])


@respx.mock
def test_describe_needs_api_1_3(gt):
    respx.get(f"{URL}/api/health").mock(
        return_value=httpx.Response(200, json={"api_version": "1.2"})
    )
    with pytest.raises(ServerTooOld, match="describe"):
        gt.describe(["hc_ndd"])
    with pytest.raises(ServerTooOld, match="replaying a description"):
        gt.replay({"sets": [{"field": "hc_ndd"}], "reference": "whole_background"})


@respx.mock
def test_describe_flattens_the_adjusted_results(gt):
    from genetrek import UnknownProperty  # noqa: PLC0415

    respx.get(f"{URL}/api/health").mock(
        return_value=httpx.Response(200, json={"api_version": "1.3"})
    )
    adjusted = {
        "adjusted_for": "LOEUF decile",
        "z": 2.0,
        "p_value": 0.04,
        "fdr": 0.05,
        "strata_used": 11,
        "caveat": "",
    }
    route = respx.post(f"{URL}/api/describe").mock(
        return_value=httpx.Response(
            200,
            json={
                "release": "r1",
                "key": "hgnc_id",
                "background": {"name": "Coding"},
                "reference": "background_without_set",
                "adjusted_for": ["LOEUF decile"],
                "sets": [{"label": "hc_ndd", "name": "hc_ndd", "n_genes": 2}],
                "properties": [{"name": "Gene length", "kind": "numeric"}],
                "numeric": [
                    {
                        "set": "hc_ndd",
                        "property": "Gene length",
                        "n_set": 2,
                        "median_ratio": None,
                        "p_value": 0.01,
                        "fdr": 0.02,
                        "adjusted": adjusted,
                        "adjusted_unavailable": "",
                    },
                ],
                "categorical": [
                    {
                        "set": "hc_ndd",
                        "property": "Chromosome",
                        "value": "1",
                        "odds_ratio": "Inf",
                        "ci95": [1.5, "Inf"],
                        "p_value": 0.3,
                        "fdr": 0.3,
                        "adjusted": None,
                        "adjusted_unavailable": "defined from the covariate",
                    },
                ],
                "methods": "We compared...",
            },
        )
    )
    result = gt.describe(["hc_ndd"])
    assert route.calls.last.request.content.startswith(b'{"sets"')
    row = result.numeric.row(0, named=True)
    assert row["adjusted_z"] == 2.0
    assert row["adjusted_strata_used"] == 11
    assert row["median_ratio"] is None
    cat = result.categorical.row(0, named=True)
    assert cat["odds_ratio"] == float("inf")
    assert cat["ci95_high"] == float("inf")
    assert cat["adjusted_odds_ratio"] is None
    assert cat["adjusted_unavailable"] == "defined from the covariate"
    assert repr(result).startswith("<Description of 1 sets (hc_ndd) against Coding")

    respx.post(f"{URL}/api/describe").mock(
        return_value=httpx.Response(
            400, json={"detail": "no such property", "code": "unknown_property"}
        )
    )
    with pytest.raises(UnknownProperty):
        gt.describe(["hc_ndd"], properties=["Nope"])
