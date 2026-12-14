import asyncio
import csv
import hashlib
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import analysis
from app.analysis import AnalysisPlan, ModelUnavailable, csv_bytes, propose_analysis, run_analysis


def _column(name, kind, **metadata):
    return {"name": name, "type": kind, "label": name, "unit": None, **metadata}


def _asset(tmp_path, contents, columns):
    data = contents.encode("utf-8") if isinstance(contents, str) else contents
    path = tmp_path / "asset.csv"
    path.write_bytes(data)
    return {
        "id": "test-asset",
        "datasetId": "test-dataset",
        "title": "Synthetic measurements",
        "format": "csv",
        "version": "2026-01",
        "sourceUrl": "https://example.jp/data/test.csv",
        "updatedAt": "2026-01-01",
        "acquiredAt": "2026-01-02T00:00:00Z",
        "license": "CC0-1.0",
        "path": path,
        "sha256": hashlib.sha256(data).hexdigest(),
        "analysisEnabled": True,
        "columns": columns,
    }


@pytest.fixture
def asset(tmp_path):
    return _asset(
        tmp_path,
        "\ufeffRecorded on,Region (A),Amount (m),Units\n"
        "2026-01-02,O'Reilly,0.2,0\n"
        "2026-01-01,Alpha,0.1,2\n"
        "2026-01-03,O'Reilly,0.1,\n"
        "2026-01-04,Empty,,\n"
        "2026-01-05,,0,5\n",
        [
            _column("Region (A)", "string"),
            _column("Units", "integer", unit="items"),
            _column("Amount (m)", "number", unit="m"),
            _column("Recorded on", "date"),
        ],
    )


def test_grouped_decimal_sum_and_source_contract(asset):
    plan = AnalysisPlan(operation="sum", measure="Amount (m)", groupBy="Region (A)", chart="bar")
    result = run_analysis(asset, plan)
    assert result == {
        "columns": ["Region (A)", "value"],
        "rows": [["Alpha", 0.1], ["Empty", None], ["O'Reilly", 0.3], [None, 0]],
        "chart": "bar",
        "plan": plan.model_dump(mode="json"),
        "source": {
            key: asset[key] for key in ("title", "sourceUrl", "version", "updatedAt", "acquiredAt", "license")
        },
        "unit": "m",
    }
    assert run_analysis(asset, plan) == result


@pytest.mark.parametrize(
    ("operation", "measure", "expected", "unit"),
    [
        ("count", None, 5, None),
        ("count", "Units", 3, None),
        ("sum", "Units", 7, "items"),
        ("avg", "Amount (m)", 0.1, "m"),
        ("min", "Recorded on", "2026-01-01", None),
        ("max", "Region (A)", "O'Reilly", None),
    ],
)
def test_ungrouped_operations(asset, operation, measure, expected, unit):
    result = run_analysis(asset, AnalysisPlan(operation=operation, measure=measure))
    assert result["rows"] == [[expected]]
    assert result["columns"] == ["value"]
    assert result["unit"] == unit
    assert result["chart"] == "none"


@pytest.mark.parametrize(
    ("operator", "value", "expected"),
    [("eq", None, 2), ("ne", None, 3), ("eq", 0, 1), ("ne", 0, 2),
     ("gt", 2, 1), ("gte", 2, 2), ("lt", 2, 1), ("lte", "2", 2)],
)
def test_comparison_and_missing_semantics(asset, operator, value, expected):
    plan = AnalysisPlan(operation="count", filters=[{"column": "Units", "operator": operator, "value": value}])
    assert run_analysis(asset, plan)["rows"] == [[expected]]


def test_named_date_decimal_and_text_filters_are_combined(asset):
    plan = AnalysisPlan(operation="sum", measure="Amount (m)", filters=[
        {"column": "Recorded on", "operator": "gte", "value": "2026-01-02"},
        {"column": "Amount (m)", "operator": "lt", "value": 0.2},
        {"column": "Region (A)", "operator": "eq", "value": "O'Reilly"},
    ])
    assert run_analysis(asset, plan)["rows"] == [[0.1]]


def test_empty_results_and_zero_are_distinct(asset):
    filters = [{"column": "Region (A)", "operator": "eq", "value": "Not present"}]
    assert run_analysis(asset, AnalysisPlan(operation="count", filters=filters))["rows"] == [[0]]
    assert run_analysis(asset, AnalysisPlan(operation="count", groupBy="Region (A)", filters=filters))["rows"] == []
    for operation in ("sum", "avg", "min", "max"):
        assert run_analysis(asset, AnalysisPlan(operation=operation, measure="Units", filters=filters))["rows"] == [[None]]


def test_wire_plan_preserves_missing_filter_operand(asset):
    plan = AnalysisPlan(operation="count", filters=[{"column": "Units", "operator": "eq", "value": None}])
    result = run_analysis(asset, plan)
    assert result["plan"] == {
        "operation": "count", "filters": [{"column": "Units", "operator": "eq", "value": None}],
    }
    assert run_analysis(asset, AnalysisPlan.model_validate(result["plan"])) == result


