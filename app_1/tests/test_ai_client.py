import json
import os
import unittest
from unittest.mock import patch

from django.test import SimpleTestCase

from app_1 import Ai


class FakeResponse:
    """Minimal stand in for a ``requests`` response."""

    def __init__(self, status_code=200, json_data=None, text=None, lines=None):
        self.status_code = status_code
        self._json = json_data
        self._text = text if text is not None else json.dumps(json_data or {})
        self._lines = lines or []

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

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ServiceUrlTest(SimpleTestCase):
    def test_missing_environment_variable_is_reported(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(Ai.AIServiceError) as ctx:
                Ai._service_url("AI_CHAT_ENDPOINT", "chat/stream")
        self.assertIn("AI_CHAT_ENDPOINT", str(ctx.exception))

    def test_url_is_built_without_double_slashes(self):
        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001/"}):
            self.assertEqual(
                Ai._service_url("AI_CHAT_ENDPOINT", "chat/stream"),
                "http://ai.test:8001/chat/stream",
            )

    def test_url_keeps_a_path_prefix(self):
        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001/api"}):
            self.assertEqual(
                Ai._service_url("AI_CHAT_ENDPOINT", "chat/stream"),
                "http://ai.test:8001/api/chat/stream",
            )


class StreamingTest(SimpleTestCase):
    def test_tokens_are_yielded_in_order(self):
        response = FakeResponse(lines=[
            b'data: {"type": "meta", "data": {"model_used": "therapy-ai"}}',
            b'data: {"type": "token", "data": "Hel"}',
            b'data: {"type": "token", "data": "lo"}',
            b'data: {"type": "done"}',
        ])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                tokens = list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertEqual(tokens, ["Hel", "lo"])
        self.assertEqual(post.call_args.kwargs["json"]["model_override"], "therapy-ai")

    def test_the_therapy_endpoint_uses_the_first_variable(self):
        response = FakeResponse(lines=[
            b'data: {"type": "token", "data": "ok"}',
            b'data: {"type": "done"}',
        ])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertEqual(post.call_args.args[0], "http://ai.test:8001/chat/stream")

    def test_problem_solver_uses_its_own_endpoint_and_model(self):
        response = FakeResponse(lines=[
            b'data: {"type": "token", "data": "ok"}',
            b'data: {"type": "done"}',
        ])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_2": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                list(Ai.consiler_ai_responce("hi", [], "tester"))

        self.assertEqual(post.call_args.kwargs["json"]["model_override"], "problem-solver")
        self.assertEqual(post.call_args.args[0], "http://ai.test:8001/chat/stream")

    def test_error_frame_raises(self):
        response = FakeResponse(lines=[
            b'data: {"type": "error", "message": "model exploded"}',
        ])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError) as ctx:
                    list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertIn("model exploded", str(ctx.exception))

    def test_non_stream_body_raises(self):
        response = FakeResponse(lines=[b'{"detail": "not found"}'])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError):
                    list(Ai.therpy_ai_response("hi", [], "tester"))

    def test_keep_alive_comments_are_ignored(self):
        response = FakeResponse(lines=[
            b": keep alive",
            b'data: {"type": "token", "data": "ok"}',
            b'data: {"type": "done"}',
        ])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                tokens = list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertEqual(tokens, ["ok"])

    def test_a_stream_that_stops_in_the_middle_raises(self):
        # The service always ends a stream with a "done" or an "error" frame,
        # so a stream that stops in the middle was cut off.  An empty answer
        # must not be stored as a reply.
        response = FakeResponse(lines=[b'data: {"type": "token", "data": "ok"}'])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError) as ctx:
                    list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertIn("without completing", str(ctx.exception))

    def test_a_plain_text_body_raises(self):
        # A proxy that answers with a plain text error page must not look
        # like an empty answer.
        response = FakeResponse(lines=[b'502 Bad Gateway'])

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError):
                    list(Ai.therpy_ai_response("hi", [], "tester"))

    def test_http_error_raises_with_the_status(self):
        response = FakeResponse(status_code=503, text="service unavailable")

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError) as ctx:
                    list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertIn("503", str(ctx.exception))

    def test_connection_error_raises(self):
        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", side_effect=Ai.requests.ConnectionError("boom")):
                with self.assertRaises(Ai.AIServiceError) as ctx:
                    list(Ai.therpy_ai_response("hi", [], "tester"))

        self.assertIn("boom", str(ctx.exception))


class BlockingEndpointTest(SimpleTestCase):
    def test_summarizer_returns_the_output(self):
        response = FakeResponse(json_data={"output": [{"role": "user", "message": "x"}]})

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_3": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                output = Ai.summarize_chat_history([{"role": "user", "message": "x"}])

        self.assertEqual(output, [{"role": "user", "message": "x"}])
        self.assertEqual(post.call_args.args[0], "http://ai.test:8001/summarizer")

    def test_summarizer_sends_the_conversation_key(self):
        response = FakeResponse(json_data={"output": []})
        conversation = [{"role": "user", "message": "x"}]

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_3": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                Ai.summarize_chat_history(conversation)

        self.assertEqual(post.call_args.kwargs["json"], {"conversation": conversation})

    def test_personality_extractor_sends_the_documented_keys(self):
        response = FakeResponse(json_data={"output": {"trait": "described"}})

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_4": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                output = Ai.personality_extractor([[{"role": "user", "message": "x"}]], {"a": 1})

        self.assertEqual(output, {"trait": "described"})
        self.assertEqual(
            post.call_args.kwargs["json"],
            {
                "conversations": [[{"role": "user", "message": "x"}]],
                "existing_personality_profile": {"a": 1},
            },
        )
        self.assertEqual(post.call_args.args[0], "http://ai.test:8001/personality_extractor")

    def test_summarizer_without_output_raises(self):
        response = FakeResponse(json_data={"nope": 1})

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_3": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError):
                    Ai.summarize_chat_history([])

    def test_assessment_returns_the_result(self):
        response = FakeResponse(json_data={"result": {"Personality": {}}})

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_5": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                result = Ai.assesment({"a": 1}, ["chunk"])

        self.assertEqual(result, {"Personality": {}})
        self.assertEqual(post.call_args.kwargs["json"]["prev_ass"], {"a": 1})
        self.assertEqual(post.call_args.kwargs["json"]["convo"], ["chunk"])

    def test_assessment_without_result_raises(self):
        response = FakeResponse(json_data={"nope": 1})

        with patch.dict(os.environ, {"AI_CHAT_ENDPOINT_5": "http://ai.test:8001"}):
            with patch.object(Ai.requests, "post", return_value=response):
                with self.assertRaises(Ai.AIServiceError):
                    Ai.assesment({}, [])

    def test_timeout_is_taken_from_the_environment(self):
        response = FakeResponse(json_data={"output": []})

        with patch.dict(os.environ, {
            "AI_CHAT_ENDPOINT_3": "http://ai.test:8001",
            "AI_SERVICE_TIMEOUT": "12",
        }):
            with patch.object(Ai.requests, "post", return_value=response) as post:
                Ai.summarize_chat_history([])

        self.assertEqual(post.call_args.kwargs["timeout"], (10, 12.0))
