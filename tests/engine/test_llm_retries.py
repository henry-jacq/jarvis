"""Providers retry brief 429/5xx errors a couple of times before giving up (no network: a mock transport)."""

import httpx2
import pytest
from pydantic_ai.retries import AsyncHTTPX2TenacityTransport

from jarvis.engine.llm.base import RETRY_ATTEMPTS, _raise_if_retryable, retry_config


def _client(statuses: list[int], seen: list[int]) -> httpx2.AsyncClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        status = statuses[min(len(seen), len(statuses) - 1)]
        seen.append(status)
        return httpx2.Response(status, json={"status": status})

    async def no_sleep(_seconds: float) -> None:
        return None

    transport = AsyncHTTPX2TenacityTransport(
        config=retry_config(sleep=no_sleep), wrapped=httpx2.MockTransport(handler), validate_response=_raise_if_retryable
    )
    return httpx2.AsyncClient(transport=transport)


@pytest.mark.parametrize("first", [429, 503])
async def test_a_brief_error_is_retried_then_succeeds(first: int) -> None:
    seen: list[int] = []
    async with _client([first, 200], seen) as client:
        response = await client.post("https://example.invalid/x", json={})
    assert response.status_code == 200 and seen == [first, 200]


async def test_out_of_retries_returns_the_last_error_response() -> None:
    seen: list[int] = []
    async with _client([503], seen) as client:
        response = await client.post("https://example.invalid/x", json={})
    assert response.status_code == 503 and response.json() == {"status": 503}
    assert len(seen) == RETRY_ATTEMPTS


async def test_client_errors_are_not_retried() -> None:
    seen: list[int] = []
    async with _client([400], seen) as client:
        response = await client.post("https://example.invalid/x", json={})
    assert response.status_code == 400 and seen == [400]
