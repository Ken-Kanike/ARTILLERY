"""
Artilery — The AI providers a visitor can connect with their own key.

Most providers speak OpenAI's chat format. Gemini and Anthropic have their own.
"Custom" is any other server that speaks OpenAI's format, at an address the
visitor types in, so that address is checked before every call: it must be
public, and the connection goes to exactly the address that was checked.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
from dataclasses import dataclass, field
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

import httpx

from shared.config import get_settings

logger = logging.getLogger("artilery.providers")

TIMEOUT_SECONDS = 30
MAX_REPLY_BYTES = 8_000_000
# Reasoning models spend part of the token limit on thinking, before they answer.
THINKING_TOKENS = 3000


class ProviderError(RuntimeError):
    """The provider did not give a usable answer. The message is safe to show."""


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base_url: str
    style: Literal["openai", "gemini", "anthropic"] = "openai"
    key_url: Optional[str] = None
    limit_name: str = "max_completion_tokens"
    # Parts of model names worth suggesting first, best first: quick and cheap ones.
    suggest: tuple[str, ...] = ()


PROVIDERS = {p.id: p for p in (
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta", "gemini",
             "https://aistudio.google.com/apikey", suggest=("flash-lite", "flash")),
    Provider("openai", "OpenAI", "https://api.openai.com/v1", "openai",
             "https://platform.openai.com/api-keys", suggest=("mini", "nano")),
    Provider("groq", "Groq", "https://api.groq.com/openai/v1", "openai",
             "https://console.groq.com/keys", suggest=("gpt-oss", "llama")),
    Provider("xai", "Grok (xAI)", "https://api.x.ai/v1", "openai",
             "https://console.x.ai", suggest=("fast", "mini")),
    Provider("anthropic", "Anthropic Claude", "https://api.anthropic.com/v1", "anthropic",
             "https://platform.claude.com/settings/keys", suggest=("haiku", "sonnet")),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openai",
             "https://openrouter.ai/settings/keys", limit_name="max_tokens", suggest=(":free",)),
    Provider("custom", "Another OpenAI-compatible service", "", "openai", limit_name="max_tokens"),
)}

# Listed by some providers, but not able to hold a conversation.
_NOT_CHAT = re.compile(
    r"embed|whisper|tts|audio|speech|orpheus|realtime|live|image|imagine|dall-e|sora|video|veo|moderation|transcri|guard|"
    r"search|davinci|babbage|computer-use|robotics", re.IGNORECASE)


@dataclass(frozen=True)
class Connection:
    """Everything needed to call one model."""
    provider: Provider
    key: str = field(repr=False)
    base_url: str = ""

    @property
    def url(self) -> str:
        stand_in = get_settings().AI_STAND_IN_URL
        return f"{stand_in}/{self.provider.id}" if stand_in else self.base_url or self.provider.base_url

    @property
    def name(self) -> str:
        return urlsplit(self.base_url).hostname or self.provider.name if self.provider.id == "custom" else self.provider.name

    def headers(self) -> dict[str, str]:
        if self.provider.style == "gemini":
            return {"x-goog-api-key": self.key}
        if self.provider.style == "anthropic":
            return {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        return {"Authorization": f"Bearer {self.key}"}


# ── Addresses that visitors type in ──────────────────────────────────────────

def clean_base_url(text: str) -> str:
    """Return a tidy https address, or raise ProviderError saying what is wrong."""
    try:
        parts = urlsplit(text.strip())
        port = parts.port
    except ValueError as exc:
        raise ProviderError("That is not a valid address.") from exc
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise ProviderError("The address must start with https:// and hold no user name or options, for example https://api.example.com/v1")
    if port not in (None, 443):
        raise ProviderError("Only the standard https port is allowed.")
    path = parts.path.rstrip("/").removesuffix("/chat/completions")
    if not re.fullmatch(r"[a-z0-9.-]+", parts.hostname) or not re.fullmatch(r"[\w./~-]*", path, re.ASCII):
        raise ProviderError("That is not a valid address.")
    return f"https://{parts.hostname}{path}"


def public_address(host: str) -> str:
    """Resolve a host name and return an address, but only if every one is public.

    Without this, a visitor could make the server call machines on its own network.
    """
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)}
    except OSError as exc:
        raise ProviderError(f"{host} could not be found.") from exc
    if not found or any(not (ip := ipaddress.ip_address(a)).is_global or ip.is_multicast for a in found):
        raise ProviderError("That address is not on the public internet.")
    return min(found)


# ── Calls ────────────────────────────────────────────────────────────────────

async def _send(connection: Connection, method: str, path: str, body: Optional[dict[str, Any]] = None) -> tuple[int, Any]:
    """Make one request. Returns the status and the parsed JSON, or None if it was not JSON."""
    url = connection.url + path
    headers = connection.headers()
    extensions: dict[str, Any] = {}
    if connection.provider.id == "custom" and not get_settings().AI_STAND_IN_URL:
        host = urlsplit(url).hostname or ""
        address = await asyncio.to_thread(public_address, host)
        # Connect to the address that was checked. Looking the name up again could give another one.
        url = url.replace(f"https://{host}", f"https://{address}", 1)
        headers["Host"] = host
        extensions["sni_hostname"] = host

    async def run() -> tuple[int, Any]:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False, trust_env=not extensions) as client:
            async with client.stream(method, url, headers=headers, json=body, extensions=extensions) as response:
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_REPLY_BYTES:
                        raise ProviderError(f"{connection.name} sent too much data.")
        try:
            return response.status_code, json.loads(data)
        except ValueError:
            return response.status_code, None

    try:
        return await asyncio.wait_for(run(), TIMEOUT_SECONDS)
    except (httpx.HTTPError, TimeoutError) as exc:
        raise ProviderError(f"{connection.name} could not be reached.") from exc


def _explain(connection: Connection, status: int, model: str = "", data: Any = None) -> str:
    name = connection.name
    # Gemini and Grok answer 400 for a bad key too, and only the message tells it apart.
    bad_key = status == 400 and (not model or "api key" in str(data).lower())
    if status in (401, 403) or bad_key:
        return f"{name} did not accept the key."
    if status == 402:
        return f"{name} says this account has no credit."
    if status == 429:
        return f"The {name} key has no quota left for now."
    if model and status in (400, 404, 422):
        return f"{name} cannot answer with {model}. Choose another model."
    return f"{name} answered with an error (HTTP {status})."


async def list_models(connection: Connection) -> list[str]:
    """Check the key and return the models it can chat with, suggested ones first."""
    provider = connection.provider
    if provider.id == "openrouter":  # its model list is public, so it says nothing about the key
        status, _ = await _send(connection, "GET", "/key")
        if status != 200:
            raise ProviderError(_explain(connection, status))
    path = {"gemini": "/models?pageSize=1000", "anthropic": "/models?limit=1000"}.get(provider.style, "/models")
    status, data = await _send(connection, "GET", path)
    if status == 404 and provider.id == "custom":
        return []  # some servers cannot list models, so the visitor types the name
    if status != 200:
        raise ProviderError(_explain(connection, status))

    data = data if isinstance(data, dict) else {}
    rows = data.get("models" if provider.style == "gemini" else "data") or []
    rows = [r for r in rows if isinstance(r, dict)]
    if provider.style == "gemini":
        names = [str(r.get("name", "")).removeprefix("models/") for r in rows
                 if "generateContent" in (r.get("supportedGenerationMethods") or [])]
        names = [n for n in names if n.startswith("gemini-")]
    else:
        names = [str(r.get("id", "")) for r in rows]
    names = [n for n in dict.fromkeys(names) if valid_model(n) and not _NOT_CHAT.search(n)]
    if not names and provider.id != "custom":
        raise ProviderError(f"This {connection.name} key has no chat models.")

    default = get_settings().GEMINI_MODEL if provider.id == "gemini" else None
    def rank(name: str) -> int:
        if name == default:
            return -1
        return next((i for i, part in enumerate(provider.suggest) if part in name), len(provider.suggest))
    names.sort()
    first = min(names, key=rank, default=None)
    return ([first] if first else []) + [n for n in names if n != first]


def valid_model(name: str) -> bool:
    return re.fullmatch(r"[\w@~][\w.:/@+~-]{0,149}", name, re.ASCII) is not None and ".." not in name


async def complete(
    connection: Connection,
    model: str,
    prompt: str,
    system: Optional[str] = None,
    max_tokens: int = 1024,
    temperature: float = 0.3,
    json_output: bool = False,
) -> str:
    """Ask one model one question and return its text."""
    style = connection.provider.style
    limit = max_tokens + THINKING_TOKENS
    # Temperature and JSON mode go to Gemini only. Many newer models elsewhere refuse them.
    if style == "gemini":
        path = f"/models/{model}:generateContent"
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": limit, "temperature": temperature},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if json_output:
            body["generationConfig"]["responseMimeType"] = "application/json"
    elif style == "anthropic":
        path = "/messages"
        body = {"model": model, "max_tokens": limit, "messages": [{"role": "user", "content": prompt}]}
        if system:
            body["system"] = system
    else:
        path = "/chat/completions"
        messages = [{"role": "system", "content": system}] if system else []
        body = {"model": model, connection.provider.limit_name: limit,
                "messages": [*messages, {"role": "user", "content": prompt}]}

    status, data = await _send(connection, "POST", path, body)
    if status != 200:
        raise ProviderError(_explain(connection, status, model, data))
    text = _read_text(style, data)
    if not text.strip():
        raise ProviderError(f"{connection.name} returned an empty answer.")
    logger.info("LLM | %s | model=%s | response_len=%d", connection.provider.id, model, len(text))
    return text


def _read_text(style: str, data: Any) -> str:
    try:
        if style == "gemini":
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if style == "anthropic":
            return "".join(p["text"] for p in data["content"] if p["type"] == "text")
        content = data["choices"][0]["message"]["content"]
        # Some open models write their thinking into the answer.
        return re.sub(r"^\s*<think>.*?</think>", "", content, flags=re.DOTALL) if isinstance(content, str) else ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
