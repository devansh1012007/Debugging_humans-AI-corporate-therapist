import json
import os
import sys
import unittest
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SERVICE_DIR.parent

for _path in (str(SERVICE_DIR), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import ai_server
from ai_server import RagResources, build_prompt
from config import (
    ROLE_PROBLEM_SOLVER,
    ROLE_SUMMARY,
    ROLE_THERAPY,
    resolve_model,
    resolve_role,
)
from fastapi.testclient import TestClient


class StubProvider:
    """Provider that records the call and returns canned content."""

    name = "ollama"

    def __init__(self, text="hello", chunks=("Hel", "lo")):
        self.text = text
        self.chunks = chunks
        self.calls = []

    def complete(self, model, prompt, system=None, temperature=0.0, json_mode=False, json_schema=None):
        self.calls.append(
            {"kind": "complete", "model": model, "prompt": prompt, "system": system,
             "temperature": temperature, "json_mode": json_mode, "json_schema": json_schema}
        )
        return self.text

    def chat(self, model, messages, temperature=0.0):
        self.calls.append({"kind": "chat", "model": model, "messages": messages})
        return "a short summary"

    def stream(self, model, prompt, system=None, temperature=0.0):
        self.calls.append({"kind": "stream", "model": model, "prompt": prompt})
        for chunk in self.chunks:
            yield chunk


class AiServerTestCase(unittest.TestCase):
    def setUp(self):
        self.original_get_provider = ai_server.get_provider
        self.original_rag_enabled = ai_server.config.RAG_ENABLED
        self.original_rag = ai_server.rag
        self.original_mmr = ai_server.mmr_with_min_similarity

        self.provider = StubProvider()
        ai_server.get_provider = lambda name=None: self.provider
        # Retrieval is off: the service must work without a vector store.
        ai_server.config.RAG_ENABLED = False
        ai_server.rag = RagResources()

    def tearDown(self):
        ai_server.get_provider = self.original_get_provider
        ai_server.config.RAG_ENABLED = self.original_rag_enabled
        ai_server.rag = self.original_rag
        ai_server.mmr_with_min_similarity = self.original_mmr

    def client(self):
        return TestClient(ai_server.app)

    def chat_payload(self, **overrides):
        payload = {
            "message": "I feel overwhelmed by my workload",
            "conversation": [],
            "user_profile": "tester",
            "workspace_context": "a company",
        }
        payload.update(overrides)
        return payload


class RoleResolutionTest(AiServerTestCase):
    def test_therapy_model_maps_to_therapy_role(self):
        self.assertEqual(resolve_role("therapy-ai"), ROLE_THERAPY)

    def test_problem_solver_model_maps_to_problem_solver_role(self):
        self.assertEqual(resolve_role("problem-solver"), ROLE_PROBLEM_SOLVER)

    def test_no_override_maps_to_problem_solver_role(self):
        self.assertEqual(resolve_role(None), ROLE_PROBLEM_SOLVER)

    def test_ollama_model_override_is_passed_through(self):
        self.assertEqual(resolve_model(ROLE_THERAPY, "therapy-ai", provider="ollama"), "therapy-ai")

    def test_ollama_falls_back_to_role_model(self):
        self.assertEqual(resolve_model(ROLE_SUMMARY, None, provider="ollama"), "qwen2.5:3b-instruct")

    def test_openrouter_uses_configured_model_for_role(self):
        self.assertEqual(
            resolve_model(ROLE_THERAPY, "therapy-ai", provider="openrouter"),
            "openai/gpt-4o-mini",
        )

    def test_openrouter_honours_explicit_provider_model_id(self):
        self.assertEqual(
            resolve_model(ROLE_THERAPY, "anthropic/claude-3.5-sonnet", provider="openrouter"),
            "anthropic/claude-3.5-sonnet",
        )

    def test_every_role_has_its_own_openrouter_model(self):
        """The model per role is configurable, the roles are not the same."""
        import config
        import importlib

        original = dict(os.environ)
        try:
            os.environ["OPENROUTER_THERAPY_MODEL"] = "vendor/therapy"
            os.environ["OPENROUTER_SUMMARY_MODEL"] = "vendor/summary"
            os.environ["OPENROUTER_EXTRACTOR_MODEL"] = "vendor/extractor"
            os.environ["OPENROUTER_ASSESSMENT_MODEL"] = "vendor/assessment"
            os.environ["OPENROUTER_PROBLEM_SOLVER_MODEL"] = "vendor/solver"
            importlib.reload(config)
            self.assertEqual(
                config.resolve_model(config.ROLE_THERAPY, None, provider="openrouter"),
                "vendor/therapy",
            )
            self.assertEqual(
                config.resolve_model(config.ROLE_SUMMARY, None, provider="openrouter"),
                "vendor/summary",
            )
            self.assertEqual(
                config.resolve_model(config.ROLE_EXTRACTOR, None, provider="openrouter"),
                "vendor/extractor",
            )
            self.assertEqual(
                config.resolve_model(config.ROLE_ASSESSMENT, None, provider="openrouter"),
                "vendor/assessment",
            )
            self.assertEqual(
                config.resolve_model(
                    config.ROLE_PROBLEM_SOLVER, None, provider="openrouter"
                ),
                "vendor/solver",
            )
        finally:
            os.environ.clear()
            os.environ.update(original)
            # The module is reloaded with the original environment, so the
            # other tests are not affected.
            importlib.reload(config)


class PromptTest(AiServerTestCase):
    def test_prompt_without_context_has_no_documents_section(self):
        prompt = build_prompt(
            system_prompt="SYS",
            user_profile="u",
            workspace_context="w",
            context="",
            conversation=[],
            message="hello",
        )
        self.assertNotIn("Relevant documents", prompt)
        self.assertIn("System prompt:-SYS", prompt)
        self.assertIn("Prompt:-\nhello", prompt)

    def test_prompt_with_context_has_documents_section(self):
        prompt = build_prompt(
            system_prompt="SYS",
            user_profile="u",
            workspace_context="w",
            context="<document>doc</document>",
            conversation=[],
            message="hello",
        )
        self.assertIn("Relevant documents", prompt)
        self.assertIn("<document>doc</document>", prompt)

    def test_chat_request_without_rag_has_no_documents(self):
        request = ai_server.ChatRequest(**self.chat_payload())
        prepared = ai_server.prepare_chat(request, self.provider)

        self.assertEqual(prepared["context"], "")
        self.assertNotIn("Relevant documents", prepared["prompt"])

    def test_therapy_request_uses_the_therapy_prompt(self):
        request = ai_server.ChatRequest(**self.chat_payload(model_override="therapy-ai"))
        prepared = ai_server.prepare_chat(request, self.provider)

        self.assertEqual(prepared["role"], ROLE_THERAPY)
        self.assertIn("emotionally supportive", prepared["system_prompt"])

    def test_problem_solver_request_uses_the_problem_solver_prompt(self):
        request = ai_server.ChatRequest(**self.chat_payload(model_override="problem-solver"))
        prepared = ai_server.prepare_chat(request, self.provider)

        self.assertEqual(prepared["role"], ROLE_PROBLEM_SOLVER)
        self.assertIn("problem-solving", prepared["system_prompt"])

    def test_temperature_is_capped_per_role(self):
        therapy = ai_server.prepare_chat(
            ai_server.ChatRequest(**self.chat_payload(model_override="therapy-ai")),
            self.provider,
        )
        solver = ai_server.prepare_chat(
            ai_server.ChatRequest(**self.chat_payload(model_override="problem-solver")),
            self.provider,
        )

        self.assertLessEqual(therapy["temperature"], 0.85)
        self.assertLessEqual(solver["temperature"], 0.75)
        self.assertGreaterEqual(therapy["temperature"], 0.2)


class TemperatureTest(AiServerTestCase):
    """The temperature chain has exact, pinned values.

    These tests pin the two bug fixes: the emotional boost is capped (it used
    to be a constant +0.15) and an analytical message lowers the temperature
    (the sign used to be inverted).
    """

    def test_emotional_boost_is_capped_at_015(self):
        # Every trigger fires: short sentences, repetition, first person, low
        # unique ratio and "!!".
        text = "i i i i i i i i i feel anxious!!!"
        self.assertLessEqual(ai_server.emotional_temperature_boost(text), 0.15)

    def test_emotional_boost_is_zero_for_short_text(self):
        self.assertEqual(ai_server.emotional_temperature_boost("hi"), 0.0)

    def test_emotional_boost_is_zero_for_a_neutral_sentence(self):
        self.assertEqual(
            ai_server.emotional_temperature_boost(
                "Team completed quarterly planning exercise today without any delay"
            ),
            0.0,
        )

    def test_emotional_boost_grows_with_repetition(self):
        boosted = ai_server.emotional_temperature_boost(
            "The team completed the quarterly planning exercise on schedule."
        )
        self.assertEqual(boosted, 0.04)

    def test_analytical_geometry_lowers_the_temperature(self):
        adjustment = ai_server.geometry_temperature_adjustment(
            {"analytical": 1.0, "distressed": 0.0, "ruminative": 0.0}
        )
        self.assertEqual(adjustment, -0.3)

    def test_distressed_geometry_raises_the_temperature(self):
        adjustment = ai_server.geometry_temperature_adjustment(
            {"analytical": 0.0, "distressed": 1.0, "ruminative": 0.0}
        )
        self.assertEqual(adjustment, 0.09)

    def test_geometry_without_scores_is_neutral(self):
        self.assertEqual(ai_server.geometry_temperature_adjustment({}), 0.0)

    def test_confidence_is_derived_from_the_number_of_documents(self):
        self.assertEqual(ai_server.compute_context_confidence([]), 0.0)
        self.assertEqual(ai_server.compute_context_confidence([object()] * 3), 0.5)
        self.assertEqual(ai_server.compute_context_confidence([object()] * 20), 1.0)

    def test_exact_temperature_for_a_therapy_request(self):
        request = ai_server.ChatRequest(
            **self.chat_payload(message="hi", model_override="therapy-ai")
        )
        prepared = ai_server.prepare_chat(request, self.provider)

        # confidence 0.0 -> 0.7 base, therapy role -> +0.05, no boost for a two
        # character message, no context and a short message -> -0.1, capped
        # at 0.6 for short messages without context.
        self.assertEqual(prepared["temperature"], 0.6)

    def test_exact_temperature_for_a_problem_solver_request(self):
        request = ai_server.ChatRequest(
            **self.chat_payload(message="hi", model_override="problem-solver")
        )
        prepared = ai_server.prepare_chat(request, self.provider)

        # 0.7 base, no role bonus, no boost, short message without context.
        self.assertEqual(prepared["temperature"], 0.6)


class RagBypassTest(AiServerTestCase):
    """RAG_ENABLED=false must bypass retrieval even when a store is present."""

    def test_retrieval_is_not_called_when_rag_is_disabled(self):
        calls = []

        def explode(*args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("retrieval must not run when RAG_ENABLED is false")

        ai_server.mmr_with_min_similarity = explode
        ai_server.rag = RagResources(
            vectorstore=object(),
            embeddings=object(),
            reranker=object(),
        )
        try:
            request = ai_server.ChatRequest(**self.chat_payload())
            prepared = ai_server.prepare_chat(request, self.provider)
        finally:
            ai_server.mmr_with_min_similarity = self.original_mmr

        self.assertEqual(calls, [])
        self.assertEqual(prepared["context"], "")
        self.assertNotIn("Relevant documents", prepared["prompt"])

    def test_retrieval_runs_when_rag_is_enabled(self):
        class FakeDoc:
            def __init__(self, text):
                self.page_content = text
                self.metadata = {}

        class FakeReranker:
            def rerank(self, query, docs, top_k=6, min_score=0.0):
                return docs

        ai_server.mmr_with_min_similarity = lambda *args, **kwargs: [FakeDoc("doc text")]
        ai_server.config.RAG_ENABLED = True
        ai_server.rag = RagResources(
            vectorstore=object(),
            embeddings=object(),
            reranker=FakeReranker(),
        )
        try:
            request = ai_server.ChatRequest(**self.chat_payload())
            prepared = ai_server.prepare_chat(request, self.provider)
        finally:
            ai_server.mmr_with_min_similarity = self.original_mmr

        self.assertIn("doc text", prepared["context"])
        self.assertIn("Relevant documents", prepared["prompt"])

    def test_prompt_ends_with_the_response_marker(self):
        prompt = build_prompt(
            system_prompt="SYS",
            user_profile="u",
            workspace_context="w",
            context="",
            conversation=[],
            message="hello",
        )
        self.assertTrue(prompt.endswith("Response:-\n"))


class ProviderOverrideTest(AiServerTestCase):
    def test_request_provider_is_ignored_by_default(self):
        self.assertIsNone(ai_server.resolve_request_provider("openrouter"))

    def test_request_provider_is_used_when_allowed(self):
        os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"] = "true"
        try:
            self.assertEqual(
                ai_server.resolve_request_provider("openrouter"), "openrouter"
            )
        finally:
            del os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"]

    def test_unknown_provider_yields_an_error_frame(self):
        os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"] = "true"
        ai_server.get_provider = self.original_get_provider
        try:
            response = self.client().post(
                "/chat/stream", json=self.chat_payload(provider="nope")
            )
        finally:
            del os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"]

        frames = [
            json.loads(line[len("data: "):])
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(frames[-1]["type"], "error")
        self.assertIn("nope", frames[-1]["message"])

    def test_unknown_provider_returns_400_for_the_plain_endpoint(self):
        os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"] = "true"
        ai_server.get_provider = self.original_get_provider
        try:
            response = self.client().post("/chat", json=self.chat_payload(provider="nope"))
        finally:
            del os.environ["LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE"]

        self.assertEqual(response.status_code, 400)


class ChatEndpointTest(AiServerTestCase):
    def test_chat_returns_the_generated_answer(self):
        response = self.client().post("/chat", json=self.chat_payload())

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["response"], "hello")
        self.assertEqual(body["model_used"], "problem-solver")
        self.assertIn("context_confidence", body)
        self.assertEqual(body["context_confidence"], 0.0)

    def test_chat_stream_emits_meta_token_and_done_frames(self):
        response = self.client().post("/chat/stream", json=self.chat_payload())

        self.assertEqual(response.status_code, 200)
        frames = [
            json.loads(line[len("data: "):])
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        types = [frame["type"] for frame in frames]
        self.assertEqual(types[0], "meta")
        self.assertEqual(types[-1], "done")
        self.assertIn("token", types)

        tokens = "".join(frame["data"] for frame in frames if frame["type"] == "token")
        self.assertEqual(tokens, "Hello")

    def test_chat_stream_error_frame_is_emitted_on_provider_failure(self):
        class FailingProvider(StubProvider):
            def stream(self, model, prompt, system=None, temperature=0.0):
                raise RuntimeError("provider exploded")
                yield  # pragma: no cover

        ai_server.get_provider = lambda name=None: FailingProvider()

        response = self.client().post("/chat/stream", json=self.chat_payload())

        frames = [
            json.loads(line[len("data: "):])
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(frames[-1]["type"], "error")
        self.assertIn("provider exploded", frames[-1]["message"])


class SummarizerEndpointTest(AiServerTestCase):
    def test_summarizer_returns_one_entry_per_message(self):
        response = self.client().post(
            "/summarizer",
            json={"conversation": [
                {"role": "user", "message": "I am stressed"},
                {"role": "assistant", "message": "Tell me more"},
            ]},
        )

        self.assertEqual(response.status_code, 200)
        output = response.json()["output"]
        self.assertEqual(len(output), 2)
        self.assertEqual(output[0]["role"], "user")
        self.assertEqual(output[0]["message"], "a short summary.")


class PersonalityEndpointTest(AiServerTestCase):
    def test_the_profile_is_updated_and_merged(self):
        self.provider.text = json.dumps({
            "add": {"trait": {"description": "d", "evidence": [], "confidence": "low"}},
            "remove": [],
            "change": {},
            "no_change": False,
        })

        response = self.client().post(
            "/personality_extractor",
            json={
                "conversations": [[{"role": "user", "message": "x"}]],
                "existing_personality_profile": {"kept": {"description": "old"}},
            },
        )

        self.assertEqual(response.status_code, 200)
        output = response.json()["output"]
        self.assertIn("kept", output)
        self.assertIn("trait", output)

    def test_an_unexpected_key_is_ignored_and_the_update_is_kept(self):
        # A key that the prompt does not ask for is a mismatch with the
        # model, it must not throw the whole update away.
        self.provider.text = json.dumps({
            "add": {"trait": {"description": "d"}},
            "unexpected": {},
        })

        response = self.client().post(
            "/personality_extractor",
            json={"conversations": [], "existing_personality_profile": {}},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("trait", response.json()["output"])

    def test_the_conversation_reaches_the_model(self):
        self.provider.text = json.dumps({"add": {}, "remove": [], "change": {}, "no_change": True})

        self.client().post(
            "/personality_extractor",
            json={
                "conversations": [[{"role": "user", "message": "a very specific detail"}]],
                "existing_personality_profile": {},
            },
        )

        self.assertIn("a very specific detail", self.provider.calls[0]["prompt"])


class AssessmentEndpointTest(AiServerTestCase):
    def test_assessments_accepts_the_legacy_convo_key(self):
        self.provider.text = json.dumps({"Personality": {}, "No Change": True})

        response = self.client().post(
            "/assessments",
            json={"convo": ["a very specific conversation"], "prev_ass": {}},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("result", response.json())
        # The conversation has to reach the model, an empty chunk would be
        # scored as "no change" without anybody noticing.
        self.assertIn("a very specific conversation", self.provider.calls[0]["prompt"])

    def test_assessments_accepts_the_convos_key(self):
        self.provider.text = json.dumps({"Personality": {}})

        response = self.client().post(
            "/assessments",
            json={"convos": ["some chat"], "prev_ass": {}},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("result", response.json())

    def test_the_conversation_reaches_the_model(self):
        self.provider.text = json.dumps({"No Change": True})

        self.client().post(
            "/assessments",
            json={"convos": ["a very specific conversation"], "prev_ass": {}},
        )

        self.assertIn("a very specific conversation", self.provider.calls[0]["prompt"])

    def test_the_previous_assessment_reaches_the_model(self):
        self.provider.text = json.dumps({"No Change": True})

        self.client().post(
            "/assessments",
            json={"convos": ["chat"], "prev_ass": {"Personality": {"a": "Neutral"}}},
        )

        self.assertIn("Personality", self.provider.calls[0]["prompt"])

    def test_assessments_sends_the_json_schema_flag(self):
        self.provider.text = json.dumps({})

        self.client().post("/assessments", json={"convos": [], "prev_ass": {}})

        self.assertTrue(self.provider.calls[0]["json_mode"])


class JsonAnswerTest(AiServerTestCase):
    """A model does not always answer with nothing but JSON."""

    def test_a_fenced_answer_is_accepted(self):
        self.provider.text = '```json\n{"Personality": {"a": "Agree"}}\n```'

        response = self.client().post(
            "/assessments", json={"convos": [], "prev_ass": {}}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["Personality"], {"a": "Agree"})

    def test_an_answer_with_prose_is_accepted(self):
        self.provider.text = 'Here is the update:\n{"Personality": {"a": "Agree"}}'

        response = self.client().post(
            "/assessments", json={"convos": [], "prev_ass": {}}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["Personality"], {"a": "Agree"})

    def test_an_answer_without_json_is_an_error(self):
        from llm_providers import ProviderError

        self.provider.text = "I could not do that"

        with self.assertRaises(ProviderError):
            self.client().post("/assessments", json={"convos": [], "prev_ass": {}})

    def test_a_fenced_personality_answer_is_accepted(self):
        self.provider.text = '```json\n{"add": {"trait": "described"}}\n```'

        response = self.client().post(
            "/personality_extractor",
            json={"conversations": [], "existing_personality_profile": {}},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("trait", response.json()["output"])


class TemperatureBoundsTest(AiServerTestCase):
    """The configured bounds are the contract, every adjustment respects them."""

    def test_the_temperature_never_falls_below_the_minimum(self):
        # A short message lowers the temperature by 0.1, an analytical
        # geometry lowers it further: the result must stay inside the bounds.
        request = ai_server.ChatRequest(
            **self.chat_payload(message="hi", model_override="problem-solver")
        )
        prepared = ai_server.prepare_chat(request, self.provider)

        self.assertGreaterEqual(prepared["temperature"], ai_server.TEMP_MIN)
        self.assertLessEqual(prepared["temperature"], ai_server.TEMP_MAX)

    def test_the_short_message_rule_stays_inside_the_bounds(self):
        for message in ("hi", "ok", "...", "a slightly longer message"):
            request = ai_server.ChatRequest(
                **self.chat_payload(message=message, model_override="problem-solver")
            )
            prepared = ai_server.prepare_chat(request, self.provider)

            self.assertGreaterEqual(prepared["temperature"], ai_server.TEMP_MIN)
            self.assertLessEqual(prepared["temperature"], ai_server.TEMP_MAX)


class ProviderConfigurationTest(AiServerTestCase):
    """A misconfigured provider must not answer every request with an error."""

    def test_the_startup_fails_when_the_provider_cannot_be_built(self):
        from llm_providers import ProviderError

        original = ai_server.get_provider
        ai_server.get_provider = lambda name=None: (_ for _ in ()).throw(
            ProviderError("OPENROUTER_API_KEY is not set")
        )
        try:
            with self.assertRaises(RuntimeError) as ctx:
                ai_server.startup_event()
        finally:
            ai_server.get_provider = original

        self.assertIn("OPENROUTER_API_KEY", str(ctx.exception))

    def test_the_json_endpoints_answer_with_503_when_the_provider_is_missing(self):
        from llm_providers import ProviderError

        original = ai_server.get_provider
        ai_server.get_provider = lambda name=None: (_ for _ in ()).throw(
            ProviderError("OPENROUTER_API_KEY is not set")
        )
        try:
            response = self.client().post(
                "/assessments", json={"convos": [], "prev_ass": {}}
            )
        finally:
            ai_server.get_provider = original

        self.assertEqual(response.status_code, 503)

    def test_the_startup_runs_with_a_working_provider(self):
        original_rag = ai_server.rag
        try:
            ai_server.startup_event()
        finally:
            ai_server.rag = original_rag

        # The retrieval is bypassed, the service is usable.
        self.assertFalse(ai_server.config.RAG_ENABLED)
        self.assertIsNone(ai_server.rag.vectorstore)

    def test_the_startup_fails_for_an_unsupported_provider(self):
        original = ai_server.get_provider_name
        ai_server.get_provider_name = lambda: "not-a-provider"
        try:
            with self.assertRaises(RuntimeError) as ctx:
                ai_server.startup_event()
        finally:
            ai_server.get_provider_name = original

        self.assertIn("not-a-provider", str(ctx.exception))

    def test_the_chat_endpoint_answers_502_when_the_provider_fails(self):
        from llm_providers import ProviderError

        class FailingProvider(StubProvider):
            def complete(self, *args, **kwargs):
                raise ProviderError("the model is not reachable")

        ai_server.get_provider = lambda name=None: FailingProvider()
        try:
            response = self.client().post("/chat", json=self.chat_payload())
        finally:
            ai_server.get_provider = self.original_get_provider

        self.assertEqual(response.status_code, 502)

    def test_the_json_endpoints_answer_502_when_the_provider_fails(self):
        from llm_providers import ProviderError

        class FailingProvider(StubProvider):
            def complete(self, *args, **kwargs):
                raise ProviderError("the model is not reachable")

            def chat(self, *args, **kwargs):
                raise ProviderError("the model is not reachable")

        ai_server.get_provider = lambda name=None: FailingProvider()
        try:
            for path, payload in (
                ("/assessments", {"convos": [], "prev_ass": {}}),
                ("/personality_extractor", {"conversations": [], "existing_personality_profile": {}}),
                ("/summarizer", {"conversation": [{"role": "user", "message": "x"}]}),
            ):
                response = self.client().post(path, json=payload)
                self.assertEqual(response.status_code, 502, path)
        finally:
            ai_server.get_provider = self.original_get_provider


class RagEnabledEnvironmentTest(unittest.TestCase):
    """RAG_ENABLED is read from the environment."""

    def _reload_config(self, **environment):
        """Read ``RAG_ENABLED`` with the given environment.

        The module is reloaded with the environment of the test and again
        with the original one, so the other tests are not affected.  A
        variable that the test does not set is removed, so the value of the
        ``.env`` file of the checkout cannot influence the result.
        """
        import config
        import importlib

        original = dict(os.environ)
        try:
            os.environ.pop("RAG_ENABLED", None)
            os.environ.update({k: v for k, v in environment.items()})
            importlib.reload(config)
            return config.RAG_ENABLED
        finally:
            os.environ.clear()
            os.environ.update(original)
            importlib.reload(config)

    def test_retrieval_can_be_switched_off(self):
        self.assertFalse(self._reload_config(RAG_ENABLED="false"))

    def test_retrieval_can_be_switched_on(self):
        self.assertTrue(self._reload_config(RAG_ENABLED="true"))

    def test_the_code_default_is_that_the_retrieval_is_on(self):
        """Without any environment the retrieval is on.

        The deployment turns it off (``.env``, ``docker-compose.yml``), that
        is a different thing than the default of the code.
        """
        import dotenv

        original_load = dotenv.load_dotenv
        dotenv.load_dotenv = lambda *args, **kwargs: False
        try:
            self.assertTrue(self._reload_config())
        finally:
            dotenv.load_dotenv = original_load


class VectorDbPathTest(unittest.TestCase):
    """The FAISS store is looked up relative to the AI+RAG directory.

    The service is started from different directories (the repository root,
    the AI+RAG directory, /code in a container), the store has to be found in
    all of them.
    """

    def _reload_config(self, value):
        import config
        import importlib

        original = dict(os.environ)
        try:
            os.environ["VECTOR_DB_PATH"] = value
            importlib.reload(config)
            return config.VECTOR_DB_PATH
        finally:
            os.environ.clear()
            os.environ.update(original)
            importlib.reload(config)

    def test_a_relative_path_is_resolved_against_the_service_directory(self):
        resolved = self._reload_config("vector_db_final_2")

        self.assertTrue(resolved.endswith("AI+RAG/vector_db_final_2"), resolved)

    def test_an_absolute_path_is_kept(self):
        resolved = self._reload_config("/srv/store/vector_db")

        self.assertEqual(resolved, "/srv/store/vector_db")


if __name__ == "__main__":
    unittest.main()
