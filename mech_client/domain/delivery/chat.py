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

"""The chat contract: messages in, completion and token usage out.

The prompt is an OpenAI-style ``messages`` list as JSON, and the delivery
carries the completion text plus token usage. The usage is read from the
message when it holds one, and otherwise from the token counts of the mech's
own ``cost_dict``, which sits beside the message in the delivery. A native
tool call the model returns unrequested comes back as a fenced bash block in
the completion rather than being dropped.
"""

import json
from typing import Callable, Dict, Optional, TypedDict, Union

from mech_client.domain.delivery.models import DeliveryResult
from mech_client.utils.types import JSONValue

TEXT_KEYS = ("content", "text", "completion")
WRAPPER_KEYS = ("response", "result")
USAGE_KEYS = ("prompt_tokens", "completion_tokens")
# The mech's tally of a request, and the count each usage key is read from.
TALLY_KEY = "cost_dict"
TALLY_COUNTS = {"prompt_tokens": "input_tokens", "completion_tokens": "output_tokens"}


class ChatReport(TypedDict):
    """A chat delivery's completion, and the token usage the mech reported."""

    completion: str
    usage: Dict[str, int]


def is_chat_prompt(prompt: str) -> bool:
    """
    Whether a prompt is a chat: a non-empty JSON list of ``{role, ...}`` messages.

    Only ``role`` is required: an assistant message carrying ``tool_calls``
    may omit ``content``, as the OpenAI message format allows.

    :param prompt: The prompt string
    :return: True for a chat prompt
    """
    try:
        messages = json.loads(prompt)
    except (ValueError, RecursionError):  # deep nesting overflows the decoder
        return False
    return (
        isinstance(messages, list)
        and bool(messages)
        and all(isinstance(m, dict) and "role" in m for m in messages)
    )


def _parse(value: JSONValue) -> JSONValue:
    """Decode a JSON string, leaving anything else as it is.

    :param value: A delivery field
    :return: The decoded value, or the value itself
    """
    if isinstance(value, str):
        try:
            decoded: JSONValue = json.loads(value)
            return decoded
        except (ValueError, RecursionError):  # an untrusted delivery: any depth
            return value
    return value


def _with_choice(message: Dict[str, JSONValue]) -> Dict[str, JSONValue]:
    """Merge an OpenAI ``choices[0].message`` over the message, if there is one.

    :param message: The message holding the completion
    :return: The merged message, or the message itself
    """
    choices = message.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    inner = first.get("message") if isinstance(first, dict) else None
    if isinstance(inner, dict):  # an untrusted delivery: any shape
        return {**message, **inner}
    return message


def _completion(message: JSONValue) -> Optional[str]:
    """Read the completion out of a message, decoding nothing.

    :param message: The message: a string, or an object with ``choices``,
        ``content``/``text``/``completion`` or ``tool_calls``
    :return: The completion, or None when the message holds none
    """
    if isinstance(message, str):
        return message
    if not isinstance(message, dict):
        return None
    message = _with_choice(message)
    text = _text(message)
    calls = message.get("tool_calls")
    blocks = [_tool_call_block(c) for c in calls] if isinstance(calls, list) else []
    if text is None and not blocks:
        return None
    return "\n\n".join(([text] if text else []) + blocks)


def _wrapper_key(data: Dict[str, JSONValue]) -> Optional[str]:
    """Return the first ``response``/``result`` key a delivery has, if any.

    :param data: The delivery object
    :return: The key, or None
    """
    return next((key for key in WRAPPER_KEYS if key in data), None)


def _unwrap(data: JSONValue) -> JSONValue:
    """Follow ``response``/``result`` through nested objects to the message.

    The delivery itself is always unwrapped first: a top-level completion
    beside a wrapper is not the message. An inner object holding a completion
    of its own is the message. A wrapped string is decoded once, to a message
    only, as :func:`_decode` does.

    :param data: The delivery object
    :return: The message holding the completion
    """
    while isinstance(data, dict):
        key = _wrapper_key(data)
        if key is None:
            return data
        inner = data[key]
        if not isinstance(inner, dict):
            return _decode(inner, _completion)
        if _completion(inner) is not None:
            return inner
        data = inner
    return data


def _delivery_completion(data: Dict[str, JSONValue]) -> Optional[str]:
    """Read the completion out of a delivery object.

    :param data: The delivery: ``response``/``result`` wrappers, or a message
    :return: The completion, or None when the delivery holds none
    """
    return _completion(_unwrap(data))


