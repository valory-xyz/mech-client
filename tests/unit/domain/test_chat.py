# -*- coding: utf-8 -*-
# ------------------------------------------------------------------------------
#
#   Copyright 2026 Valory AG
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.
#
# ------------------------------------------------------------------------------

"""Tests for the chat contract."""

import json
from typing import Any, Dict

import pytest

from mech_client.domain.delivery import DeliveryResult
from mech_client.domain.delivery import chat as chat_module
from mech_client.domain.delivery.chat import chat_report, is_chat_prompt


def test_a_chat_prompt_is_a_json_list_of_messages() -> None:
    """Only a non-empty list of {role, ...} messages is a chat."""
    assert is_chat_prompt(json.dumps([{"role": "user", "content": "hi"}]))
    assert not is_chat_prompt("Will it rain?")
    assert not is_chat_prompt("[]")
    assert not is_chat_prompt(json.dumps([{"content": "no role"}]))
    assert not is_chat_prompt(json.dumps({"role": "user"}))


def test_the_completion_is_found_in_parse_order() -> None:
    """The delivery itself, response/result, then content/text/completion."""
    assert chat_report("plain words") == {"completion": "plain words", "usage": {}}
    assert chat_report({"text": "a"}) == {"completion": "a", "usage": {}}
    assert chat_report({"response": {"completion": "b"}}) == {
        "completion": "b",
        "usage": {},
    }
    nested = {
        "result": json.dumps(
            {
                "choices": [{"message": {"content": "c"}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2, "x": "y"},
            }
        )
    }
    assert chat_report(nested) == {
        "completion": "c",
        "usage": {"prompt_tokens": 4, "completion_tokens": 2},
    }
    assert chat_report(json.dumps({"result": "d"})) == {"completion": "d", "usage": {}}


@pytest.mark.parametrize(
    ("delivery", "completion"),
    [
        ({"content": "c", "text": "t", "completion": "x"}, "c"),
        ({"text": "t", "completion": "x"}, "t"),
        ({"content": 1, "text": "t"}, "t"),  # only a string counts
        ({"response": {"text": "r"}, "result": {"text": "s"}}, "r"),
        ({"result": {"text": "s"}, "response": {"text": "r"}}, "r"),
    ],
)
def test_the_first_candidate_in_parse_order_wins(
    delivery: Any, completion: str
) -> None:
    """content beats text beats completion, and response beats result."""
    report = chat_report(delivery)
    assert report is not None
    assert report["completion"] == completion


@pytest.mark.parametrize("text", ["42", "true", "null", '["a"]', '{"answer": 42}'])
def test_a_completion_that_is_valid_json_is_still_the_completion(text: str) -> None:
    """A model asked for a number answers "42": that text is the completion."""
    assert chat_report({"result": text}) == {"completion": text, "usage": {}}
    assert chat_report(text) == {"completion": text, "usage": {}}


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        ({"prompt_tokens": "n/a", "completion_tokens": None}, {}),
        ({"prompt_tokens": 4}, {"prompt_tokens": 4}),
        ({"prompt_tokens": True, "completion_tokens": 2}, {"completion_tokens": 2}),
        ([4, 2], {}),
    ],
)
def test_usage_takes_only_integer_counts(usage: Any, expected: Dict[str, int]) -> None:
    """An untrusted usage block never raises; only integer counts are reported."""
    report = chat_report({"content": "c", "usage": usage})
    assert report == {"completion": "c", "usage": expected}


TALLY = {
    "input_tokens": 18,
    "output_tokens": 9,
    "total_tokens": 27,
    "input_cost": 0,
    "output_cost": 0,
    "extra_cost": 1.21e-05,
    "total_cost": 1.21e-05,
    "unpriced_calls": 0,
}
TALLY_USAGE = {"prompt_tokens": 18, "completion_tokens": 9}


def _onchain(result: Any, tally: Any = None) -> Dict[str, Any]:
    """The delivery file a mech stores for a request.

    :param result: the tool's result
    :param tally: the mech's ``cost_dict``, left out when None
    :return: the delivery
    """
    delivery: Dict[str, Any] = {"requestId": 1, "result": result, "prompt": "p"}
    if tally is not None:
        delivery["cost_dict"] = tally
    return delivery


