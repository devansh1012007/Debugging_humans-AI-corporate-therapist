from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase

import threading

from app_1.models import Company, OrgNode, StructureLevel
from app_1.permissions import IsHierarchicalSuperior


class FakeRequest:
    def __init__(self, user):
        self.user = user


class IsHierarchicalSuperiorTest(TestCase):
    """The permission walks the organisation chart."""
    def setUp(self):
        self.company = Company.objects.create(name="Test Corp")
        self.ceo_level = StructureLevel.objects.create(
            company=self.company, name="CEO", level_rank=1
        )
        self.manager_level = StructureLevel.objects.create(
            company=self.company, name="Manager", level_rank=2
        )
        self.lead_level = StructureLevel.objects.create(
            company=self.company, name="Team Lead", level_rank=3
        )

        self.ceo = User.objects.create_user(username="ceo")
        self.manager = User.objects.create_user(username="manager")
        self.lead = User.objects.create_user(username="lead")
        self.outsider = User.objects.create_user(username="outsider")

        self.ceo_node = OrgNode.objects.create(
            user=self.ceo, name="CEO", company=self.company,
            structure_level=self.ceo_level, parent=None,
        )
        self.manager_node = OrgNode.objects.create(
            user=self.manager, name="Manager", company=self.company,
            structure_level=self.manager_level, parent=self.ceo_node,
        )
        self.lead_node = OrgNode.objects.create(
            user=self.lead, name="Lead", company=self.company,
            structure_level=self.lead_level, parent=self.manager_node,
        )

    def check(self, user, target):
        return IsHierarchicalSuperior().has_object_permission(
            FakeRequest(user), None, target
        )

    def test_a_manager_may_act_on_their_own_node(self):
        self.assertTrue(self.check(self.manager, self.manager_node))

    def test_a_manager_may_act_on_a_direct_report(self):
        self.assertTrue(self.check(self.manager, self.lead_node))

    def test_a_manager_may_act_on_a_node_deeper_in_the_tree(self):
        # The manager has two direct reports, only one of them has a team.
        other_lead = OrgNode.objects.create(
            user=User.objects.create_user(username="other_lead"),
            name="Other Lead", company=self.company,
            structure_level=self.lead_level, parent=self.manager_node,
        )
        deep_lead = OrgNode.objects.create(
            user=User.objects.create_user(username="deep"),
            name="Deep Lead", company=self.company,
            structure_level=self.lead_level, parent=other_lead,
        )
        self.assertTrue(self.check(self.manager, deep_lead))

    def test_a_manager_may_not_act_on_their_manager(self):
        self.assertFalse(self.check(self.manager, self.ceo_node))

    def test_a_manager_may_not_act_on_a_colleague(self):
        # A colleague sits on the same level, under the same manager.
        colleague = OrgNode.objects.create(
            user=User.objects.create_user(username="colleague"),
            name="Colleague", company=self.company,
            structure_level=self.manager_level, parent=self.ceo_node,
        )
        self.assertFalse(self.check(self.manager, colleague))

    def test_a_user_without_a_node_has_no_access(self):
        self.assertFalse(self.check(self.outsider, self.manager_node))

    def test_a_node_of_another_company_is_not_reachable(self):
        other_company = Company.objects.create(name="Other Corp")
        other_level = StructureLevel.objects.create(
            company=other_company, name="CEO", level_rank=1
        )
        other_node = OrgNode.objects.create(
            user=User.objects.create_user(username="other_ceo"),
            name="Other CEO", company=other_company,
            structure_level=other_level, parent=None,
        )
        self.assertFalse(self.check(self.manager, other_node))


class CyclicTreeTest(TransactionTestCase):
    """A broken tree must not hang the permission check.

    It is a ``TransactionTestCase``: the walk runs in a second thread and a
    thread does not see the rows of an uncommitted transaction.
    """

    def test_a_cycle_in_the_tree_does_not_loop_forever(self):
        company = Company.objects.create(name="Cycle Corp")
        level = StructureLevel.objects.create(
            company=company, name="Manager", level_rank=2
        )
        first = User.objects.create_user(username="first")
        second = User.objects.create_user(username="second")
        first_node = OrgNode.objects.create(
            user=first, name="First", company=company,
            structure_level=level, parent=None,
        )
        second_node = OrgNode.objects.create(
            user=second, name="Second", company=company,
            structure_level=level, parent=first_node,
        )
        # The tree points at itself.
        first_node.parent = second_node
        first_node.save()

        result = {}

        def walk():
            result["ids"] = IsHierarchicalSuperior.descendant_ids(first_node.id)

        worker = threading.Thread(target=walk, daemon=True)
        worker.start()
        worker.join(timeout=10)

        self.assertFalse(worker.is_alive(), "the walk did not stop in a cyclic tree")
        self.assertNotIn(first_node.id, result.get("ids", set()))


class OrgNodeVisibilityTest(TestCase):
    """The organisation chart is only visible in the subtree of the requester."""

    def setUp(self):
        from rest_framework.test import APIClient

        self.company = Company.objects.create(name="Test Corp")
        self.level = StructureLevel.objects.create(
            company=self.company, name="Manager", level_rank=2
        )
        self.manager = User.objects.create_user(username="manager")
        self.lead = User.objects.create_user(username="lead")
        self.rival = User.objects.create_user(username="rival")

        self.manager_node = OrgNode.objects.create(
            user=self.manager, name="Manager", company=self.company,
            structure_level=self.level, parent=None,
        )
        self.lead_node = OrgNode.objects.create(
            user=self.lead, name="Lead", company=self.company,
            structure_level=self.level, parent=self.manager_node,
        )
        # A node of another company, with the same manager in another tree.
        self.rival_node = OrgNode.objects.create(
            user=self.rival, name="Rival", company=self.company,
            structure_level=self.level, parent=None,
        )

        self.client = APIClient()
        self.client.force_authenticate(self.manager)

    def test_only_the_own_subtree_is_listed(self):
        response = self.client.get("/DashBoardData/")

        self.assertEqual(response.status_code, 200)
        names = [row["name"] for row in response.json()]
        self.assertIn("Lead", names)
        self.assertNotIn("Rival", names)

    def test_a_node_of_another_tree_is_not_reachable(self):
        response = self.client.get(f"/DashBoardData/{self.rival_node.id}/")

        self.assertEqual(response.status_code, 404)

    def test_a_user_without_a_node_sees_nothing(self):
        from rest_framework.test import APIClient

        outsider = User.objects.create_user(username="outsider")
        client = APIClient()
        client.force_authenticate(outsider)

        response = client.get("/DashBoardData/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
