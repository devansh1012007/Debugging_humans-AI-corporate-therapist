"""Tests for the chat endpoints.

The context window is the part of the chat that decides what the model sees,
so it is pinned here: the newest turns are kept as they are, the older ones
are summarised and the summary is flattened into the window.
"""

import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from app_1.models import UserChatDB, UserHomepageDB


class ContextWindowTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="chatter")
        self.chat = UserHomepageDB.objects.create(owner=self.user, title="Chat")
        self.history = UserChatDB.objects.create(
            owner=self.user,
            chat=self.chat,
            content=[],
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def write_history(self, turns):
        self.history.content = turns
        self.history.save()

    def post(self):
        response = self.client.post(
            "/ChatData/continue_chat/",
            {"prompt": "hello", "mode": "therapy", "ChatID": self.chat.id},
            format="json",
        )
        # The answer is streamed, the view only runs when the stream is read.
        if response.status_code == 200 and response.streaming:
            list(response.streaming_content)
        return response

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_a_short_conversation_is_sent_as_it_is(self, mock_summarize, mock_ai):
        mock_ai.return_value = iter(["ok"])
        self.write_history([
            {"role": "user", "content": "hi", "message": "hi"},
            {"role": "assistant", "content": "hello", "message": "hello"},
        ])

        self.post()

        mock_summarize.assert_not_called()
        window = mock_ai.call_args.args[1]
        self.assertEqual([turn["message"] for turn in window], ["hi", "hello"])

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_the_old_turns_are_summarised_and_the_newest_are_kept(
        self, mock_summarize, mock_ai
    ):
        mock_ai.return_value = iter(["ok"])
        mock_summarize.return_value = [{"role": "user", "message": "SUMMARY"}]

        old = "word " * 4000
        self.write_history([
            {"role": "user", "content": old, "message": old},
            {"role": "assistant", "content": old, "message": old},
            {"role": "user", "content": "the newest turn", "message": "the newest turn"},
        ])

        self.post()

        self.assertTrue(mock_summarize.called)
        window = mock_ai.call_args.args[1]
        # The summary is flattened into the window, a nested summary is not a
        # valid turn.
        self.assertTrue(all(isinstance(turn, dict) for turn in window))
        self.assertEqual(window[0], {"role": "user", "message": "SUMMARY"})
        # The newest turn is still there, as it is.
        self.assertEqual(window[-1]["message"], "the newest turn")

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_the_window_is_bounded(self, mock_summarize, mock_ai):
        """A long conversation must not be sent to the model in full."""
        mock_ai.return_value = iter(["ok"])
        mock_summarize.return_value = [{"role": "user", "message": "SUMMARY"}]

        turn = "word " * 400
        self.write_history(
            [{"role": "user", "content": turn, "message": turn} for _ in range(50)]
        )

        self.post()

        window = mock_ai.call_args.args[1]
        # One summary plus the newest turns, not fifty turns.
        self.assertLess(len(window), 20)

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_a_malformed_turn_does_not_shift_the_border(
        self, mock_summarize, mock_ai
    ):
        """A malformed turn must not be sent twice and must not be summarised."""
        mock_ai.return_value = iter(["ok"])
        mock_summarize.return_value = [{"role": "user", "message": "SUMMARY"}]

        old = "word " * 4000
        self.write_history([
            {"role": "user", "content": old, "message": old},
            {"role": "user", "content": "the newest turn", "message": "the newest turn"},
            "not a turn",
        ])

        self.post()

        window = mock_ai.call_args.args[1]
        messages = [turn.get("message") for turn in window if isinstance(turn, dict)]
        # The newest turn is sent exactly once.
        self.assertEqual(messages.count("the newest turn"), 1)
        # The malformed turn is not sent at all.
        self.assertNotIn("not a turn", messages)
        # And the newest turn is not summarised as well, it is kept as it is.
        summarised = mock_summarize.call_args.args[0]
        self.assertNotIn(
            "the newest turn", [turn.get("message") for turn in summarised]
        )

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_a_conversation_of_malformed_turns_is_not_summarised(
        self, mock_summarize, mock_ai
    ):
        """There is nothing to summarise, so the summariser is not called."""
        mock_ai.return_value = iter(["ok"])

        self.write_history(["not a turn"])

        response = self.post()

        mock_summarize.assert_not_called()
        self.assertEqual(response.status_code, 200)

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_a_failing_summariser_answers_with_503(self, mock_summarize, mock_ai):
        from app_1.Ai import AIServiceError

        mock_summarize.side_effect = AIServiceError("ai service down")

        old = "word " * 4000
        self.write_history([
            {"role": "user", "content": old, "message": old},
            {"role": "user", "content": "the newest turn", "message": "the newest turn"},
        ])

        response = self.post()

        self.assertEqual(response.status_code, 503)
        mock_ai.assert_not_called()

    @patch("app_1.views.therpy_ai_response")
    @patch("app_1.views.summarize_chat_history")
    def test_the_reply_is_stored_with_the_turn(self, mock_summarize, mock_ai):
        mock_ai.return_value = iter(["hello ", "there"])
        self.write_history([
            {"role": "user", "content": "hi", "message": "hi"},
        ])

        self.post()

        self.history.refresh_from_db()
        self.assertEqual(self.history.content[-2]["role"], "user")
        self.assertEqual(self.history.content[-2]["content"], "hello")
        self.assertEqual(self.history.content[-1]["role"], "assistant")
        self.assertEqual(self.history.content[-1]["content"], "hello there")
        self.assertTrue(self.history.to_be_summarized)


class ChatPermissionTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="chatter")
        self.other = User.objects.create_user(username="stranger")
        self.chat = UserHomepageDB.objects.create(owner=self.user, title="Chat")
        self.history = UserChatDB.objects.create(
            owner=self.user, chat=self.chat, content=[]
        )

    def test_the_chat_of_another_user_is_not_reachable(self):
        client = APIClient()
        client.force_authenticate(self.other)

        response = client.post(
            "/ChatData/continue_chat/",
            {"prompt": "hello", "mode": "therapy", "ChatID": self.chat.id},
            format="json",
        )

        self.assertEqual(response.status_code, 404)

    def test_a_chat_content_that_is_not_a_list_is_rejected(self):
        client = APIClient()
        client.force_authenticate(self.user)

        response = client.post(
            "/ChatData/",
            {"chat": self.chat.id, "content": {"evil": "shape"}},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        # The rejection has to be about the content, not about another field.
        self.assertIn("content", str(response.data))


class TherapistNeededScopeTest(TestCase):
    """An escalation record says that a person needs a therapist.

    It may only be seen by the person itself and by their manager.
    """

    def setUp(self):
        from app_1.models import Tharipistneeded

        self.user = User.objects.create_user(username="patient")
        self.other = User.objects.create_user(username="stranger")
        self.mine = Tharipistneeded.objects.create(owner=self.user, in_need=True)
        self.theirs = Tharipistneeded.objects.create(owner=self.other, in_need=True)

    def test_a_user_only_sees_their_own_record(self):
        client = APIClient()
        client.force_authenticate(self.user)

        response = client.get("/TherapistNeeded/")

        self.assertEqual(response.status_code, 200)
        owners = [row["owner"] for row in response.json()]
        self.assertIn(self.user.id, owners)
        self.assertNotIn(self.other.id, owners)

    def test_a_user_may_not_delete_the_record_of_another_user(self):
        client = APIClient()
        client.force_authenticate(self.user)

        response = client.delete(f"/TherapistNeeded/{self.theirs.id}/")

        self.assertEqual(response.status_code, 404)

    def test_a_user_may_create_their_own_record(self):
        client = APIClient()
        client.force_authenticate(self.user)

        response = client.post("/TherapistNeeded/", {}, format="json")

        self.assertEqual(response.status_code, 201)
