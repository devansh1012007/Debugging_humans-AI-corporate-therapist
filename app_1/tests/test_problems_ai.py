import json
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from app_1 import problems_AI
from app_1.problems_AI import DashboardError, UserDashboard_data, TeamDashboard_data


class FakeProvider:
    name = "ollama"

    def __init__(self, content="", error=None):
        self.content = content
        self.error = error
        self.calls = []

    def complete(self, model, prompt, system=None, temperature=0.0, json_mode=False, json_schema=None):
        self.calls.append(
            {"kind": "complete", "model": model, "prompt": prompt, "system": system,
             "temperature": temperature, "json_mode": json_mode, "json_schema": json_schema}
        )
        if self.error:
            raise self.error
        return self.content

    def chat(self, model, messages, temperature=0.0, json_mode=False, json_schema=None):
        self.calls.append(
            {"kind": "chat", "model": model, "messages": messages, "temperature": temperature,
             "json_mode": json_mode, "json_schema": json_schema}
        )
        if self.error:
            raise self.error
        return self.content


USER_DASHBOARD_JSON = json.dumps({
    "positives": [{"positive": "keeps going"}],
    "recommendations": [{"recommendation": "take a break"}],
    "common_problems": [{"problem": "stress", "description": "a lot of it"}],
    "Notes_for_self": [{"note": "next time"}],
})

TEAM_DASHBOARD_JSON = json.dumps({
    "policy_changes": [{"title": "no meetings", "description": "after 6pm"}],
    "common_problems": [{"problem": "stress", "description": "a lot of it"}],
    "recommendations": [{"recommendation": "check in"}],
})


class DashboardGenerationTest(SimpleTestCase):
    def test_user_dashboard_is_validated_against_the_schema(self):
        provider = FakeProvider(content=USER_DASHBOARD_JSON)

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            result = UserDashboard_data(["a chat"], [])

        self.assertEqual(result.positives[0].positive, "keeps going")
        self.assertEqual(len(provider.calls), 1)

    def test_team_dashboard_is_validated_against_the_schema(self):
        provider = FakeProvider(content=TEAM_DASHBOARD_JSON)

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            result = TeamDashboard_data(["a chat"], [])

        self.assertEqual(result.policy_changes[0].title, "no meetings")

    def test_the_json_schema_is_passed_to_the_provider(self):
        provider = FakeProvider(content=USER_DASHBOARD_JSON)

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            UserDashboard_data(["a chat"], [])

        call = provider.calls[0]
        self.assertEqual(call["kind"], "chat")
        self.assertIn("properties", call["json_schema"])
        self.assertIn("positives", call["json_schema"]["properties"])
        self.assertEqual(call["temperature"], 0.0)
        self.assertEqual(call["messages"][0]["role"], "user")

    @override_settings(LLM_DASHBOARD_MODEL="anthropic/claude-3.5-sonnet")
    def test_the_configured_model_is_used(self):
        provider = FakeProvider(content=USER_DASHBOARD_JSON)

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            UserDashboard_data(["a chat"], [])

        self.assertEqual(provider.calls[0]["model"], "anthropic/claude-3.5-sonnet")

    def test_a_provider_failure_raises_a_dashboard_error(self):
        from llm_providers import ProviderError

        provider = FakeProvider(error=ProviderError("model missing"))

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            with self.assertRaises(DashboardError) as ctx:
                UserDashboard_data(["a chat"], [])

        self.assertIn("model missing", str(ctx.exception))

    def test_a_programming_error_is_not_hidden_behind_a_dashboard_error(self):
        provider = FakeProvider(error=RuntimeError("bug in the caller"))

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            with self.assertRaises(RuntimeError):
                UserDashboard_data(["a chat"], [])

    @override_settings(LLM_DASHBOARD_MODEL="", LLM_PROVIDER="openrouter")
    def test_the_openrouter_default_model_is_used(self):
        provider = FakeProvider(content=USER_DASHBOARD_JSON)
        provider.name = "openrouter"

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            UserDashboard_data(["a chat"], [])

        self.assertEqual(provider.calls[0]["model"], "openai/gpt-4o-mini")

    def test_an_invalid_answer_raises_a_dashboard_error(self):
        provider = FakeProvider(content="not json at all")

        with patch("app_1.problems_AI.get_provider", return_value=provider):
            with self.assertRaises(DashboardError):
                UserDashboard_data(["a chat"], [])
