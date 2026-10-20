"""LLM provider abstraction for MindSpace.

Both the AI service (``AI+RAG/ai_server.py``) and the Django project talk to a
large language model.  Historically both hard coded the local Ollama runtime.
This module keeps that local runtime as the default and adds OpenRouter as a
second, hosted provider, selectable through configuration.

The module deliberately depends on nothing but ``requests`` and the standard
library, so it can be imported from the Django project *and* from the
standalone FastAPI service without pulling in either framework.

Configuration (environment variables)
--------------------------------------
``LLM_PROVIDER``            ``ollama`` (default) or ``openrouter``.
``OLLAMA_URL``              base URL of the local runtime.
``OPENROUTER_API_KEY``      API key for OpenRouter (required by that provider).
``OPENROUTER_BASE_URL``     defaults to ``https://openrouter.ai/api/v1``.
``OPENROUTER_HTTP_REFERER`` optional ``HTTP-Referer`` header.
``OPENROUTER_TITLE``        optional ``X-Title`` header.
``LLM_TIMEOUT``             request timeout in seconds (default ``600``).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterator, List, Optional

import requests

PROVIDER_OLLAMA = "ollama"
PROVIDER_OPENROUTER = "openrouter"
SUPPORTED_PROVIDERS = (PROVIDER_OLLAMA, PROVIDER_OPENROUTER)

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_TIMEOUT = 600

_BODY_SNIPPET_LIMIT = 500


class ProviderError(RuntimeError):
    """Raised when a provider call fails or returns an unusable payload."""


def _load_dotenv_if_available() -> None:
    """Load a ``.env`` file when ``python-dotenv`` is installed.

    The Django project loads ``.env`` through its settings module, the AI
    service does not, so the providers load it themselves.  A missing
    ``python-dotenv`` is not an error: environment variables may be injected
    by the process manager instead.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


_load_dotenv_if_available()


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def get_provider_name(default: str = PROVIDER_OLLAMA) -> str:
    """Return the configured provider name, normalised to lower case."""
    return (os.environ.get("LLM_PROVIDER") or default).strip().lower()


def request_override_allowed() -> bool:
    """Whether a request may pick its own provider.

    Disabled by default: the service is unauthenticated, so allowing callers
    to select the provider would let anyone relay conversations to a third
    party.  Set ``LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE=true`` to enable it.
    """
    raw = os.environ.get("LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE")
    if raw is None or raw.strip() == "":
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


def resolve_request_provider(requested: Optional[str]) -> Optional[str]:
    """Return the provider a request asked for, if that is allowed.

    ``None`` means "use the configured provider".
    """
    if not requested:
        return None
    if not request_override_allowed():
        return None
    return requested.strip().lower()


_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$")


def parse_json_object(raw: str) -> Dict[str, Any]:
    """Turn the answer of a model into a JSON object.

    Models do not always answer with nothing but JSON: the answer can be
    wrapped in a markdown code fence or surrounded by prose.  Such an answer
    is still usable, so the JSON object is looked for inside it instead of
    rejecting the whole answer.

    A provider that did not answer with a JSON object at all raises a
    ``ProviderError``.
    """
    text = (raw or "").strip()
    if text.startswith("```"):
        text = _FENCE_RE.sub("", text).strip()

    try:
        data = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ProviderError("the model did not answer with a JSON object")
        try:
            data = json.loads(text[start:end + 1])
        except ValueError as exc:
            raise ProviderError("the model did not answer with a JSON object") from exc

    if not isinstance(data, dict):
        raise ProviderError("the model did not answer with a JSON object")
    return data