def _offchain(result: Any, tally: Any = None) -> Dict[str, Any]:
    """The envelope a mech answers an off-chain request with.

    :param result: the tool's result
    :param tally: the mech's ``cost_dict``, left out when None
    :return: the envelope
    """
    return {"request_id": "1", "status": "ok", "response": _onchain(result, tally)}


@pytest.mark.parametrize("wrap", [_onchain, _offchain])
@pytest.mark.parametrize("as_string", [False, True])
def test_usage_falls_back_to_the_mech_tally(wrap: Any, as_string: bool) -> None:
    """A plain-text result takes its usage from the cost_dict beside it."""
    delivery = wrap("the answer", TALLY)
    report = chat_report(json.dumps(delivery) if as_string else delivery)
    assert report == {"completion": "the answer", "usage": TALLY_USAGE}


@pytest.mark.parametrize("wrap", [_onchain, _offchain])
def test_usage_in_the_message_beats_the_mech_tally(wrap: Any) -> None:
    """A message that reports its own usage is not overridden."""
    message = json.dumps({"content": "c", "usage": {"prompt_tokens": 4}})
    report = chat_report(wrap(message, TALLY))
    assert report == {"completion": "c", "usage": {"prompt_tokens": 4}}


@pytest.mark.parametrize(
    ("tally", "expected"),
    [
        (None, {}),
        ("n/a", {}),
        ([18, 9], {}),
        ({}, {}),
        ({"input_tokens": 0, "output_tokens": 0}, {}),
        ({"input_tokens": 18, "output_tokens": 0}, {"prompt_tokens": 18}),
        ({"output_tokens": 9}, {"completion_tokens": 9}),
        ({"input_tokens": "18", "output_tokens": 9.0}, {}),
        ({"input_tokens": True, "output_tokens": -1}, {}),
        ({"prompt_tokens": 18, "completion_tokens": 9}, {}),
    ],
)
def test_the_mech_tally_gives_only_counts_above_zero(
    tally: Any, expected: Dict[str, int]
) -> None:
    """An untrusted tally never raises; a zero count is not a reported count."""
    for wrap in (_onchain, _offchain):
        report = chat_report(wrap("the answer", tally))
        assert report == {"completion": "the answer", "usage": expected}


def test_a_tally_outside_the_delivery_wrappers_is_not_read() -> None:
    """A cost_dict inside the message, or beside a bare message, is not the mech's."""
    assert chat_report({"content": "c", "cost_dict": TALLY}) == {
        "completion": "c",
        "usage": {},
    }
    inner = {"content": "c", "cost_dict": TALLY}
    assert chat_report({"response": inner}) == {"completion": "c", "usage": {}}


def test_the_tally_nearest_the_message_wins() -> None:
    """An envelope's own cost_dict does not hide the response's."""
    outer = {"input_tokens": 1, "output_tokens": 1}
    envelope = {"cost_dict": outer, "response": _onchain("the answer", TALLY)}
    assert chat_report(envelope) == {"completion": "the answer", "usage": TALLY_USAGE}
    envelope = {"cost_dict": outer, "response": _onchain("the answer")}
    assert chat_report(envelope) == {
        "completion": "the answer",
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }


def test_an_empty_content_beside_a_tool_call_adds_no_blank_lead() -> None:
    """The completion is the tool-call block alone."""
    report = chat_report({"content": "", "tool_calls": [{"function": {"name": "t"}}]})
    assert report == {"completion": "```bash\nt\n```", "usage": {}}


BLOCK = "```bash\nt\n```"
# per delivery key: an object using it that yields a completion, and one that does not
YIELDING = {
    "response": ({"response": "r"}, "r"),
    "result": ({"result": "r"}, "r"),
    "content": ({"content": "r"}, "r"),
    "text": ({"text": "r"}, "r"),
    "completion": ({"completion": "r"}, "r"),
    "tool_calls": ({"tool_calls": [{"function": {"name": "t"}}]}, BLOCK),
    "choices": ({"choices": [{"message": {"content": "r"}}]}, "r"),
}
NOT_YIELDING = {
    "response": {"response": 5},
    "result": {"result": None},
    "content": {"content": 1},
    "text": {"text": []},
    "completion": {"completion": {}},
    "tool_calls": {"tool_calls": "x"},
    "choices": {"choices": []},
}
MESSAGE_KEYS = ["content", "text", "completion", "tool_calls", "choices"]