def _decode(
    value: JSONValue, completion_of: Callable[[Dict[str, JSONValue]], Optional[str]]
) -> JSONValue:
    """Decode one level of a JSON string, only to text or a yielding structure.

    :param value: A delivery field
    :param completion_of: Reads the completion out of an object at this level
    :return: The decoded string or object, or the value itself
    """
    decoded = _parse(value)
    if isinstance(decoded, str):
        return decoded
    if isinstance(decoded, dict) and completion_of(decoded) is not None:
        return decoded
    return value


def _message(data: JSONValue) -> JSONValue:
    """Descend to the message: decode the delivery, then response/result.

    :param data: The delivered content
    :return: The message holding the completion
    """
    return _unwrap(_decode(data, _delivery_completion))


def _tool_call_block(call: JSONValue) -> str:
    """Render one native tool call as a fenced bash block.

    :param call: One entry of the message's ``tool_calls``
    :return: The fenced block
    """
    function = call.get("function") if isinstance(call, dict) else None
    function = function if isinstance(function, dict) else {}
    arguments = _parse(function.get("arguments", ""))
    if isinstance(arguments, dict) and isinstance(arguments.get("command"), str):
        body = str(arguments["command"])
    else:
        name = str(function.get("name") or "tool")
        rendered = arguments if isinstance(arguments, str) else json.dumps(arguments)
        body = f"{name} {rendered}"
    return f"```bash\n{body.strip()}\n```"


def _text(message: Dict[str, JSONValue]) -> Optional[str]:
    """Return the first string among the message's text keys.

    :param message: The message holding the completion
    :return: The text, or None
    """
    for key in TEXT_KEYS:
        value = message.get(key)
        if isinstance(value, str):
            return value
    return None


def _usage(raw: JSONValue) -> Dict[str, int]:
    """Read the integer token counts out of an untrusted usage block.

    :param raw: The message's ``usage``
    :return: Each count the mech reported as an integer (not a boolean)
    """
    usage = raw if isinstance(raw, dict) else {}
    counts: Dict[str, int] = {}
    for key in USAGE_KEYS:
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            counts[key] = value
    return counts


def _tally(data: JSONValue) -> JSONValue:
    """Find the mech's ``cost_dict`` beside the message's ``response``/``result``.

    The walk is the one :func:`_message` does. The tally nearest the message
    is the one returned.

    :param data: The delivered content
    :return: The tally, or None when the delivery holds none
    """
    data = _decode(data, _delivery_completion)
    tally: JSONValue = None
    while isinstance(data, dict):
        key = _wrapper_key(data)
        if key is None:
            break
        tally = data.get(TALLY_KEY, tally)
        inner = data[key]
        if not isinstance(inner, dict) or _completion(inner) is not None:
            break
        data = inner
    return tally


def _tally_usage(raw: JSONValue) -> Dict[str, int]:
    """Read the token counts out of an untrusted mech tally.

    The mech starts every count at 0, so 0 does not say the provider
    reported no tokens: only a count above 0 is taken.

    :param raw: The delivery's ``cost_dict``
    :return: Each count above 0, under its usage key
    """
    tally = raw if isinstance(raw, dict) else {}
    counts: Dict[str, int] = {}
    for key, source in TALLY_COUNTS.items():
        value = tally.get(source)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            counts[key] = value
    return counts


def chat_report(delivery: Union[DeliveryResult, JSONValue]) -> Optional[ChatReport]:
    """
    Read the completion and usage out of a chat delivery.

    The usage is the message's own when it reports any count, and otherwise
    the token counts of the mech's ``cost_dict``.

    None means either that the delivery holds no completion or that it could
    not be fetched (``DeliveryResult.data`` is None); check ``delivery.data``
    first to tell the two apart.

    :param delivery: A :class:`DeliveryResult` from ``send_request``'s
        ``deliveries``, or its content
    :return: The report, or None (see above)
    """
    data = delivery.data if isinstance(delivery, DeliveryResult) else delivery
    message = _message(data)
    completion = _completion(message)
    if completion is None:
        return None
    usage = _with_choice(message).get("usage") if isinstance(message, dict) else None
    return {
        "completion": completion,
        "usage": _usage(usage) or _tally_usage(_tally(data)),
    }
