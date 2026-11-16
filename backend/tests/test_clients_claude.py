"""The Claude API client, tested against canned responses. No network is used."""

import base64
import json

import httpx
import pytest

from app.clients.base import UpstreamError
from app.clients.claude import ClaudeClient, ClaudeResponseError, image_block, text_block
from tests.fakes import (
    JPEG_BYTES,
    claude_error,
    claude_text_response,
    claude_tool_response,
    failing_http_client,
    http_client,
    recognised,
)

TOOL = {"name": "report_food_items", "description": "x", "input_schema": {"type": "object"}}


def call(handler) -> object:
    client = ClaudeClient(http_client(handler), api_key="not-a-real-key")
    return client.call_tool(
        model="some-model",
        system="You are a test.",
        content=[text_block("2 eggs")],
        tool=TOOL,
        max_tokens=256,
    )


def test_call_tool_returns_the_tool_arguments_and_usage() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=claude_tool_response(recognised()))

    result = call(handler)

    assert result.data == {"items": [recognised()]}
    assert result.usage.input_tokens == 1800
    assert result.usage.output_tokens == 120

    request = seen[0]
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == "not-a-real-key"
    assert request.headers["anthropic-version"] == "2023-06-01"
    body = json.loads(request.content)
    assert body["model"] == "some-model"
    assert body["max_tokens"] == 256
    assert body["system"] == "You are a test."
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "2 eggs"}]}]
    assert body["tools"] == [TOOL]
    # The model is forced to answer through the tool.
    assert body["tool_choice"] == {"type": "tool", "name": "report_food_items"}


def test_image_block_is_base64_encoded() -> None:
    block = image_block("image/jpeg", JPEG_BYTES)
    assert block["type"] == "image"
    assert block["source"]["type"] == "base64"
    assert block["source"]["media_type"] == "image/jpeg"
    assert base64.standard_b64decode(block["source"]["data"]) == JPEG_BYTES


def test_tool_call_is_found_after_a_text_block() -> None:
    body = claude_tool_response(recognised())
    body["content"].insert(0, {"type": "text", "text": "Let me look."})
    assert call(lambda r: httpx.Response(200, json=body)).data["items"][0]["name"] == "boiled egg"


def test_answer_without_a_tool_call_is_a_response_error_that_keeps_usage() -> None:
    with pytest.raises(ClaudeResponseError) as error:
        call(lambda r: httpx.Response(200, json=claude_text_response()))
    assert error.value.usage.input_tokens == 900
    assert error.value.usage.output_tokens == 15


def test_a_call_to_a_different_tool_is_not_accepted() -> None:
    body = claude_tool_response(recognised(), tool_name="some_other_tool")
    with pytest.raises(ClaudeResponseError):
        call(lambda r: httpx.Response(200, json=body))


def test_tool_input_that_is_not_an_object_is_not_accepted() -> None:
    body = claude_tool_response()
    body["content"][0]["input"] = "items: egg"
    with pytest.raises(ClaudeResponseError):
        call(lambda r: httpx.Response(200, json=body))


def test_an_answer_cut_off_at_max_tokens_is_rejected() -> None:
    """A truncated tool call may hold half a list; it must not be used."""
    body = claude_tool_response(recognised(), stop_reason="max_tokens")
    with pytest.raises(ClaudeResponseError) as error:
        call(lambda r: httpx.Response(200, json=body))
    assert error.value.usage.output_tokens == 120


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": "many"}, {"input_tokens": -5}])
def test_missing_or_odd_usage_counts_as_zero(usage: object) -> None:
    body = claude_tool_response(recognised())
    if usage is None:
        del body["usage"]
    else:
        body["usage"] = usage
    result = call(lambda r: httpx.Response(200, json=body))
    assert result.usage.input_tokens == 0
    assert result.usage.output_tokens == 0


@pytest.mark.parametrize(
    ("status_code", "error_type", "expected"),
    [
        (401, "authentication_error", "rejected the API key"),
        (429, "rate_limit_error", "rate limit"),
        (529, "overloaded_error", "overloaded"),
        (400, "invalid_request_error", "HTTP 400, invalid_request_error"),
        (500, "api_error", "HTTP 500, api_error"),
    ],
)
def test_api_errors_raise_upstream_error_without_echoing_the_api_message(
    status_code: int, error_type: str, expected: str
) -> None:
    body = claude_error(error_type, message="details from the API")
    with pytest.raises(UpstreamError) as error:
        call(lambda r: httpx.Response(status_code, json=body))
    assert expected in str(error.value)
    assert "details from the API" not in str(error.value)
    # A plain failure is not a "tokens were spent" error.
    assert not isinstance(error.value, ClaudeResponseError)


def test_unreadable_body_raises_upstream_error() -> None:
    with pytest.raises(UpstreamError):
        call(lambda r: httpx.Response(502, text="<html>Bad Gateway</html>"))


def test_unexpected_json_shape_raises_upstream_error() -> None:
    with pytest.raises(UpstreamError):
        call(lambda r: httpx.Response(200, json=["not", "an", "object"]))


def test_network_failure_raises_upstream_error() -> None:
    client = ClaudeClient(failing_http_client(), api_key="not-a-real-key")
    with pytest.raises(UpstreamError):
        client.call_tool(model="m", system="s", content=[text_block("x")], tool=TOOL, max_tokens=8)


def test_the_api_key_never_appears_in_an_error_message() -> None:
    client = ClaudeClient(failing_http_client(), api_key="not-a-real-key")
    with pytest.raises(UpstreamError) as error:
        client.call_tool(model="m", system="s", content=[text_block("x")], tool=TOOL, max_tokens=8)
    assert "not-a-real-key" not in str(error.value)