class LLMProvider:
    """Minimal contract every provider implements.

    ``complete``  - single prompt in, single completion out.
    ``chat``      - a list of chat messages in, single completion out.
    ``stream``    - a single prompt in, an iterator of text chunks out.

    The class also carries the shared HTTP plumbing: timeouts, status
    handling and error wrapping.
    """

    name = ""
    timeout = DEFAULT_TIMEOUT

    def __init__(self, timeout: Optional[float] = None):
        self.timeout = (
            timeout if timeout is not None else _env_float("LLM_TIMEOUT", DEFAULT_TIMEOUT)
        )

    # -- HTTP plumbing ---------------------------------------------------- #
    def _post(self, url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None, stream: bool = False):
        try:
            response = requests.post(
                url,
                json=payload,
                headers=headers,
                stream=stream,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ProviderError(f"{self.name} request to {url} failed: {exc}") from exc
        return response

    @staticmethod
    def _body_snippet(response: Any) -> str:
        try:
            body = response.text
        except Exception:  # pragma: no cover - defensive, response may be closed
            return "<unreadable body>"
        body = (body or "").strip().replace("\n", " ")
        if len(body) > _BODY_SNIPPET_LIMIT:
            body = body[:_BODY_SNIPPET_LIMIT] + "..."
        return body

    def _raise_for_status(self, response: Any, url: str) -> None:
        if response.status_code >= 400:
            raise ProviderError(
                f"{self.name} returned HTTP {response.status_code} for {url}: "
                f"{self._body_snippet(response)}"
            )

    def _json(self, response: Any, url: str) -> Dict[str, Any]:
        self._raise_for_status(response, url)
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderError(
                f"{self.name} returned a non JSON body for {url}: {self._body_snippet(response)}"
            ) from exc

    # -- contract ---------------------------------------------------------- #
    def complete(
        self,
        model: str,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        raise NotImplementedError

    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float = 0.0,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        raise NotImplementedError

    def stream(
        self,
        model: str,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
    ) -> Iterator[str]:
        raise NotImplementedError


class OllamaProvider(LLMProvider):
    """The local model runtime (Ollama)."""

    name = PROVIDER_OLLAMA

    def __init__(self, base_url: Optional[str] = None, timeout: Optional[float] = None):
        super().__init__(timeout=timeout)
        base = (
            base_url
            or os.environ.get("OLLAMA_URL")
            # Legacy alias: the Django project has always pointed at the local
            # runtime with AI_CHAT_ENDPOINT_6.
            or os.environ.get("AI_CHAT_ENDPOINT_6")
            or DEFAULT_OLLAMA_URL
        )
        self.base_url = base.rstrip("/")

    def _generate_url(self) -> str:
        return f"{self.base_url}/api/generate"

    def _chat_url(self) -> str:
        return f"{self.base_url}/api/chat"

    def complete(
        self,
        model: str,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        url = self._generate_url()
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "temperature": temperature,
            "stream": False,
        }
        if system:
            payload["system"] = system
        if json_schema is not None:
            payload["format"] = json_schema
        elif json_mode:
            payload["format"] = "json"

        data = self._json(self._post(url, payload), url)
        if "response" not in data:
            raise ProviderError(f"{self.name} response is missing the 'response' field")
        return data["response"] or ""

    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float = 0.0,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        url = self._chat_url()
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if json_schema is not None:
            payload["format"] = json_schema
        elif json_mode:
            payload["format"] = "json"

        data = self._json(self._post(url, payload), url)
        message = data.get("message") or {}
        if "content" not in message:
            raise ProviderError(f"{self.name} response is missing 'message.content'")
        return message["content"] or ""

    def stream(
        self,
        model: str,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
    ) -> Iterator[str]:
        url = self._generate_url()
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "temperature": temperature,
            "stream": True,
        }
        if system:
            payload["system"] = system

        response = self._post(url, payload, stream=True)
        try:
            self._raise_for_status(response, url)
            for line in response.iter_lines():
                if not line:
                    continue
                try:
                    data = json.loads(line.decode("utf-8"))
                except ValueError as exc:
                    raise ProviderError(f"{self.name} emitted a malformed stream chunk") from exc
                if data.get("error"):
                    raise ProviderError(f"{self.name} stream error: {data['error']}")
                if data.get("done"):
                    return
                token = data.get("response", "")
                if token:
                    yield token
        finally:
            response.close()


class OpenRouterProvider(LLMProvider):
    """OpenRouter, using its OpenAI compatible ``/chat/completions`` API."""

    name = PROVIDER_OPENROUTER

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        referer: Optional[str] = None,
        title: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        base = base_url or os.environ.get("OPENROUTER_BASE_URL") or DEFAULT_OPENROUTER_BASE_URL
        super().__init__(timeout=timeout)
        self.base_url = base.rstrip("/")
        self.api_key = api_key if api_key is not None else (os.environ.get("OPENROUTER_API_KEY") or "")
        self.referer = referer if referer is not None else (os.environ.get("OPENROUTER_HTTP_REFERER") or "")
        self.title = title if title is not None else (os.environ.get("OPENROUTER_TITLE") or "")

        if not self.api_key:
            raise ProviderError(
                "OPENROUTER_API_KEY is not set; it is required when LLM_PROVIDER=openrouter"
            )

    def _url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.referer:
            headers["HTTP-Referer"] = self.referer
        if self.title:
            headers["X-Title"] = self.title
        return headers

    @staticmethod
    def _messages(prompt: str, system: Optional[str]) -> List[Dict[str, str]]:
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return messages

    def _payload(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        json_mode: bool,
        json_schema: Optional[Dict[str, Any]],
        stream: bool,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": stream,
        }
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "schema": json_schema},
            }
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def complete(
        self,
        model: str,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        url = self._url()
        payload = self._payload(
            model,
            self._messages(prompt, system),
            temperature,
            json_mode,
            json_schema,
            stream=False,
        )
        data = self._json(self._post(url, payload, headers=self._headers()), url)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"{self.name} response contains no choices")
        message = choices[0].get("message") or {}
        if "content" not in message:
            raise ProviderError(f"{self.name} response is missing 'choices[0].message.content'")
        return message["content"] or ""

    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float = 0.0,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        url = self._url()
        payload = self._payload(
            model, messages, temperature, json_mode, json_schema, stream=False
        )
        data = self._json(self._post(url, payload, headers=self._headers()), url)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"{self.name} response contains no choices")
        message = choices[0].get("message") or {}
        if "content" not in message:
            raise ProviderError(f"{self.name} response is missing 'choices[0].message.content'")
        return message["content"] or ""

    def stream(
        self,
        model: str,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
    ) -> Iterator[str]:
        url = self._url()
        payload = self._payload(
            model,
            self._messages(prompt, system),
            temperature,
            False,
            None,
            stream=True,
        )
        response = self._post(url, payload, headers=self._headers(), stream=True)
        try:
            self._raise_for_status(response, url)
            for raw_line in response.iter_lines():
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    return
                try:
                    chunk = json.loads(data)
                except ValueError as exc:
                    raise ProviderError(f"{self.name} emitted a malformed stream chunk") from exc
                error = chunk.get("error")
                if error:
                    raise ProviderError(f"{self.name} stream error: {error}")
                for choice in chunk.get("choices") or []:
                    content = (choice.get("delta") or {}).get("content")
                    if content:
                        yield content
        finally:
            response.close()


def get_provider(name: Optional[str] = None) -> LLMProvider:
    """Build the configured provider.

    ``name`` defaults to the ``LLM_PROVIDER`` environment variable, which
    itself defaults to the local ``ollama`` runtime.
    """
    provider_name = (name or get_provider_name()).strip().lower()
    if provider_name == PROVIDER_OLLAMA:
        return OllamaProvider()
    if provider_name == PROVIDER_OPENROUTER:
        return OpenRouterProvider()
    raise ProviderError(
        f"Unknown LLM provider {provider_name!r}. Supported providers: "
        f"{', '.join(SUPPORTED_PROVIDERS)}"
    )
