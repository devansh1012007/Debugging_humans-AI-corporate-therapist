# Ai.py
"""Client for the AI service.

The Django side never talks to a model directly: it talks to the FastAPI
service in ``AI+RAG/``, which reaches the model through the provider
abstraction in ``llm_providers.py`` (local Ollama runtime or OpenRouter).

Every endpoint is configured through its own environment variable:

* ``AI_CHAT_ENDPOINT``   - ``/chat/stream`` for the therapy model
* ``AI_CHAT_ENDPOINT_2`` - ``/chat/stream`` for the problem solver model
* ``AI_CHAT_ENDPOINT_3`` - ``/summarizer``
* ``AI_CHAT_ENDPOINT_4`` - ``/personality_extractor``
* ``AI_CHAT_ENDPOINT_5`` - ``/assessments``

``AI_SERVICE_TIMEOUT`` bounds every call (default 600 seconds).
"""

import json
import os

import requests

DEFAULT_TIMEOUT = 600
CONNECT_TIMEOUT = 10

# Sent with every chat request so the model knows which organisation it is
# talking to.
WORKSPACE_CONTEXT = "the company is in Tamil Nadu, respect its employees' beliefs"


class AIServiceError(RuntimeError):
    """Raised when the AI service cannot be reached or answers with an error."""


def _timeout():
    raw = os.environ.get("AI_SERVICE_TIMEOUT")
    if not raw:
        return DEFAULT_TIMEOUT
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT


def _service_url(env_var, path):
    """Build an AI service URL from its environment variable."""
    base = (os.environ.get(env_var) or "").rstrip("/")
    if not base:
        raise AIServiceError(
            f"{env_var} is not set, so the address of the AI service is unknown"
        )
    return f"{base}/{path.lstrip('/')}"


def _post(url, payload, stream=False):
    """POST to the AI service and turn failures into ``AIServiceError``."""
    try:
        response = requests.post(
            url,
            json=payload,
            stream=stream,
            timeout=(CONNECT_TIMEOUT, _timeout()),
        )
    except requests.RequestException as exc:
        raise AIServiceError(f"could not reach the AI service at {url}: {exc}") from exc

    if response.status_code >= 400:
        body = (response.text or "").strip().replace("\n", " ")[:200]
        raise AIServiceError(
            f"the AI service at {url} answered with HTTP {response.status_code}: {body}"
        )

    return response


def _json(response, url):
    try:
        data = response.json()
    except ValueError as exc:
        raise AIServiceError(f"the AI service at {url} returned a malformed answer") from exc
    if not isinstance(data, dict):
        raise AIServiceError(f"the AI service at {url} returned an unexpected answer")
    return data


def _iter_events(response):
    """Yield the events of an AI service stream."""
    for line in response.iter_lines():
        if not line:
            continue
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        if text.startswith(":"):
            # A keep alive comment, it carries no event.
            continue
        if not text.startswith("data:"):
            # Anything else is an unexpected body: a plain text error page of
            # a proxy for example.  It must not be mistaken for an empty
            # answer.
            raise AIServiceError(
                f"the AI service returned an unexpected response: {text[:200]}"
            )
        payload = text[len("data:"):].strip()
        if not payload:
            continue
        try:
            event = json.loads(payload)
        except ValueError as exc:
            raise AIServiceError("the AI service returned a malformed stream event") from exc
        if not isinstance(event, dict) or "type" not in event:
            raise AIServiceError("the AI service returned an unexpected stream event")
        yield event


def _stream_tokens(response):
    """Yield the text tokens of an AI service stream."""
    completed = False
    for event in _iter_events(response):
        event_type = event.get("type")
        if event_type == "token":
            yield event.get("data", "")
        elif event_type == "error":
            raise AIServiceError(event.get("message", "the AI service reported an error"))
        elif event_type == "meta":
            # The retrieved documents are not logged: they are company
            # documents, only the model and the temperature are of interest.
            metadata = event.get("data") or {}
            print(
                f"\n[AI] model={metadata.get('model_used')} "
                f"temperature={metadata.get('temperature_used')}"
            )
        elif event_type == "done":
            completed = True
            return

    if not completed:
        # The service always ends the stream with a "done" or an "error"
        # frame, so a stream that ends here was cut off.  Storing the empty
        # answer as a reply would look like a successful answer.
        raise AIServiceError(
            "the AI service ended the stream without completing the answer"
        )


def therpy_ai_response(user_prompt, messages_list, user_name):
    """Stream the reply of the therapy model."""
    payload = {
        "message": user_prompt,
        "conversation": messages_list,
        "user_profile": user_name,
        "workspace_context": WORKSPACE_CONTEXT,
        "model_override": "therapy-ai",
    }
    url = _service_url("AI_CHAT_ENDPOINT", "chat/stream")
    response = _post(url, payload, stream=True)
    with response:
        for token in _stream_tokens(response):
            yield token


def consiler_ai_responce(user_prompt, messages_list, user_name):
    """Stream the reply of the problem solver model."""
    payload = {
        "message": user_prompt,
        "conversation": messages_list,
        "user_profile": user_name,
        "workspace_context": WORKSPACE_CONTEXT,
        "model_override": "problem-solver",
    }
    url = _service_url("AI_CHAT_ENDPOINT_2", "chat/stream")
    response = _post(url, payload, stream=True)
    with response:
        for token in _stream_tokens(response):
            yield token


def summarize_chat_history(conversations):
    """Summarise a conversation, one short sentence per message."""
    payload = {
        "conversation": conversations
    }
    url = _service_url("AI_CHAT_ENDPOINT_3", "summarizer")
    response = _post(url, payload)
    data = _json(response, url)
    if "output" not in data:
        raise AIServiceError("the AI service answer is missing 'output'")
    return data["output"]


def personality_extractor(conversations, existing_personality_profile):
    """Update a stored personality profile with the new conversation."""
    payload = {
        "conversations": conversations,
        "existing_personality_profile": existing_personality_profile
    }
    url = _service_url("AI_CHAT_ENDPOINT_4", "personality_extractor")
    response = _post(url, payload)
    data = _json(response, url)
    if "output" not in data:
        raise AIServiceError("the AI service answer is missing 'output'")
    return data["output"]


def assesment(existing_profile, conversations):
    """Assess a conversation chunk against the previous assessment."""
    payload = {
        "prev_ass": existing_profile,
        "convo": conversations,
    }
    url = _service_url("AI_CHAT_ENDPOINT_5", "assessments")
    response = _post(url, payload)
    data = _json(response, url)
    if "result" not in data:
        raise AIServiceError("the AI service answer is missing 'result'")
    return data["result"]