@pytest.mark.parametrize("key", list(YIELDING))
def test_a_delivery_string_with_each_key_is_decoded_when_it_yields(key: str) -> None:
    """A whole delivery sent as a JSON string is read through its structure."""
    obj, completion = YIELDING[key]
    assert chat_report(json.dumps(obj)) == {"completion": completion, "usage": {}}


@pytest.mark.parametrize("key", list(NOT_YIELDING))
def test_a_delivery_string_with_each_key_stays_text_when_it_does_not(key: str) -> None:
    """Without a completion through the structure, the string is the completion."""
    text = json.dumps(NOT_YIELDING[key])
    assert chat_report(text) == {"completion": text, "usage": {}}


@pytest.mark.parametrize("key", MESSAGE_KEYS)
def test_a_result_string_with_each_message_key_is_decoded_when_it_yields(
    key: str,
) -> None:
    """A result JSON-encoded as a string is read as the message it holds."""
    obj, completion = YIELDING[key]
    report = chat_report({"result": json.dumps(obj)})
    assert report == {"completion": completion, "usage": {}}


@pytest.mark.parametrize(
    "obj",
    [NOT_YIELDING[key] for key in MESSAGE_KEYS]
    + [{"result": "yes"}, {"response": "yes"}, {"answer": 42}],
)
def test_a_result_string_that_is_not_a_message_is_the_completion(obj: Any) -> None:
    """One level only: a model's own JSON answer, wrapper keys included, is kept."""
    text = json.dumps(obj)
    assert chat_report({"result": text}) == {"completion": text, "usage": {}}


@pytest.mark.parametrize(
    "delivery",
    [{"content": ""}, '{"content": ""}', {"result": '{"content": ""}'}],
)
def test_an_empty_completion_reads_the_same_decoded_or_not(delivery: Any) -> None:
    """An empty content is a completion, whether the message came as JSON text or not."""
    assert chat_report(delivery) == {"completion": "", "usage": {}}


def test_a_json_string_literal_is_its_text() -> None:
    """A result JSON-encoded as a string, as mechs usually send it, is decoded."""
    assert chat_report({"result": '"hi"'}) == {"completion": "hi", "usage": {}}


def test_only_role_is_required_of_every_message() -> None:
    """An assistant tool-call message may omit content; every message needs a role."""
    tool_call = {"role": "assistant", "tool_calls": [{"function": {"name": "t"}}]}
    assert is_chat_prompt(json.dumps([{"role": "user", "content": "hi"}, tool_call]))
    assert not is_chat_prompt(json.dumps([{"role": "user"}, {"content": "no role"}]))


def test_a_delivery_result_is_read_through_its_data() -> None:
    """send_request's deliveries values are accepted as they come."""
    delivery = DeliveryResult("ab", data={"result": "e"}, url=None)
    assert chat_report(delivery) == {"completion": "e", "usage": {}}
    assert chat_report(DeliveryResult("ab")) is None  # unreadable gateway


def test_an_unrequested_tool_call_comes_back_as_a_bash_block() -> None:
    """Not dropped: the command, or the call itself, in a fenced bash block."""
    report = chat_report(
        {
            "content": "Running it",
            "tool_calls": [
                {
                    "function": {
                        "name": "bash",
                        "arguments": json.dumps({"command": " ls "}),
                    }
                },
                {"function": {"name": "search", "arguments": {"q": "x"}}},
                {"function": {"name": "raw", "arguments": "--flag"}},
                "not a call",
            ],
        }
    )
    assert report is not None
    assert report["completion"] == (
        'Running it\n\n```bash\nls\n```\n\n```bash\nsearch {"q": "x"}\n```'
        "\n\n```bash\nraw --flag\n```\n\n```bash\ntool\n```"
    )
    only_call = chat_report(
        {"choices": [{"message": {"tool_calls": [{"function": {"name": "t"}}]}}]}
    )
    assert only_call == {"completion": "```bash\nt\n```", "usage": {}}