def test_blank_lines_are_not_records_but_explicit_empty_fields_are(tmp_path):
    asset = _asset(tmp_path, 'Amount\n\n""\n0\n', [_column("Amount", "number", unit="")])
    assert run_analysis(asset, AnalysisPlan(operation="count"))["rows"] == [[2]]
    result = run_analysis(asset, AnalysisPlan(operation="sum", measure="Amount"))
    assert result["rows"] == [[0]]
    assert result["unit"] is None


def test_exact_large_and_mixed_precision_values(tmp_path):
    asset = _asset(
        tmp_path,
        "Group,Amount\nLarge,999999999999999999999.999999999\nLarge,0.000000001\n"
        "Mixed,1e-9\nMixed,1.2300000000\nSmall,0\n",
        [_column("Group", "string"), _column("Amount", "number")],
    )
    grouped = run_analysis(asset, AnalysisPlan(operation="sum", measure="Amount", groupBy="Group"))
    assert grouped["rows"] == [["Large", "1000000000000000000000"], ["Mixed", 1.230000001], ["Small", 0]]
    plan = AnalysisPlan(
        operation="max", measure="Amount",
        filters=[{"column": "Amount", "operator": "eq", "value": "999999999999999999999.999999999"}],
    )
    assert run_analysis(asset, plan)["rows"] == [["999999999999999999999.999999999"]]
    avg = run_analysis(asset, AnalysisPlan(operation="avg", measure="Amount"))
    assert avg["rows"] == [["200000000000000000000.2460000002"]]


@pytest.mark.parametrize(
    "plan",
    [
        {"operation": "count", "sql": "unexpected"},
        {"operation": "count", "filters": [{"column": "Units", "operator": "eq", "value": True}]},
        {"operation": "count", "filters": [{"column": "Units", "operator": "eq", "value": float("inf")}]},
        {"operation": "count", "filters": [{"column": "Units", "operator": "eq", "value": 2, "extra": 1}]},
        {"operation": "count", "groupBy": ["Region (A)"]},
    ],
)
def test_plan_schema_refuses_extra_or_untyped_fields(plan):
    with pytest.raises(ValidationError):
        AnalysisPlan.model_validate(plan)


@pytest.mark.parametrize(
    "plan",
    [
        AnalysisPlan(operation="sum"),
        AnalysisPlan(operation="count", measure="Unknown"),
        AnalysisPlan(operation="count", groupBy="region (a)"),
        AnalysisPlan(operation="sum", measure="Region (A)"),
        AnalysisPlan(operation="count", filters=[{"column": "Units", "operator": "eq", "value": "2.0"}]),
        AnalysisPlan(operation="count", filters=[{"column": "Units", "operator": "gt", "value": None}]),
        AnalysisPlan(operation="count", filters=[{"column": "Recorded on", "operator": "eq", "value": "2026-2-1"}]),
    ],
)
def test_bad_plan_semantics_are_rejected(asset, plan):
    with pytest.raises(ValueError):
        run_analysis(asset, plan)


def test_nonadditive_ratios_can_be_compared_but_not_summed_or_averaged(asset):
    asset["columns"][2]["aggregatable"] = False
    for operation in ("sum", "avg"):
        with pytest.raises(ValueError, match="additive numeric"):
            run_analysis(asset, AnalysisPlan(operation=operation, measure="Amount (m)"))
    assert run_analysis(asset, AnalysisPlan(operation="max", measure="Amount (m)"))["rows"] == [[0.2]]


@pytest.mark.parametrize(
    ("contents", "types"),
    [
        ("A,A\n1,2\n", ["integer", "integer"]),
        ("A,C\n1,2\n", ["integer", "integer"]),
        ("A,B\n1\n", ["integer", "integer"]),
        ('A,B\n"not closed,12\n', ["string", "integer"]),
        ("A,B\nx,unknown-value\n", ["string", "integer"]),
        ("A,B\nx,9223372036854775808\n", ["string", "integer"]),
        ("A,B\nx,2026-02-29\n", ["string", "date"]),
        ("A,B\nx,0.0000000001\n", ["string", "number"]),
        ("A,B\nx,999999999999999999999.9999999995\n", ["string", "number"]),
        ("A,B\nx,NaN\n", ["string", "number"]),
        (b"A,B\nx,\xff\n", ["string", "string"]),
    ],
)
def test_closed_ingest_even_when_bad_cells_are_not_selected(tmp_path, contents, types):
    asset = _asset(tmp_path, contents, [_column("A", types[0]), _column("B", types[1])])
    with pytest.raises(ValueError) as exc:
        run_analysis(asset, AnalysisPlan(operation="count"))
    assert "unknown-value" not in str(exc.value)


