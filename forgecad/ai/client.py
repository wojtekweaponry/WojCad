# SPDX-License-Identifier: AGPL-3.0-or-later
"""A small client for Anthropic's Messages API, using only the standard library (no new
dependency). It sends one request and returns the decoded reply; the assistant decides
what to do with it."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from forgecad.core.errors import ForgeCadError

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
MODELS = (("claude-sonnet-5-6", "Claude Sonnet 5.6 (fast, recommended)"),
          ("claude-opus-5-6", "Claude Opus 5.6 (more capable, slower)"),
          ("claude-haiku-5-5", "Claude Haiku 5.5 (fastest, simple edits)"),
          ("claude-fable-5-2", "Claude Fable 5.2 (most capable, slowest)"))
DEFAULT_MODEL = MODELS[0][0]


class AssistantError(ForgeCadError):
    pass


class AnthropicClient:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, url: str = API_URL, timeout: float = 120.0):
        if not api_key:
            raise AssistantError("No Claude API key is set: add one in Tools > Claude Settings "
                                 "(or set ANTHROPIC_API_KEY).")
        self.api_key, self.model, self.url, self.timeout = api_key, model, url, timeout

    def create(self, system: list, messages: list, tools: list, max_tokens: int = 4096) -> dict:
        body = json.dumps({"model": self.model, "max_tokens": max_tokens, "system": system,
                           "messages": messages, "tools": tools}).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, method="POST", headers={
            "x-api-key": self.api_key, "anthropic-version": API_VERSION, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
            except Exception:
                pass
            raise AssistantError(_http_message(exc.code, detail)) from None
        except urllib.error.URLError as exc:
            raise AssistantError(f"Could not reach Claude ({exc.reason}). Check the internet connection.") from None
        except TimeoutError:
            raise AssistantError("Claude took too long to answer; try again.") from None
        except ValueError:
            raise AssistantError("Claude's answer could not be read.") from None


def _http_message(code: int, detail: str) -> str:
    plain = {401: "The Claude API key was refused: check it in Tools > Claude Settings.",
             403: "This API key is not allowed to use that model.",
             404: "Claude does not know that model name: choose another in Tools > Claude Settings.",
             429: "Claude is rate-limiting this key: wait a moment and try again.",
             529: "Claude is overloaded right now: try again in a minute."}.get(code)
    if plain is None:
        plain = f"Claude returned an error ({code})."
    return plain + (f" ({detail})" if detail else "")
