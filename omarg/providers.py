"""Named endpoints for audio generation, speech and lyric writing."""

from dataclasses import dataclass
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

# Presets are editable. The protocol defines the request; the hostname does not.
PRESETS = {
    "OMARG music and voice worker": (
        "worker",
        "http://127.0.0.1:7861",
        "OMARG_WORKER_TOKEN",
    ),
    "Groq": ("chat", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "OpenRouter": ("chat", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "Ollama local": ("ollama", "http://127.0.0.1:11434", ""),
    "Ollama Cloud": ("ollama", "https://ollama.com", "OLLAMA_API_KEY"),
    "OpenAI compatible lyrics": ("chat", "http://127.0.0.1:1234/v1", ""),
    "OpenAI lyrics": ("chat", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "OpenAI compatible speech": ("speech", "http://127.0.0.1:8880/v1", ""),
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@dataclass(frozen=True)
class Endpoint:
    name: str
    preset: str
    url: str
    key_env: str = ""

    def __post_init__(self):
        parsed = urlsplit(self.url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Enter a base URL with its scheme, host, optional port and API path."
            )
        parsed.port  # validate an explicit port before saving
        if self.preset not in PRESETS or not self.name.strip():
            raise ValueError("Choose a provider type and a connection name.")

    @property
    def protocol(self):
        return PRESETS[self.preset][0]


class Provider:
    JSON_LIMIT = 16 * 1024 * 1024
    AUDIO_LIMIT = 512 * 1024 * 1024

    def __init__(self, endpoint, token=""):
        self.endpoint = endpoint
        self.token = token or (
            os.environ.get(endpoint.key_env, "") if endpoint.key_env else ""
        )

    def request(self, route, body=None, audio=False, timeout=60):
        url = self.endpoint.url.rstrip("/") + "/" + route
        headers = {"Accept": "audio/wav" if audio else "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = Request(
            url,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            with build_opener(NoRedirect()).open(req, timeout=timeout) as reply:
                limit = self.AUDIO_LIMIT if audio else self.JSON_LIMIT
                declared = reply.headers.get("Content-Length")
                if declared and int(declared) > limit:
                    raise ValueError(
                        f"{self.endpoint.name} returned more than {limit // 1024 // 1024} MiB."
                    )
                payload = reply.read(limit + 1)
                if len(payload) > limit:
                    raise ValueError(
                        f"{self.endpoint.name} returned more than {limit // 1024 // 1024} MiB."
                    )
                if audio:
                    return payload
                return json.loads(payload)
        except HTTPError as exc:
            explanation = exc.read(2048).decode(errors="replace")
            try:
                detail = json.loads(explanation)
                message = detail.get("error", detail.get("detail", ""))
                explanation = (
                    message.get("message", "")
                    if isinstance(message, dict)
                    else str(message)
                )
            except (ValueError, AttributeError):
                pass
            if self.token:
                explanation = explanation.replace(self.token, "[redacted]")
            raise ValueError(
                f"{self.endpoint.name} returned HTTP {exc.code}. {explanation[:350]}"
            ) from None

    def models(self):
        protocol = self.endpoint.protocol
        if protocol == "ollama":
            rows = self.request("api/tags")["models"]
            return {m["name"]: "lyrics" for m in rows if m.get("name")}
        rows = self.request("v1/models" if protocol == "worker" else "models")["data"]
        if protocol == "worker":
            return {
                m["id"]: m["kind"] for m in rows if m.get("kind") in ("music", "voice")
            }
        kind = "voice" if protocol == "speech" else "lyrics"
        return {
            m["id"]: kind
            for m in rows
            if m.get("id")
            and (
                protocol != "chat"
                or "text"
                in (m.get("architecture", {}).get("output_modalities") or ["text"])
            )
        }

    def lyrics(self, model, brief, draft=""):
        messages = [
            {
                "role": "system",
                "content": "Write lyrics for the producer. Return just the lyrics, preserving requested section labels and language.",
            },
            {
                "role": "user",
                "content": brief + ("\n\nCurrent lyrics:\n" + draft if draft else ""),
            },
        ]
        if self.endpoint.protocol == "ollama":
            result = self.request(
                "api/chat",
                {"model": model, "messages": messages, "stream": False},
                timeout=600,
            )["message"]["content"]
        elif self.endpoint.protocol == "chat":
            result = self.request(
                "chat/completions",
                {"model": model, "messages": messages, "stream": False},
                timeout=600,
            )["choices"][0]["message"]["content"]
        else:
            raise ValueError("Choose a lyrics connection.")
        if not isinstance(result, str) or not result.strip():
            raise ValueError("The model returned no lyric text.")
        return result.strip()

    def audio(self, model, kind, text, *, seconds=8, seed=-1, voice=""):
        if self.endpoint.protocol == "worker":
            return self.request(
                "v1/render",
                {
                    "model": model,
                    "kind": kind,
                    "text": text,
                    "seconds": seconds,
                    "seed": seed,
                },
                audio=True,
                timeout=3600,
            )
        if self.endpoint.protocol == "speech" and kind == "voice":
            return self.request(
                "audio/speech",
                {
                    "model": model,
                    "input": text,
                    "voice": voice,
                    "response_format": "wav",
                },
                audio=True,
                timeout=600,
            )
        raise ValueError("Choose an audio connection with the required capability.")