def test_a_delivery_without_a_completion_is_not_a_chat_report() -> None:
    """Nothing to report rather than a guess."""
    assert chat_report({"answer": "42"}) is None
    assert chat_report([1, 2]) is None
    assert chat_report({"choices": []}) is None


def test_a_malformed_choice_from_an_untrusted_delivery_is_no_crash() -> None:
    """A delivery is the mech's to shape: a string message or choice reports nothing."""
    assert chat_report({"choices": [{"message": "hi"}]}) is None
    assert chat_report({"choices": ["hi"]}) is None


def test_a_decoder_overflow_is_no_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    """A delivery deep enough to overflow json.loads reads as text, never raised.

    How deep that is depends on the interpreter, so the overflow is raised
    directly rather than built.
    """

    def overflow(_text: str) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(chat_module.json, "loads", overflow)
    assert is_chat_prompt("[[[]]]") is False
    report = chat_report({"result": "[[[]]]"})
    assert report is not None
    assert report["completion"] == "[[[]]]"  # undecodable text is the completion


CHAT_MECH_ANSWER = json.dumps(
    {
        "reply": "Your Agent Wallet on Polygon holds 20.80 POL and 1.67 USDC.",
        "action": None,
    }
)
# The chat mech's delivery as Connect's QA received it (mech
# 0x364b8238C7d9a05e0F68F87cfF364b6aBD926fEc on Polygon; reported on
# valory-xyz/mech-client#287, review 6171466696). The siblings of ``result``
# are the mech agent's delivery body (valory-xyz/mech,
# packages/valory/skills/task_execution/behaviours.py: schema_version,
# requestId, result, prompt, tool, cost_dict, metadata, is_offchain), so the
# parser is held to the keys a real body carries, not only to ``result``.
CHAT_MECH_DELIVERY = {"response": {"result": CHAT_MECH_ANSWER}}
CHAT_MECH_BODY = {
    "schema_version": "1",
    "requestId": 123,
    "result": CHAT_MECH_ANSWER,
    "prompt": json.dumps([{"role": "user", "content": "What's in my wallet?"}]),
    "tool": "chat",
    "cost_dict": {},
    "metadata": {"tool_hash": "bafy", "execution_latency_ms": 900},
    "is_offchain": True,
}


@pytest.mark.parametrize(
    "delivery", [CHAT_MECH_DELIVERY, json.dumps(CHAT_MECH_DELIVERY)]
)
def test_the_chat_mechs_nested_result_is_the_completion(delivery: Any) -> None:
    """The chat mech's answer under response.result, as an object or one string."""
    assert chat_report(delivery) == {"completion": CHAT_MECH_ANSWER, "usage": {}}


@pytest.mark.parametrize(
    "delivery",
    [
        {"response": CHAT_MECH_BODY},
        json.dumps({"response": CHAT_MECH_BODY}),
        CHAT_MECH_BODY,
    ],
    ids=["wrapped", "wrapped-string", "body"],
)
def test_the_mech_agents_full_delivery_body_yields_the_answer(delivery: Any) -> None:
    """The body's other keys (prompt, tool, metadata) never pass for the answer."""
    assert chat_report(delivery) == {"completion": CHAT_MECH_ANSWER, "usage": {}}


def test_a_top_level_completion_beside_a_wrapper_is_not_the_message() -> None:
    """The delivery itself is always unwrapped first; only an inner object can stop it."""
    assert chat_report({"content": "a", "result": {"x": 1}}) is None
    assert chat_report({"response": {"content": "a", "result": {"x": 1}}}) == {
        "completion": "a",
        "usage": {},
    }


def test_nested_wrappers_reach_the_message_and_its_usage() -> None:
    """Objects nested under response/result are followed to the message."""
    delivery = {
        "response": {
            "result": {"content": "c", "usage": {"prompt_tokens": 3}},
        }
    }
    assert chat_report(delivery) == {"completion": "c", "usage": {"prompt_tokens": 3}}


def test_an_inner_object_with_its_own_completion_is_the_message() -> None:
    """A wrapper object that holds a completion is not unwrapped further."""
    delivery = {"response": {"content": "a", "result": {"content": "b"}}}
    report = chat_report(delivery)
    assert report is not None
    assert report["completion"] == "a"
