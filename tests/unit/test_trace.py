"""The Trace object (§4.5) — the troubleshooting backbone.

It drives the inspector, it is persisted to ``query_runs.trace``, and tests
assert on it directly. All three depend on it serialising cleanly, so that gets
tested rather than assumed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from app.core.trace import Trace


class TestStages:
    def test_stages_are_retrievable_by_name(self):
        trace = Trace(query_id="abc")
        trace.add("router", took_ms=12.5)
        assert trace.stage("router").took_ms == 12.5

    def test_an_absent_stage_is_none_not_an_error(self):
        """Pipeline tests assert `stage("vector") is None` for out-of-scope queries."""
        assert Trace(query_id="abc").stage("vector") is None

    def test_the_first_stage_wins_when_a_name_repeats(self):
        trace = Trace(query_id="abc")
        trace.add("vector", took_ms=1.0)
        trace.add("vector", took_ms=2.0)
        assert trace.stage("vector").took_ms == 1.0

    def test_notes_can_be_appended_after_the_fact(self):
        trace = Trace(query_id="abc")
        stage = trace.add("rerank")
        stage.note("NullReranker active")
        assert "NullReranker active" in trace.stage("rerank").notes

    def test_order_is_preserved(self):
        trace = Trace(query_id="abc")
        for name in ("router", "vector", "fusion"):
            trace.add(name)
        assert [s.stage for s in trace.stages] == ["router", "vector", "fusion"]


class TestLatency:
    def test_total_is_the_sum_of_stages(self):
        trace = Trace(query_id="abc")
        trace.add("router", took_ms=10.0)
        trace.add("vector", took_ms=5.5)
        assert trace.total_ms == 15.5

    def test_per_stage_latency_is_reported_for_query_runs(self):
        trace = Trace(query_id="abc")
        trace.add("router", took_ms=10.123456)
        assert trace.latency_ms == {"router": 10.12}

    def test_an_empty_trace_has_zero_total(self):
        assert Trace(query_id="abc").total_ms == 0


@dataclass
class Sample:
    name: str
    when: date


class TestSerialisation:
    def test_the_payload_is_json_serialisable(self):
        trace = Trace(query_id="abc")
        trace.add("router", output={"intent": "factual_lookup"})
        assert json.dumps(trace.to_dict())

    def test_dataclasses_in_output_are_converted(self):
        trace = Trace(query_id="abc")
        trace.add("assembly", output=Sample("a", date(2026, 3, 1)))
        payload = trace.to_dict()
        assert payload["stages"][0]["output"] == {"name": "a", "when": "2026-03-01"}

    def test_dates_become_iso_strings(self):
        trace = Trace(query_id="abc")
        trace.add("router", input_summary={"today": date(2026, 3, 1)})
        assert trace.to_dict()["stages"][0]["input_summary"]["today"] == "2026-03-01"

    def test_nested_structures_survive(self):
        trace = Trace(query_id="abc")
        trace.add("vector", output=[{"chunk_id": 1, "meta": {"ranks": [1, 2]}}])
        payload = trace.to_dict()
        assert payload["stages"][0]["output"][0]["meta"]["ranks"] == [1, 2]

    def test_an_unserialisable_value_is_stringified_not_raised(self):
        """A trace that fails to serialise would lose the diagnostic explaining
        the very failure it was recording."""
        trace = Trace(query_id="abc")
        trace.add("generate", output={"model": object()})
        payload = trace.to_dict()
        assert json.dumps(payload)
        assert isinstance(payload["stages"][0]["output"]["model"], str)

    def test_sets_and_tuples_become_lists(self):
        trace = Trace(query_id="abc")
        trace.add("assembly", output={"labels": {"S1"}, "pair": (1, 2)})
        payload = trace.to_dict()
        assert payload["stages"][0]["output"]["labels"] == ["S1"]
        assert payload["stages"][0]["output"]["pair"] == [1, 2]

    def test_non_string_dict_keys_are_coerced(self):
        trace = Trace(query_id="abc")
        trace.add("fusion", output={1: "a"})
        assert json.dumps(trace.to_dict())

    def test_the_query_id_is_carried_for_correlation(self):
        assert Trace(query_id="deadbeef").to_dict()["query_id"] == "deadbeef"

    def test_total_ms_is_included(self):
        trace = Trace(query_id="abc")
        trace.add("router", took_ms=3.0)
        assert trace.to_dict()["total_ms"] == 3.0
