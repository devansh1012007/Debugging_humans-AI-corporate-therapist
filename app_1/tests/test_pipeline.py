import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from app_1.models import (
    UserChatDB,
    UserDashboard,
    UserHomepageDB,
    UserPersonalityData,
    UserPsycoData,
    UserPsycoProcessedData,
    UserPsycoProcessedDataHistory,
)
from app_1.problems_AI import DashboardError, TeamDashbordLister, userDashboardLister
from app_1 import tasks as tasks_module
from app_1.tasks import get_report, merge_assessment, process_midnight_snapshots

# The assessment endpoint only reports the fields that changed.
ASSESSMENT_DELTA = {
    "Personality": {"Is the user relaxed most of the time?": "Agree"},
    "No Change": False,
    "raise_to_real_therapist": False,
    "confidence": 0.8,
}

# A complete snapshot, as it is stored in the baseline.
ASSESSMENT = {
    "Personality": {"Is the user relaxed most of the time?": "Neutral"},
    "Burnout": {},
    "Depression": {},
    "Anxiety": {},
}


def dashboard_model():
    return userDashboardLister(
        positives=[{"positive": "keeps going"}],
        recommendations=[{"recommendation": "take a break"}],
        common_problems=[{"problem": "stress", "description": "a lot of it"}],
        Notes_for_self=[{"note": "next time"}],
    )


def team_dashboard_model():
    return TeamDashbordLister(
        policy_changes=[{"title": "no meetings", "description": "after 6pm"}],
        common_problems=[{"problem": "stress", "description": "a lot of it"}],
        recommendations=[{"recommendation": "check in"}],
    )


class MergeAssessmentTest(TestCase):
    def test_a_delta_is_merged_into_the_baseline(self):
        baseline = {
            "Personality": {"a": "Neutral", "b": "Neutral"},
            "Burnout": {"c": "Neutral"},
            "Depression": {},
            "Anxiety": {},
        }

        merged = merge_assessment(baseline, {"Personality": {"a": "Agree"}})

        self.assertEqual(merged["Personality"]["a"], "Agree")
        self.assertEqual(merged["Personality"]["b"], "Neutral")
        self.assertEqual(merged["Burnout"], {"c": "Neutral"})

    def test_the_meta_keys_of_a_delta_are_not_merged(self):
        merged = merge_assessment(ASSESSMENT, ASSESSMENT_DELTA)

        self.assertNotIn("No Change", merged)
        self.assertNotIn("confidence", merged)
        self.assertNotIn("raise_to_real_therapist", merged)

    def test_a_missing_baseline_still_produces_the_sections(self):
        merged = merge_assessment({}, {})

        for section in ("Personality", "Burnout", "Depression", "Anxiety"):
            self.assertEqual(merged[section], {})

    def test_an_unknown_answer_does_not_poison_the_baseline(self):
        baseline = {
            "Personality": {"a": "Neutral"},
            "Burnout": {},
            "Depression": {},
            "Anxiety": {},
        }

        merged = merge_assessment(baseline, {"Personality": {"a": "Probably"}})

        self.assertEqual(merged["Personality"]["a"], "Neutral")

    def test_a_malformed_answer_is_ignored(self):
        merged = merge_assessment(
            ASSESSMENT, {"Burnout": {"c": {"nope": 1}, "d": ["Agree"]}}
        )

        self.assertNotIn("c", merged["Burnout"])
        self.assertNotIn("d", merged["Burnout"])

    def test_an_answer_with_a_confidence_is_understood(self):
        """A model may wrap the answer and its confidence in an object."""
        merged = merge_assessment(
            ASSESSMENT,
            {"Personality": {"Is the user relaxed most of the time?": {"answer": "Agree", "confidence": 0.9}}},
        )

        self.assertEqual(
            merged["Personality"]["Is the user relaxed most of the time?"], "Agree"
        )

    def test_the_baseline_is_not_changed_in_place(self):
        baseline = {
            "Personality": {"a": "Neutral"},
            "Burnout": {},
            "Depression": {},
            "Anxiety": {},
        }

        merge_assessment(baseline, {"Personality": {"a": "Agree"}})

        self.assertEqual(baseline["Personality"]["a"], "Neutral")


class GetReportTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="report_user")
        chat = UserHomepageDB.objects.create(owner=self.user, title="Test Chat")
        UserChatDB.objects.create(
            owner=self.user,
            chat=chat,
            content=[
                {"role": "user", "content": "I am fine", "message": "I am fine"},
                {"role": "assistant", "content": "glad to hear", "message": "glad to hear"},
            ],
        )

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_assessment_delta_is_merged_into_the_baseline(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = dict(ASSESSMENT_DELTA)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        stored = UserPsycoData.objects.get(owner=self.user)
        # The changed item is applied ...
        self.assertEqual(
            stored.content["Personality"]["Is the user relaxed most of the time?"],
            "Agree",
        )
        # ... and the untouched sections are still there.
        for section in ("Personality", "Burnout", "Depression", "Anxiety"):
            self.assertIn(section, stored.content)
        # The meta keys of the delta are not part of the assessment.
        self.assertNotIn("No Change", stored.content)
        self.assertNotIn("confidence", stored.content)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_the_stored_baseline_stays_complete(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = dict(ASSESSMENT_DELTA)
        mock_personality.return_value = {"trait": "described"}

        get_report()
        get_report()

        # The second run still receives a complete baseline.
        previous = mock_assessment.call_args_list[1].args[0]
        for section in ("Personality", "Burnout", "Depression", "Anxiety"):
            self.assertIn(section, previous)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_assessment_result_is_accepted_as_a_dict(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        """The assessment comes back as a dict, it must not be parsed again."""
        mock_assessment.return_value = dict(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        processed = UserPsycoProcessedData.objects.get(owner=self.user)
        self.assertIsInstance(processed.content, str)
        report = json.loads(processed.content)
        self.assertIn("big_five", report)
        self.assertIn("clinical_summary", report)

        history = UserPsycoProcessedDataHistory.objects.get(owner=self.user)
        self.assertEqual(len(history.content), 1)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_assessment_result_is_accepted_as_a_json_string(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = json.dumps(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        self.assertTrue(UserPsycoProcessedData.objects.filter(owner=self.user).exists())

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_assessment_arguments_are_not_swapped(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = dict(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        self.assertTrue(mock_assessment.called)
        for call in mock_assessment.call_args_list:
            previous_assessment, conversations = call.args[0], call.args[1]
            self.assertIsInstance(previous_assessment, (dict, type(None)))
            self.assertIsInstance(conversations, list)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_summarizer_receives_messages_not_model_instances(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        """Long conversations are summarised, and the messages are sent."""
        mock_assessment.return_value = dict(ASSESSMENT)
        mock_summarize.return_value = [{"role": "user", "message": "summary"}]
        mock_personality.return_value = {"trait": "described"}

        chat = UserHomepageDB.objects.create(owner=self.user, title="Long Chat")
        UserChatDB.objects.create(
            owner=self.user,
            chat=chat,
            content=[{"role": "user", "content": "word " * 4000, "message": "word " * 4000}],
        )

        get_report()

        self.assertTrue(mock_summarize.called)
        sent = mock_summarize.call_args.args[0]
        self.assertIsInstance(sent, list)
        self.assertTrue(all(isinstance(message, dict) for message in sent))
        self.assertIn("message", sent[0])
        self.assertIn("role", sent[0])

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_a_non_dict_assessment_is_rejected(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = None
        mock_personality.return_value = {"trait": "described"}

        get_report()

        # Nothing is written, and the row is not left half updated.
        self.assertFalse(UserPsycoProcessedData.objects.filter(owner=self.user).exists())
        stored = UserPsycoData.objects.get(owner=self.user)
        self.assertIsInstance(stored.content, dict)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_a_failing_summariser_does_not_abort_the_report(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        from app_1.Ai import AIServiceError

        mock_assessment.return_value = dict(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}
        mock_summarize.side_effect = AIServiceError("ai service down")

        chat = UserHomepageDB.objects.create(owner=self.user, title="Long Chat")
        UserChatDB.objects.create(
            owner=self.user,
            chat=chat,
            content=[{"role": "user", "content": "word " * 4000, "message": "word " * 4000}],
        )

        get_report()

        # The job finished instead of raising, and nothing was scored: the
        # raw conversation is not handed to the model instead of a summary.
        self.assertFalse(UserPsycoProcessedData.objects.filter(owner=self.user).exists())
        self.assertFalse(mock_assessment.called)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_a_failing_ai_service_does_not_abort_the_report(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        from app_1.Ai import AIServiceError

        mock_assessment.side_effect = AIServiceError("ai service down")
        mock_personality.return_value = {"trait": "described"}

        get_report()

        self.assertFalse(UserPsycoProcessedData.objects.filter(owner=self.user).exists())
        self.assertTrue(UserPsycoData.objects.filter(owner=self.user).exists())

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_the_merged_assessment_is_scored_and_not_the_raw_delta(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        """The delta only carries the changed fields, the report needs them all."""
        mock_assessment.return_value = dict(ASSESSMENT_DELTA)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        processed = UserPsycoProcessedData.objects.get(owner=self.user)
        report = json.loads(processed.content)
        # The stored baseline holds the whole personality section, the delta
        # only changes one item.  The report scores the merged assessment, so
        # every item is scored; scoring the raw delta would score one.
        self.assertEqual(report["big_five"]["Neuroticism"]["items_scored"], 10)

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_nothing_is_written_when_the_scoring_fails(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        from app_1.models import UserPsycoDataHistory

        mock_assessment.return_value = dict(ASSESSMENT_DELTA)
        mock_personality.return_value = {"trait": "described"}

        with patch("app_1.tasks.run_assessment", side_effect=RuntimeError("scoring blew up")):
            get_report()

        # The baseline is only written once the assessment could be scored.
        stored = UserPsycoData.objects.get(owner=self.user)
        self.assertEqual(
            stored.content["Personality"]["Is the user relaxed most of the time?"],
            "Neutral",
        )
        self.assertFalse(UserPsycoDataHistory.objects.filter(owner=self.user).exists())
        self.assertFalse(UserPsycoProcessedData.objects.filter(owner=self.user).exists())

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_one_broken_user_does_not_abort_the_report(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        """A user that explodes must not stop the run for the other users."""
        other = User.objects.create_user(username="other_report_user")
        chat = UserHomepageDB.objects.create(owner=other, title="Other Chat")
        UserChatDB.objects.create(
            owner=other,
            chat=chat,
            content=[{"role": "user", "content": "hi", "message": "hi"}],
        )

        mock_assessment.return_value = dict(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}

        real_merge = tasks_module.merge_assessment
        seen = []

        def flaky(baseline, update):
            seen.append(update)
            if len(seen) == 1:
                raise RuntimeError("boom")
            return real_merge(baseline, update)

        with patch("app_1.tasks.merge_assessment", side_effect=flaky):
            get_report()

        # The first user failed, the second one was still processed.
        self.assertEqual(len(seen), 2)
        self.assertTrue(
            UserPsycoProcessedData.objects.filter(owner=other).exists()
        )

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_a_malformed_chat_turn_does_not_abort_the_report(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = dict(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}

        chat = UserHomepageDB.objects.create(owner=self.user, title="Broken Chat")
        UserChatDB.objects.create(
            owner=self.user,
            chat=chat,
            content=["not a turn"],
        )

        get_report()

        self.assertTrue(UserPsycoData.objects.filter(owner=self.user).exists())

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_an_escalation_is_recorded_for_the_manager(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        """The escalation flag must end up where a manager can see it."""
        from app_1.models import Tharipistneeded

        delta = dict(ASSESSMENT_DELTA)
        delta["raise_to_real_therapist"] = True
        mock_assessment.return_value = delta
        mock_personality.return_value = {"trait": "described"}

        get_report()

        self.assertTrue(
            Tharipistneeded.objects.filter(owner=self.user, in_need=True).exists()
        )

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_without_an_escalation_nothing_is_recorded(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        from app_1.models import Tharipistneeded

        mock_assessment.return_value = dict(ASSESSMENT_DELTA)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        self.assertFalse(Tharipistneeded.objects.filter(owner=self.user).exists())

    @patch("app_1.tasks.personality_extractor")
    @patch("app_1.tasks.summarize_chat_history")
    @patch("app_1.tasks.assesment")
    def test_the_personality_profile_uses_the_personality_endpoint(
        self, mock_assessment, mock_summarize, mock_personality
    ):
        mock_assessment.return_value = dict(ASSESSMENT)
        mock_personality.return_value = {"trait": "described"}

        get_report()

        self.assertTrue(mock_personality.called)
        stored = UserPersonalityData.objects.get(owner=self.user)
        self.assertEqual(stored.content, {"trait": "described"})


class MidnightSnapshotTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="snapshot_user")
        chat = UserHomepageDB.objects.create(owner=self.user, title="Test Chat")
        UserChatDB.objects.create(
            owner=self.user,
            chat=chat,
            content=[
                {"role": "user", "content": "I'm feeling stressed", "message": "I'm feeling stressed"},
                {"role": "assistant", "content": "Let's talk", "message": "Let's talk"},
            ],
        )

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_dashboard_is_stored(self, mock_user_dashboard, mock_team_dashboard):
        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.return_value = team_dashboard_model()

        process_midnight_snapshots()

        dashboard = UserDashboard.objects.get(owner=self.user)
        self.assertEqual(len(dashboard.content), 1)
        content = dashboard.content[0]["content"]
        self.assertIn("positives", content)
        self.assertIn("common_problems", content)
        self.assertIn("recommendations", content)

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_a_failing_dashboard_does_not_abort_the_job(self, mock_user_dashboard, mock_team_dashboard):
        mock_user_dashboard.side_effect = DashboardError("model down")
        mock_team_dashboard.return_value = team_dashboard_model()

        process_midnight_snapshots()

        # The job finished instead of blowing up with an AttributeError.
        self.assertTrue(UserDashboard.objects.filter(owner=self.user).exists())

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_a_failing_dashboard_is_not_recorded_as_an_empty_snapshot(
        self, mock_user_dashboard, mock_team_dashboard
    ):
        mock_user_dashboard.side_effect = DashboardError("model down")
        mock_team_dashboard.return_value = team_dashboard_model()

        process_midnight_snapshots()

        dashboard = UserDashboard.objects.get(owner=self.user)
        self.assertEqual(dashboard.content, [])


class TeamSnapshotTest(TestCase):
    """The team dashboard is what a manager sees.

    It is built from the personal dashboards of the team, never from the raw
    chats.
    """

    def setUp(self):
        from app_1.models import Company, OrgNode, StructureLevel, TeamData, TeamDataHistory

        self.user = User.objects.create_user(username="snapshot_user")
        self.lead = User.objects.create_user(username="snapshot_lead")
        chat = UserHomepageDB.objects.create(owner=self.lead, title="Team Chat")
        UserChatDB.objects.create(
            owner=self.lead,
            chat=chat,
            content=[
                {"role": "user", "content": "team trouble", "message": "team trouble"},
            ],
        )

        company = Company.objects.create(name="Test Corp")
        level = StructureLevel.objects.create(company=company, name="Manager", level_rank=2)
        self.manager_node = OrgNode.objects.create(
            user=self.user, name="Manager", company=company,
            structure_level=level, parent=None,
        )
        OrgNode.objects.create(
            user=self.lead, name="Lead", company=company,
            structure_level=level, parent=self.manager_node,
        )

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_the_team_dashboard_is_stored(self, mock_user_dashboard, mock_team_dashboard):
        from app_1.models import TeamData, TeamDataHistory

        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.return_value = team_dashboard_model()

        process_midnight_snapshots()

        team_data = TeamData.objects.get(node=self.manager_node)
        self.assertEqual(len(team_data.content), 1)
        content = team_data.content[0]["content"]
        self.assertIn("policy_changes", content)
        self.assertIn("common_problems", content)

        history = TeamDataHistory.objects.get(node=self.manager_node)
        self.assertEqual(len(history.content), 1)

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_the_team_dashboard_uses_the_personal_dashboards(
        self, mock_user_dashboard, mock_team_dashboard
    ):
        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.return_value = team_dashboard_model()

        process_midnight_snapshots()

        self.assertTrue(mock_team_dashboard.called)
        # The team dashboard is built from the summaries of the team, the raw
        # chats never reach it.
        sent = mock_team_dashboard.call_args.args[0]
        self.assertTrue(sent)
        for team in sent:
            for dashboards in team:
                self.assertIsInstance(dashboards, list)

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_a_failing_team_dashboard_does_not_abort_the_job(
        self, mock_user_dashboard, mock_team_dashboard
    ):
        from app_1.models import TeamData

        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.side_effect = DashboardError("model down")

        process_midnight_snapshots()

        # The personal dashboard of the user was still built.
        self.assertTrue(UserDashboard.objects.filter(owner=self.user).exists())
        self.assertFalse(TeamData.objects.filter(node=self.manager_node).exists())

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_one_broken_employee_does_not_abort_the_job(
        self, mock_user_dashboard, mock_team_dashboard
    ):
        """An exception that escapes the snapshot of a user is contained."""
        other = User.objects.create_user(username="other_snapshot_user")
        chat = UserHomepageDB.objects.create(owner=other, title="Other Chat")
        UserChatDB.objects.create(
            owner=other,
            chat=chat,
            content=[{"role": "user", "content": "hi", "message": "hi"}],
        )

        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.return_value = team_dashboard_model()

        seen = []

        def flaky(chats, existing):
            seen.append(chats)
            if len(seen) == 1:
                raise RuntimeError("boom")
            return dashboard_model()

        with patch("app_1.tasks.UserDashboard_data", side_effect=flaky):
            process_midnight_snapshots()

        # The first user failed, the second one was still processed.
        self.assertEqual(len(seen), 2)
        self.assertTrue(UserDashboard.objects.filter(owner=other).exists())

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_a_malformed_chat_turn_does_not_abort_the_snapshot(
        self, mock_user_dashboard, mock_team_dashboard
    ):
        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.return_value = team_dashboard_model()

        chat = UserHomepageDB.objects.create(owner=self.user, title="Broken Chat")
        UserChatDB.objects.create(owner=self.user, chat=chat, content=["not a turn"])

        process_midnight_snapshots()

        # The row is created before the chats are read, so the content is what
        # shows that the snapshot really ran.
        dashboard = UserDashboard.objects.get(owner=self.user)
        self.assertEqual(len(dashboard.content), 1)

    @patch("app_1.tasks.TeamDashboard_data")
    @patch("app_1.tasks.UserDashboard_data")
    def test_an_unexpected_team_error_does_not_abort_the_job(
        self, mock_user_dashboard, mock_team_dashboard
    ):
        """An exception that escapes the team dashboard is contained."""
        mock_user_dashboard.return_value = dashboard_model()
        mock_team_dashboard.side_effect = RuntimeError("boom")

        process_midnight_snapshots()

        # The personal dashboards were still built.
        self.assertTrue(UserDashboard.objects.filter(owner=self.user).exists())
