"""Claude API (Anthropic Messages API). The only module that calls this service.

This client only moves requests and responses. Prompts and tool schemas belong
to the services that use it.

Structured output is obtained by forcing a single tool call: the model must
answer by "calling" the given tool, and the tool's arguments are the result.
"""

import base64
from dataclasses import dataclass

import httpx

from app.clients.base import UpstreamError


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ToolResult:
    """The arguments the model passed to the forced tool, and what the call cost in tokens."""

    data: dict
    usage: Usage


class ClaudeResponseError(UpstreamError):
    """The API answered, and tokens were spent, but the answer is unusable."""

    def __init__(self, message: str, usage: Usage) -> None:
        super().__init__(message)
        self.usage = usage


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def image_block(media_type: str, data: bytes) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(data).decode("ascii"),
        },
    }


class ClaudeClient:
    URL = "https://api.anthropic.com/v1/messages"
    API_VERSION = "2023-06-01"

    def __init__(self, http: httpx.Client, api_key: str, timeout_seconds: float = 60.0) -> None:
        self._http = http
        self._headers = {"x-api-key": api_key, "anthropic-version": self.API_VERSION}
        # Vision calls take longer than the shared client's default timeout.
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)

    def call_tool(
        self, *, model: str, system: str, content: list[dict], tool: dict, max_tokens: int
    ) -> ToolResult:
        """Send one user message and return the arguments of the forced tool call.

        Raises UpstreamError when the API cannot be reached or rejects the
        request, and ClaudeResponseError when it answers without a usable tool
        call.
        """
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": content}],
            "tools": [tool],
            "tool_choice": {"type": "tool", "name": tool["name"]},
        }
        try:
            response = self._http.post(
                self.URL, json=payload, headers=self._headers, timeout=self._timeout
            )
        except httpx.HTTPError as exc:
            raise UpstreamError("The Claude API could not be reached") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise UpstreamError(
                f"The Claude API returned an unreadable response (HTTP {response.status_code})"
            ) from exc
        if not isinstance(body, dict):
            raise UpstreamError("The Claude API returned an unexpected response")

        if response.status_code >= 400:
            raise UpstreamError(self._describe_error(response.status_code, body))

        usage = self._parse_usage(body)
        if body.get("stop_reason") == "max_tokens":
            raise ClaudeResponseError("The Claude API answer was cut off at max_tokens", usage)

        for block in body.get("content") or []:
            if (
                isinstance(block, dict)
                and block.get("type") == "tool_use"
                and block.get("name") == tool["name"]
                and isinstance(block.get("input"), dict)
            ):
                return ToolResult(data=block["input"], usage=usage)
        raise ClaudeResponseError("The Claude API answered without the structured result", usage)

    @staticmethod
    def _describe_error(status_code: int, body: dict) -> str:
        """A short message for a failed call. The API's own error text is not passed on."""
        error = body.get("error")
        error_type = error.get("type") if isinstance(error, dict) else None
        if status_code == 401:
            return "The Claude API rejected the API key"
        if status_code == 429:
            return "The Claude API rate limit was reached"
        if status_code == 529:
            return "The Claude API is overloaded"
        detail = f", {error_type}" if isinstance(error_type, str) else ""
        return f"The Claude API returned HTTP {status_code}{detail}"

    @staticmethod
    def _parse_usage(body: dict) -> Usage:
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}

        def count(key: str) -> int:
            value = usage.get(key)
            return value if isinstance(value, int) and value >= 0 else 0

        return Usage(input_tokens=count("input_tokens"), output_tokens=count("output_tokens"))
