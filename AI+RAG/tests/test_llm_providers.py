import json
import os
import sys
import unittest
import unittest.mock
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SERVICE_DIR.parent

for _path in (str(SERVICE_DIR), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import llm_providers
from llm_providers import (
    LLMProvider,
    OpenRouterProvider,
    OllamaProvider,
    ProviderError,
    get_provider,
    get_provider_name,
    parse_json_object,
    request_override_allowed,
    resolve_request_provider,
)


class FakeResponse:
    """Minimal stand in for a ``requests`` response."""

    def __init__(self, status_code=200, json_data=None, text=None, lines=None):
        self.status_code = status_code
        self._json = json_data if json_data is not None else {}
        self._text = text if text is not None else json.dumps(self._json)
        self._lines = lines or []
        self.closed = False

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json

    @property
    def text(self):
        return self._text

    def iter_lines(self):
        for line in self._lines:
            yield line

    def close(self):
        self.closed = True


class RecordingPost:
    """Replacement for ``requests.post`` that records the call."""

    def __init__(self, response=None):
        self.response = response or FakeResponse()
        self.calls = []

    def __call__(self, url, json=None, headers=None, stream=False, timeout=None):
        self.calls.append(
            {"url": url, "json": json, "headers": headers, "stream": stream, "timeout": timeout}
        )
        return self.response


class OllamaProviderTest(unittest.TestCase):
    def setUp(self):
        self.post = RecordingPost()
        self.original_post = llm_providers.requests.post
        llm_providers.requests.post = self.post
        self.provider = OllamaProvider(base_url="http://ollama.test:11434/")

    def tearDown(self):
        llm_providers.requests.post = self.original_post

    def test_complete_posts_to_generate_endpoint(self):
        self.post.response = FakeResponse(json_data={"response": "hello"})

        result = self.provider.complete(model="therapy-ai", prompt="hi", temperature=0.4)

        self.assertEqual(result, "hello")
        call = self.post.calls[0]
        self.assertEqual(call["url"], "http://ollama.test:11434/api/generate")
        self.assertEqual(call["json"]["model"], "therapy-ai")
        self.assertEqual(call["json"]["prompt"], "hi")
        self.assertEqual(call["json"]["temperature"], 0.4)
        self.assertFalse(call["json"]["stream"])
        self.assertEqual(call["timeout"], 600)

    def test_the_timeout_comes_from_the_environment(self):
        # The timeout is read from the environment, a developer with a
        # LLM_TIMEOUT in the .env file must not break the test.
        with unittest.mock.patch.dict(os.environ, {"LLM_TIMEOUT": "12"}):
            provider = OllamaProvider(base_url="http://ollama.test:11434/")

        self.assertEqual(provider.timeout, 12)

    def test_complete_sends_system_prompt(self):
        self.post.response = FakeResponse(json_data={"response": "hello"})

        self.provider.complete(model="m", prompt="p", system="be nice")

        self.assertEqual(self.post.calls[0]["json"]["system"], "be nice")

    def test_complete_json_mode(self):
        self.post.response = FakeResponse(json_data={"response": "{}"})

        self.provider.complete(model="m", prompt="p", json_mode=True)
        self.assertEqual(self.post.calls[0]["json"]["format"], "json")

    def test_complete_json_schema_wins_over_json_mode(self):
        self.post.response = FakeResponse(json_data={"response": "{}"})
        schema = {"type": "object"}

        self.provider.complete(model="m", prompt="p", json_mode=True, json_schema=schema)
        self.assertEqual(self.post.calls[0]["json"]["format"], schema)

    def test_complete_without_json_mode_sends_no_format(self):
        self.post.response = FakeResponse(json_data={"response": "hello"})

        self.provider.complete(model="m", prompt="p")
        self.assertNotIn("format", self.post.calls[0]["json"])

    def test_chat_posts_to_chat_endpoint(self):
        self.post.response = FakeResponse(json_data={"message": {"content": "summarised"}})

        result = self.provider.chat(
            model="qwen2.5:3b-instruct",
            messages=[{"role": "user", "content": "hi"}],
        )

        self.assertEqual(result, "summarised")
        call = self.post.calls[0]
        self.assertEqual(call["url"], "http://ollama.test:11434/api/chat")
        self.assertEqual(call["json"]["messages"], [{"role": "user", "content": "hi"}])

    def test_stream_yields_tokens_and_stops_at_done(self):
        lines = [
            b'{"response": "Hel"}',
            b'{"response": "lo"}',
            b'{"response": "", "done": true}',
        ]
        self.post.response = FakeResponse(lines=lines)

        tokens = list(self.provider.stream(model="m", prompt="p"))

        self.assertEqual(tokens, ["Hel", "lo"])
        self.assertTrue(self.post.calls[0]["stream"])

    def test_http_error_raises_provider_error(self):
        self.post.response = FakeResponse(status_code=500, text="model not found")

        with self.assertRaises(ProviderError) as ctx:
            self.provider.complete(model="m", prompt="p")

        self.assertIn("500", str(ctx.exception))
        self.assertIn("model not found", str(ctx.exception))

    def test_non_json_body_raises_provider_error(self):
        self.post.response = FakeResponse(status_code=200, text="<html>oops</html>")

        with self.assertRaises(ProviderError):
            self.provider.complete(model="m", prompt="p")

    def test_missing_response_field_raises_provider_error(self):
        self.post.response = FakeResponse(json_data={"nope": 1})

        with self.assertRaises(ProviderError):
            self.provider.complete(model="m", prompt="p")


class OpenRouterProviderTest(unittest.TestCase):
    def setUp(self):
        self.post = RecordingPost()
        self.original_post = llm_providers.requests.post
        llm_providers.requests.post = self.post
        self.provider = OpenRouterProvider(
            api_key="sk-test",
            base_url="https://openrouter.test/api/v1",
            referer="https://mindspace.test",
            title="MindSpace",
        )

    def tearDown(self):
        llm_providers.requests.post = self.original_post

    def test_complete_posts_to_chat_completions(self):
        self.post.response = FakeResponse(
            json_data={"choices": [{"message": {"content": "answer"}}]}
        )

        result = self.provider.complete(
            model="openai/gpt-4o-mini", prompt="hi", system="be nice", temperature=0.3
        )

        self.assertEqual(result, "answer")
        call = self.post.calls[0]
        self.assertEqual(call["url"], "https://openrouter.test/api/v1/chat/completions")
        self.assertEqual(call["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(call["headers"]["HTTP-Referer"], "https://mindspace.test")
        self.assertEqual(call["headers"]["X-Title"], "MindSpace")
        self.assertEqual(
            call["json"]["messages"],
            [
                {"role": "system", "content": "be nice"},
                {"role": "user", "content": "hi"},
            ],
        )
        self.assertEqual(call["json"]["temperature"], 0.3)
        self.assertFalse(call["json"]["stream"])

    def test_complete_json_mode_uses_response_format(self):
        self.post.response = FakeResponse(
            json_data={"choices": [{"message": {"content": "{}"}}]}
        )

        self.provider.complete(model="m", prompt="p", json_mode=True)
        self.assertEqual(
            self.post.calls[0]["json"]["response_format"], {"type": "json_object"}
        )

    def test_complete_json_schema_uses_json_schema_format(self):
        self.post.response = FakeResponse(
            json_data={"choices": [{"message": {"content": "{}"}}]}
        )
        schema = {"type": "object"}

        self.provider.complete(model="m", prompt="p", json_schema=schema)
        self.assertEqual(
            self.post.calls[0]["json"]["response_format"],
            {"type": "json_schema", "json_schema": {"name": "response", "schema": schema}},
        )

    def test_stream_yields_deltas_and_stops_at_done(self):
        lines = [
            b'data: {"choices": [{"delta": {"content": "Hel"}}]}',
            b'data: {"choices": [{"delta": {"content": "lo"}}]}',
            b"data: [DONE]",
        ]
        self.post.response = FakeResponse(lines=lines)

        tokens = list(self.provider.stream(model="m", prompt="p"))

        self.assertEqual(tokens, ["Hel", "lo"])
        self.assertTrue(self.post.calls[0]["stream"])

    def test_stream_ignores_non_data_lines(self):
        lines = [
            b": keep alive",
            b'data: {"choices": [{"delta": {"content": "ok"}}]}',
            b"data: [DONE]",
        ]
        self.post.response = FakeResponse(lines=lines)

        self.assertEqual(list(self.provider.stream(model="m", prompt="p")), ["ok"])

    def test_missing_api_key_raises_provider_error(self):
        with self.assertRaises(ProviderError) as ctx:
            OpenRouterProvider(api_key="", base_url="https://openrouter.test/api/v1")
        self.assertIn("OPENROUTER_API_KEY", str(ctx.exception))

    def test_error_payload_raises_provider_error(self):
        self.post.response = FakeResponse(status_code=401, text="invalid api key")

        with self.assertRaises(ProviderError) as ctx:
            self.provider.complete(model="m", prompt="p")
        self.assertIn("401", str(ctx.exception))


class ProviderSelectionTest(unittest.TestCase):
    def setUp(self):
        self.original_environ = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.original_environ)

    def test_default_provider_is_ollama(self):
        os.environ.pop("LLM_PROVIDER", None)
        self.assertEqual(get_provider_name(), "ollama")
        self.assertIsInstance(get_provider(), OllamaProvider)

    def test_provider_can_be_selected_by_environment(self):
        os.environ["LLM_PROVIDER"] = "OpenRouter"
        self.assertEqual(get_provider_name(), "openrouter")

    def test_unknown_provider_raises(self):
        with self.assertRaises(ProviderError) as ctx:
            get_provider("not-a-provider")
        self.assertIn("not-a-provider", str(ctx.exception))

    def test_explicit_name_overrides_environment(self):
        os.environ["LLM_PROVIDER"] = "openrouter"
        self.assertIsInstance(get_provider("ollama"), OllamaProvider)

    def test_ollama_url_is_read_from_environment(self):
        os.environ["OLLAMA_URL"] = "http://elsewhere:11434/"
        provider = OllamaProvider()
        self.assertEqual(provider.base_url, "http://elsewhere:11434")

    def test_timeout_is_read_from_environment(self):
        os.environ["LLM_TIMEOUT"] = "12"
        self.assertEqual(OllamaProvider().timeout, 12)

    def test_legacy_ollama_host_variable_is_honoured(self):
        os.environ.pop("OLLAMA_URL", None)
        os.environ["AI_CHAT_ENDPOINT_6"] = "http://legacy-host:11434"
        self.assertEqual(OllamaProvider().base_url, "http://legacy-host:11434")

    def test_ollama_url_wins_over_the_legacy_variable(self):
        os.environ["OLLAMA_URL"] = "http://preferred:11434"
        os.environ["AI_CHAT_ENDPOINT_6"] = "http://legacy-host:11434"
        self.assertEqual(OllamaProvider().base_url, "http://preferred:11434")

    def test_providers_implement_the_provider_contract(self):
        self.assertIsInstance(OllamaProvider(), LLMProvider)
        self.assertIsInstance(OpenRouterProvider(api_key="k"), LLMProvider)

    def test_request_override_is_disabled_by_default(self):
        os.environ.pop("LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE", None)
        self.assertFalse(request_override_allowed())
        self.assertIsNone(resolve_request_provider("openrouter"))

    def test_request_override_can_be_enabled(self):
        os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"] = "true"
        try:
            self.assertTrue(request_override_allowed())
            self.assertEqual(resolve_request_provider("OpenRouter"), "openrouter")
        finally:
            del os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"]


class ParseJsonObjectTest(unittest.TestCase):
    """A model does not always answer with nothing but JSON."""

    def test_a_plain_json_object_is_parsed(self):
        self.assertEqual(parse_json_object('{"a": 1}'), {"a": 1})

    def test_a_fenced_code_block_is_parsed(self):
        self.assertEqual(parse_json_object('```json\n{"a": 1}\n```'), {"a": 1})

    def test_a_fenced_block_without_a_language_is_parsed(self):
        self.assertEqual(parse_json_object('```\n{"a": 1}\n```'), {"a": 1})

    def test_trailing_prose_is_ignored(self):
        self.assertEqual(
            parse_json_object('Here is the update:\n{"a": 1}\nHope that helps.'),
            {"a": 1},
        )

    def test_leading_prose_is_ignored(self):
        self.assertEqual(parse_json_object('Sure! {"a": 1}'), {"a": 1})

    def test_an_answer_without_json_raises(self):
        with self.assertRaises(ProviderError):
            parse_json_object("I could not do that")

    def test_a_json_list_is_not_an_object(self):
        with self.assertRaises(ProviderError):
            parse_json_object("[1, 2, 3]")

    def test_an_empty_answer_raises(self):
        with self.assertRaises(ProviderError):
            parse_json_object("")


if __name__ == "__main__":
    unittest.main()
