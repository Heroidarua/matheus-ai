"""Provider-agnostic chat-completion retry client shared by chat and workers."""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable


CompletionRequest = Callable[..., Awaitable[Any]]


class AgentModelClient:
    """Build and submit model requests without depending on FastAPI request state."""

    def __init__(
        self,
        *,
        base_payload: dict[str, Any],
        request_completion: CompletionRequest,
        headers: dict[str, str],
        base_url: str,
        inferx_selected: bool = False,
        fallback_base_url: str = "",
        fallback_model_name: str = "",
        fallback_headers: dict[str, str] | None = None,
        fallback_on_transient: bool = False,
        tool_call_max_tokens: int = 8192,
    ) -> None:
        self.base_payload = dict(base_payload)
        self.request_completion = request_completion
        self.headers = dict(headers)
        self.base_url = base_url
        self.inferx_selected = bool(inferx_selected)
        self.fallback_base_url = fallback_base_url
        self.fallback_model_name = fallback_model_name
        self.fallback_headers = dict(fallback_headers or {})
        self.fallback_on_transient = bool(fallback_on_transient)
        self.tool_call_max_tokens = int(tool_call_max_tokens)

    async def complete(self, client: Any, messages: list[dict[str, Any]], use_tools: bool) -> Any:
        payload = dict(self.base_payload)
        payload["messages"] = messages
        if use_tools:
            payload["max_tokens"] = self.tool_call_max_tokens

        response = None
        for attempt in range(3):
            response = await self.request_completion(
                client, payload, self.headers, self.base_url
            )
            if response.status_code in {429, 500, 502, 503, 504} and self.inferx_selected:
                print("Experimental model unavailable/rate-limited; retrying with the primary model.")
                fallback_payload = dict(payload)
                fallback_payload["model"] = self.fallback_model_name
                return await self.request_completion(
                    client,
                    fallback_payload,
                    self.fallback_headers,
                    self.fallback_base_url,
                )
            if response.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                break
            retry_after = response.headers.get("retry-after")
            try:
                delay = (
                    min(max(float(retry_after), 0.5), 4.0)
                    if retry_after
                    else 1.0 * (2 ** attempt)
                )
            except (TypeError, ValueError):
                delay = 1.0 * (2 ** attempt)
            print(
                f"Model provider HTTP {response.status_code}; "
                f"retry {attempt + 1}/2 in {delay:.1f}s"
            )
            await asyncio.sleep(delay)
        if (
            self.fallback_on_transient
            and response is not None
            and response.status_code in {429, 500, 502, 503, 504}
            and self.fallback_base_url
            and self.fallback_model_name
        ):
            print(
                f"Primary model returned HTTP {response.status_code}; "
                f"trying configured fallback {self.fallback_model_name}."
            )
            fallback_payload = dict(payload)
            fallback_payload["model"] = self.fallback_model_name
            return await self.request_completion(
                client, fallback_payload, self.headers, self.fallback_base_url
            )
        return response
