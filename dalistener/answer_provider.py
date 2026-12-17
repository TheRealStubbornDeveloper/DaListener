"""OpenAI-compatible text transport for the native assistant. No audio or model files."""
import hashlib
import json
from dataclasses import dataclass, field
from typing import Iterator, Protocol
from urllib.parse import urlsplit

import httpx

DEFAULT_BASE = "http://127.0.0.1:8083/v1"


class AnswerBackend(Protocol):
    model: str

    def complete(self, messages: list[dict[str, str]], limit: int) -> Iterator[str]: ...


class ConfigurationError(ValueError):
    """Safe to display without echoing credentials or the server response."""


def provider(base: str) -> tuple[str, str]:
    base = base.strip().rstrip("/")
    parsed = urlsplit(base)
    if (not parsed.hostname or parsed.username is not None or any(c in base for c in "\\?#")
            or any(c.isspace() for c in base)
            or not (base == DEFAULT_BASE or parsed.scheme == "https" or
                    parsed.scheme == "http" and parsed.hostname in
                    {"127.0.0.1", "::1", "localhost", "z440", "basalt-3090"})):
        raise ConfigurationError("Use HTTPS, a loopback URL, or a trusted LAN host.")
    return base, "DaListener/Assistant/" + hashlib.sha256(base.encode()).hexdigest()


@dataclass(frozen=True)
class ChatCompletions:
    base: str
    model: str
    key: str = field(default="", repr=False)

    @classmethod
    def connect(cls, base=DEFAULT_BASE, model="", key=""):
        base, _ = provider(base)
        model = model.strip()
        if base == DEFAULT_BASE and key:
            raise ConfigurationError("Leave the key blank for the HTTP server. Use HTTPS for credentials.")
        if not model:
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            response = httpx.get(base + "/models", headers=headers, timeout=5,
                                 trust_env=False, follow_redirects=False)
            if response.status_code in (404, 405):
                raise ConfigurationError("This server requires a model ID. Enter it in Settings.")
            response.raise_for_status()
            ids = list(dict.fromkeys(row["id"].strip() for row in response.json().get("data", [])
                                     if isinstance(row, dict) and isinstance(row.get("id"), str)
                                     and row["id"].strip()))
            if not ids:
                raise ConfigurationError("No models advertised. Load a chat model or enter its ID in Settings.")
            if len(ids) > 1:
                raise ConfigurationError("Choose a model ID in Settings. Available IDs include " +
                                         ", ".join(ids[:5])[:240])
            model = ids[0]
        return cls(base, model, key)

    def complete(self, messages, limit):
        body = {"model": self.model, "stream": True, "max_tokens": limit, "messages": messages}
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        with httpx.stream("POST", self.base + "/chat/completions", json=body, headers=headers,
                          timeout=30, trust_env=False, follow_redirects=False) as response:
            response.raise_for_status()
            if "application/json" in response.headers.get("content-type", ""):
                answer = json.loads(response.read())["choices"][0]["message"]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError("Empty answer")
                yield answer
                return
            seen = False
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                for item in json.loads(data).get("choices", []):
                    chunk = (item.get("delta") or {}).get("content")
                    if isinstance(chunk, str) and chunk:
                        seen = True
                        yield chunk
            if not seen:
                raise ValueError("Empty answer")


def connect(options):
    """Resolve credentials only for the selected server. The local default is keyless."""
    base, service = provider(options.get("base", DEFAULT_BASE))
    key = options.get("key", "").strip()
    if not key and base != DEFAULT_BASE:
        import keyring
        key = keyring.get_password(service, "api-key") or ""
    return ChatCompletions.connect(base, options.get("model", ""), key)


def remember_key(options):
    key = options.get("key", "").strip()
    if key:
        import keyring
        _, service = provider(options["base"])
        keyring.set_password(service, "api-key", key)