def test_verification_and_workload_fail_closed(asset, monkeypatch):
    count = AnalysisPlan(operation="count")
    with pytest.raises(ValueError, match="not enabled"):
        run_analysis({**asset, "format": "xlsx"}, count)
    with pytest.raises(ValueError, match="not enabled"):
        run_analysis({**asset, "analysisEnabled": False}, count)
    with pytest.raises(ValueError, match="column"):
        run_analysis({**asset, "columns": [asset["columns"][0]] * 2}, count)
    with pytest.raises(ValueError, match="catalog digest"):
        run_analysis({**asset, "sha256": "0" * 64}, count)
    with monkeypatch.context() as bounds:
        bounds.setattr(analysis, "_MAX_BYTES", 10)
        with pytest.raises(ValueError, match="size limit"):
            run_analysis(asset, count)
    with monkeypatch.context() as bounds:
        bounds.setattr(analysis, "_MAX_ROWS", 2)
        with pytest.raises(ValueError, match="row or cell limit"):
            run_analysis(asset, count)
    with monkeypatch.context() as bounds:
        bounds.setattr(analysis, "_MAX_GROUPS", 2)
        with pytest.raises(ValueError, match="group limit"):
            run_analysis(asset, AnalysisPlan(operation="count", groupBy="Region (A)"))


def test_csv_protects_text_and_headers_without_mutating_the_result(tmp_path):
    asset = _asset(
        tmp_path, '"=Group",Amount\n"  =1+1",-12\n"＠sample",0\n"\tplain",\n',
        [_column("=Group", "string"), _column("Amount", "integer")],
    )
    result = run_analysis(asset, AnalysisPlan(operation="sum", measure="Amount", groupBy="=Group"))
    assert result["rows"] == [["\tplain", None], ["  =1+1", -12], ["＠sample", 0]]
    content = csv_bytes(result).decode("utf-8")
    assert list(csv.reader(io.StringIO(content))) == [
        ["'=Group", "value"], ["'\tplain", ""], ["'  =1+1", "-12"], ["'＠sample", "0"],
    ]
    assert result["columns"] == ["=Group", "value"]
    assert result["rows"][1] == ["  =1+1", -12]


def _mock_model(monkeypatch, handler):
    client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(analysis.httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs))


def _response(proposal):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(proposal)}, "finish_reason": "stop"}],
    })


def _ask(asset, question="How many rows?"):
    return asyncio.run(propose_analysis(
        asset, question, base_url="https://example.jp/v1/", model="test-model", api_key="test-key",
    ))


def test_proposal_sends_only_schema_and_never_executes(asset, monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        assert request.url == httpx.URL("https://example.jp/v1/chat/completions")
        assert request.headers["Authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        user = json.loads(body["messages"][1]["content"])
        assert set(user) == {"catalog", "question"}
        assert set(user["catalog"]) == {"title", "columns"}
        assert user["catalog"]["title"] == asset["title"]
        for value in (str(asset["path"]), asset["sha256"], asset["sourceUrl"], "O'Reilly"):
            assert value.encode("utf-8") not in request.content
        return _response({"plan": {"operation": "count"}, "clarification": None})

    _mock_model(monkeypatch, handle)
    assert _ask(asset) == {"plan": {"operation": "count", "filters": []}, "clarification": None}
    assert len(requests) == 1


def test_proposal_preserves_a_precise_numeric_json_operand(asset, monkeypatch):
    content = (
        '{"plan":{"operation":"count","filters":[{"column":"Amount (m)","operator":"eq",'
        '"value":10000000000.000000001}]},"clarification":null}'
    )
    _mock_model(monkeypatch, lambda _: httpx.Response(200, json={"choices": [{"message": {"content": content}}]}))
    result = _ask(asset)
    assert result["plan"]["filters"][0]["value"] == "10000000000.000000001"


def test_valid_clarification_and_invalid_question(asset, monkeypatch):
    _mock_model(monkeypatch, lambda _: _response({"plan": None, "clarification": "Which column?"}))
    assert _ask(asset) == {"plan": None, "clarification": "Which column?"}
    with pytest.raises(ValueError, match="nonempty"):
        _ask(asset, "  ")


@pytest.mark.parametrize(
    "proposal",
    [
        {"plan": {"operation": "count", "sql": "raw-text"}, "clarification": None},
        {"plan": {"operation": "avg", "measure": "Unknown"}, "clarification": None},
        {"plan": {"operation": "count"}, "clarification": "Which column?"},
        {"plan": None, "clarification": None},
    ],
)
def test_invalid_proposal_is_a_validation_error(asset, monkeypatch, proposal):
    _mock_model(monkeypatch, lambda _: _response(proposal))
    with pytest.raises(ValueError) as exc:
        _ask(asset)
    assert "raw-text" not in str(exc.value)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(503, text="private-body"),
        httpx.Response(200, json={"wrong": "private-body"}),
        httpx.Response(200, json={"choices": [{"message": {"content": "private-body"}}]}),
        httpx.Response(200, content=b"x" * (analysis._MAX_MODEL_BYTES + 1)),
        httpx.ConnectError("private-body"),
    ],
)
def test_service_and_protocol_failures_are_distinct_and_not_retried(asset, monkeypatch, reply):
    attempts = []

    def handle(request):
        attempts.append(request)
        if isinstance(reply, Exception):
            raise reply
        return reply

    _mock_model(monkeypatch, handle)
    with pytest.raises(ModelUnavailable) as exc:
        _ask(asset, "private-question")
    assert len(attempts) == 1
    assert "private-body" not in str(exc.value)
    assert "private-question" not in str(exc.value)
