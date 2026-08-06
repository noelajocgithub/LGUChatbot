"""JSON recovery from thinking-model output.

The chat model (``gemma4:e2b``) emits reasoning and fences its JSON, so every
§7.3 / §7.5 / §7.8 structured call depends on this module. The router
(``llama3.2:1b``) is not a thinking model but still prefaces and fences JSON.
"""

from __future__ import annotations

import pytest

from app.core.llm_output import extract_json, extract_json_text, strip_reasoning

ROUTER_PAYLOAD = {
    "intent": "factual_lookup",
    "doc_types": ["ordinance"],
    "as_of_date": "2026-03-01",
    "temporal_mode": "current",
    "needs_documents": True,
    "needs_catalog": False,
    "search_terms": ["business", "permit", "fee"],
    "rewritten_query": "business permit fee",
}


class TestStripReasoning:
    @pytest.mark.parametrize("tag", ["think", "thinking", "reasoning", "scratchpad"])
    def test_removes_each_known_wrapper(self, tag):
        raw = f'<{tag}>The user wants the fee.</{tag}>{{"a": 1}}'
        assert strip_reasoning(raw) == '{"a": 1}'

    def test_is_case_insensitive_and_tolerates_whitespace_in_tags(self):
        assert strip_reasoning('< THINK >musing</ think >{"a": 1}') == '{"a": 1}'

    def test_removes_several_blocks(self):
        raw = '<think>one</think>{"a": 1}<think>two</think>'
        assert strip_reasoning(raw) == '{"a": 1}'

    def test_an_unclosed_opener_discards_the_remainder(self):
        """A truncated generation must not leak reasoning into the payload."""
        assert strip_reasoning('{"a": 1}<think>cut off mid-thought') == '{"a": 1}'

    def test_text_without_reasoning_is_unchanged(self):
        assert strip_reasoning('{"a": 1}') == '{"a": 1}'

    def test_empty_input(self):
        assert strip_reasoning("") == ""


class TestExtractJson:
    def test_bare_json_object(self):
        assert extract_json('{"a": 1}') == {"a": 1}

    def test_json_array(self):
        assert extract_json("[1, 2, 3]") == [1, 2, 3]

    def test_after_a_reasoning_block(self):
        raw = (
            "<think>The query asks about fees, so intent is factual_lookup.</think>\n"
            '{"intent": "factual_lookup"}'
        )
        assert extract_json(raw) == {"intent": "factual_lookup"}

    def test_inside_a_json_code_fence(self):
        raw = 'Here you go:\n```json\n{"intent": "service_inquiry"}\n```'
        assert extract_json(raw) == {"intent": "service_inquiry"}

    def test_inside_a_bare_code_fence(self):
        raw = '```\n{"intent": "status_check"}\n```'
        assert extract_json(raw) == {"intent": "status_check"}

    def test_with_leading_and_trailing_prose(self):
        raw = 'Sure! Here is the result: {"a": 1} — let me know if you need more.'
        assert extract_json(raw) == {"a": 1}

    def test_reasoning_plus_fence_plus_prose_together(self):
        raw = (
            "<think>Routing this one.</think>\n"
            "Here is the JSON you asked for:\n"
            "```json\n"
            + str(ROUTER_PAYLOAD)
            .replace("'", '"')
            .replace("True", "true")
            .replace("False", "false")
            + "\n```\nHope that helps."
        )
        assert extract_json(raw) == ROUTER_PAYLOAD

    def test_braces_inside_strings_do_not_truncate_the_object(self):
        """An ordinance title containing a brace must not cut the payload short."""
        raw = 'noise {"title": "Ordinance {2023} on fees", "n": 2} trailing'
        assert extract_json(raw) == {"title": "Ordinance {2023} on fees", "n": 2}

    def test_escaped_quotes_inside_strings_are_handled(self):
        raw = r'prefix {"title": "the \"Meat Code\"", "n": 1} suffix'
        assert extract_json(raw) == {"title": 'the "Meat Code"', "n": 1}

    def test_nested_structures_survive(self):
        raw = '<think>x</think>{"a": {"b": [1, {"c": 2}]}}'
        assert extract_json(raw) == {"a": {"b": [1, {"c": 2}]}}

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "I cannot answer that.",
            "<think>only reasoning, no answer</think>",
            "{unbalanced: ",
            "not json at all {{{",
        ],
    )
    def test_absent_or_broken_json_returns_none_rather_than_raising(self, raw):
        """The caller decides between the repair retry and the documented fallback."""
        assert extract_json(raw) is None
        assert extract_json_text(raw) is None

    def test_the_first_valid_payload_wins_when_several_appear(self):
        raw = '{"first": 1} then {"second": 2}'
        assert extract_json(raw) == {"first": 1}
