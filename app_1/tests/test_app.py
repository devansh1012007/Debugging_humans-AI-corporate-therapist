from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from app_1.models import (
    Company,
    OrgNode,
    StructureLevel,
    UserChatDB,
    UserChatSummary,
    UserHomepageDB,
)
from app_1.tasks import mid_night


class SchedulerTest(TestCase):
    @patch("app_1.management.commands.run_scheduler.BlockingScheduler")
    def test_both_jobs_are_registered(self, mock_scheduler):
        """The daily and the 15 day job have to be scheduled."""
        from app_1.management.commands.run_scheduler import Command

        scheduler = mock_scheduler.return_value
        scheduler.start.side_effect = KeyboardInterrupt

        Command().handle()

        job_ids = [call.kwargs["id"] for call in scheduler.add_job.call_args_list]
        self.assertIn("my_daily_task", job_ids)
        self.assertIn("my_15_day_task", job_ids)


class MidNightTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="summarise_me")
        chat = UserHomepageDB.objects.create(owner=self.user, title="Test Chat")
        self.history = UserChatDB.objects.create(
            owner=self.user,
            chat=chat,
            content=[{"role": "user", "content": "hi", "message": "hi"}],
            to_be_summarized=True,
        )

    @patch("app_1.tasks.summarize_chat_history")
    def test_marked_chats_are_summarised(self, mock_summarize):
        mock_summarize.return_value = [{"role": "user", "message": "a short summary"}]

        mid_night()

        self.history.refresh_from_db()
        self.assertFalse(self.history.to_be_summarized)

        summary = UserChatSummary.objects.get(owner=self.user)
        self.assertEqual(summary.chat_id, self.history.chat_id)
        self.assertEqual(summary.content, [{"role": "user", "message": "a short summary"}])

    @patch("app_1.tasks.summarize_chat_history")
    def test_a_failing_summariser_keeps_the_flag(self, mock_summarize):
        from app_1.Ai import AIServiceError

        mock_summarize.side_effect = AIServiceError("ai service down")

        mid_night()

        self.history.refresh_from_db()
        self.assertTrue(self.history.to_be_summarized)
        self.assertFalse(UserChatSummary.objects.filter(owner=self.user).exists())


class ReplaceEmployeeTest(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Test Corp")
        self.ceo_level = StructureLevel.objects.create(
            company=self.company, name="CEO", level_rank=1
        )
        self.employee_level = StructureLevel.objects.create(
            company=self.company, name="Employee", level_rank=2
        )

        self.ceo = User.objects.create_user(username="ceo")
        self.employee = User.objects.create_user(username="employee")
        self.replacement = User.objects.create_user(username="replacement")

        self.ceo_node = OrgNode.objects.create(
            user=self.ceo, name="CEO", company=self.company,
            structure_level=self.ceo_level, parent=None,
        )
        self.employee_node = OrgNode.objects.create(
            user=self.employee, name="Employee", company=self.company,
            structure_level=self.employee_level, parent=self.ceo_node,
        )
        self.replacement_node = OrgNode.objects.create(
            user=self.replacement, name="Replacement", company=self.company,
            structure_level=self.employee_level, parent=self.ceo_node,
        )

        self.admin = User.objects.create_user(username="admin", password="pw", is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_an_employee_can_be_replaced(self):
        response = self.client.post(
            f"/DashBoardData/{self.employee_node.id}/replace_employee/",
            {"replacement": self.replacement_node.id},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(OrgNode.objects.filter(id=self.employee_node.id).exists())

        self.replacement_node.refresh_from_db()
        self.assertEqual(self.replacement_node.structure_level_id, self.employee_level.id)
