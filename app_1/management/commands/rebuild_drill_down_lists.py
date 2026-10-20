# app_1/management/commands/rebuild_drill_down_lists.py
"""Rebuilds the drill down list of every node of the organisation chart.

The drill down list is what the frontend uses to navigate the hierarchy, so
it has to be rebuilt whenever the chart changes.
"""
from django.core.management.base import BaseCommand

from app_1.models import OrgNode
from app_1.tasks import generate_drill_down_lists


class Command(BaseCommand):
    help = "Rebuilds the drill down list of every org node."

    def handle(self, *args, **options):
        nodes = OrgNode.objects.all()
        for node in nodes:
            generate_drill_down_lists(node)
        self.stdout.write(f"Rebuilt the drill down list of {nodes.count()} nodes.")
