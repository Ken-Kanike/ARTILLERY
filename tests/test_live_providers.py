"""
Artilery — Do the real AI providers still answer the way shared/providers.py expects?

Sends a made-up key to each provider and checks that it is refused properly,
which shows that the address, path and headers are right. No real key is used.
Runs only when LIVE_PROVIDERS is set, because it needs the internet.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from shared import providers
from shared.providers import PROVIDERS, Connection, ProviderError, complete, list_models

pytestmark = pytest.mark.skipif(not os.getenv("LIVE_PROVIDERS"), reason="LIVE_PROVIDERS is not set")


@pytest.mark.parametrize("provider,model,address", [
    ("gemini", "gemini-3.5-flash-lite", ""), ("openai", "gpt-5-mini", ""), ("groq", "llama-3.3-70b-versatile", ""),
    ("xai", "grok-4", ""), ("anthropic", "claude-haiku-4-5", ""), ("openrouter", "openai/gpt-5-mini", ""),
    ("custom", "mistral-small-latest", "https://api.mistral.ai/v1"),
])
def test_a_made_up_key_is_refused(provider, model, address, monkeypatch) -> None:
    answers = []
    send = providers._send

    async def watch(*args):
        answers.append(await send(*args))
        return answers[-1]

    monkeypatch.setattr(providers, "_send", watch)
    connection = Connection(PROVIDERS[provider], "made-up-key-for-a-test", address)
    with pytest.raises(ProviderError, match="did not accept the key"):
        asyncio.run(list_models(connection))
    with pytest.raises(ProviderError, match="did not accept the key"):
        asyncio.run(complete(connection, model, "Hello"))
    for status, body in answers:
        print(provider, status, str(body)[:160])
        assert status in (400, 401, 403) and isinstance(body, dict), "not an answer from the provider's API"
