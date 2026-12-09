#!/usr/bin/env python3
"""Create a small, isolated, synthetic MindSpace manager demo for README captures.

This command is intentionally restricted to the dedicated screenshot database.
It does not seed chat content, psychometric results, clinical assessments,
escalation flags, or any real employee records.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if os.environ.get("MINDSPACE_SCREENSHOT_DEMO") != "1":
    raise SystemExit("Refusing to seed: set MINDSPACE_SCREENSHOT_DEMO=1 explicitly.")
if os.environ.get("DB_NAME") != "mindspace_demo_ci":
    raise SystemExit("Refusing to seed: DB_NAME must be the isolated mindspace_demo_ci database.")
if os.environ.get("DB_HOST") not in {"127.0.0.1", "localhost"}:
    raise SystemExit("Refusing to seed: screenshot data may only be written to a local database.")
credentials_path = os.environ.get("MINDSPACE_CREDENTIALS_PATH")
if not credentials_path:
    raise SystemExit("MINDSPACE_CREDENTIALS_PATH is required.")

os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    "backend_AI_Corporate_therapist.settings",
)

import django  # noqa: E402

django.setup()

from django.contrib.auth.models import User  # noqa: E402
from django.db import transaction  # noqa: E402

from app_1.models import (  # noqa: E402
    Company,
    OrgNode,
    StructureLevel,
    TeamData,
    UserDashboard,
    UserDrillDown,
    UserPsycoProcessedData,
    UserPsycoProcessedDataHistory,
)


def create_user(username: str, name: str, password: str | None = None) -> User:
    first_name, _, last_name = name.partition(" ")
    user, created = User.objects.get_or_create(
        username=username,
        defaults={
            "email": f"{username}@mindspace-demo.invalid",
            "first_name": first_name,
            "last_name": last_name,
            "is_active": True,
        },
    )
    user.email = f"{username}@mindspace-demo.invalid"
    user.first_name = first_name
    user.last_name = last_name
    user.is_active = True
    if password is not None:
        user.set_password(password)
    elif created:
        user.set_unusable_password()
    user.save()
    return user


def create_node(
    user: User,
    name: str,
    company: Company,
    level: StructureLevel,
    parent: OrgNode | None,
) -> OrgNode:
    node, _ = OrgNode.objects.update_or_create(
        user=user,
        defaults={
            "name": name,
            "company": company,
            "structure_level": level,
            "parent": parent,
        },
    )
    return node


def create_vacant_node(
    name: str,
    company: Company,
    level: StructureLevel,
    parent: OrgNode,
) -> OrgNode:
    node = OrgNode.objects.filter(
        user__isnull=True,
        name=name,
        company=company,
        parent=parent,
    ).first()
    if node is None:
        node = OrgNode.objects.create(
            user=None,
            name=name,
            company=company,
            structure_level=level,
            parent=parent,
        )
    return node


def snapshot(problems: list[dict], actions: list[dict], policies: list[dict]) -> list[dict]:
    """TeamData's existing API shape: a list containing one aggregate snapshot."""
    return [{
        "common_problems": problems,
        "recommendations": actions,
        "policy_changes": policies,
    }]


def main() -> None:
    manager_password = secrets.token_urlsafe(24)

    with transaction.atomic():
        company, _ = Company.objects.get_or_create(
            name="MindSpace Developer Demo",
        )
        levels = {}
        for rank, label in [
            (1, "CEO"),
            (2, "VP / Director"),
            (3, "Manager"),
            (4, "Team Lead"),
            (5, "Developer"),
        ]:
            levels[label], _ = StructureLevel.objects.get_or_create(
                company=company,
                name=label,
                level_rank=rank,
            )

        ceo_user = create_user("demo.ceo", "Nisha Kapoor")
        vp_user = create_user("priya.sharma", "Priya Sharma")
        manager_user = create_user(
            "arjun.singh",
            "Arjun Singh",
            password=manager_password,
        )
        sanjay_user = create_user("sanjay.reddy", "Sanjay Reddy")
        pooja_user = create_user("pooja.desai", "Pooja Desai")

        ceo_node = create_node(
            ceo_user,
            "Nisha Kapoor (CEO)",
            company,
            levels["CEO"],
            None,
        )
        vp_node = create_node(
            vp_user,
            "Priya Sharma (VP Engineering)",
            company,
            levels["VP / Director"],
            ceo_node,
        )
        manager_node = create_node(
            manager_user,
            "Arjun Singh (Engineering Manager - Backend)",
            company,
            levels["Manager"],
            vp_node,
        )
        sanjay_node = create_node(
            sanjay_user,
            "Sanjay Reddy (Team Lead - Microservices)",
            company,
            levels["Team Lead"],
            manager_node,
        )
        pooja_node = create_node(
            pooja_user,
            "Pooja Desai (Team Lead - API Gateway)",
            company,
            levels["Team Lead"],
            manager_node,
        )

        # Vacant synthetic developer seats make the team-lead drill-downs
        # visibly hierarchical without creating additional login accounts.
        create_vacant_node(
            "Amit Verma (Senior Backend Engineer)",
            company,
            levels["Developer"],
            sanjay_node,
        )
        create_vacant_node(
            "Kavya Pillai (Backend Engineer)",
            company,
            levels["Developer"],
            sanjay_node,
        )
        create_vacant_node(
            "Deepak Saxena (API Engineer)",
            company,
            levels["Developer"],
            pooja_node,
        )
        create_vacant_node(
            "Priyanka Choudhary (API Engineer)",
            company,
            levels["Developer"],
            pooja_node,
        )

        # The manager's own demo profile uses ordinary workload themes only.
        UserDashboard.objects.update_or_create(
            owner=manager_user,
            defaults={
                "content": {
                    "_personal_dashboard_data": {
                        "positive": [
                            {"positive": "Creates clear technical direction and gives engineers room to own delivery."},
                            {"positive": "Keeps cross-team communication constructive during complex releases."},
                            {"positive": "Makes time for mentoring and practical knowledge sharing."},
                        ],
                        "common_problems": [
                            {"problem": "Meeting Load", "description": "Recurring coordination meetings are fragmenting longer focus blocks."},
                            {"problem": "Release Coordination", "description": "Several parallel workstreams create short periods of deadline pressure."},
                            {"problem": "Context Switching", "description": "Moving between architecture reviews, incident follow-ups, and people leadership can make prioritisation harder."},
                        ],
                        "recommendation": [
                            {"recommendation": "Protect two recurring focus blocks each week and move status updates to an async format."},
                            {"recommendation": "Rotate release coordination ownership across the lead group."},
                            {"recommendation": "Keep a short weekly priority review with the VP and team leads."},
                        ],
                    }
                }
            },
        )

        # A fully synthetic assessment fixture belongs ONLY to the manager's\n        # own demo account. It exercises the personal report UI; it is not a\n        # diagnosis, validated screening result, or source of recommendations.\n        demo_note = "Synthetic demo value only; not a clinical interpretation."\n        big_five = {\n            "Neuroticism": {"raw_score": 22.0, "max_possible": 50, "level": "Average", "interpretation": demo_note},\n            "Extraversion": {"raw_score": 34.0, "max_possible": 50, "level": "Average", "interpretation": demo_note},\n            "Openness to Experience": {"raw_score": 39.0, "max_possible": 50, "level": "High", "interpretation": demo_note},\n            "Agreeableness": {"raw_score": 36.0, "max_possible": 50, "level": "High", "interpretation": demo_note},\n            "Conscientiousness": {"raw_score": 41.0, "max_possible": 50, "level": "High", "interpretation": demo_note},\n        }\n\n        def assessment_snapshot(depression_score: int, anxiety_score: int, stress_score: int, resilience_score: int) -> dict:\n            return {\n                "clinical_summary": {\n                    "overall_risk_level": "Illustrative",\n                    "active_clinical_flags": [],\n                    "recommendation": "Synthetic interface fixture only. This report does not assess health or provide clinical advice.",\n                },\n                "big_five": big_five,\n                "burnout": {\n                    "overall_burnout": "Illustrative sample only",\n                    "Emotional Exhaustion": {"score": 13, "max_possible": 54, "level": "Low", "interpretation": demo_note},\n                    "Depersonalization": {"score": 4, "max_possible": 30, "level": "Low", "interpretation": demo_note},\n                    "Personal Accomplishment": {"score": 34, "max_possible": 48, "level": "Average", "interpretation": demo_note},\n                },\n                "depression": {\n                    "total_score": depression_score,\n                    "max_possible": 52,\n                    "severity": "Minimal",\n                    "interpretation": demo_note,\n                    "item_scores": {"Sample item A": 1, "Sample item B": 0, "Sample item C": 1},\n                },\n                "anxiety": {\n                    "total_score": anxiety_score,\n                    "max_possible": 56,\n                    "severity": "Mild",\n                    "psychic_subscale_score": anxiety_score // 2,\n                    "somatic_subscale_score": anxiety_score - anxiety_score // 2,\n                    "interpretation": demo_note,\n                    "item_scores": {"Sample item A": 1, "Sample item B": 0, "Sample item C": 1},\n                },\n                "stress": {\n                    "total_score": stress_score,\n                    "max_possible": 40,\n                    "severity": "Mild",\n                    "interpretation": demo_note,\n                    "item_scores": {"Sample item A": 1, "Sample item B": 2, "Sample item C": 1},\n                },\n                "resilience": {\n                    "total_score": resilience_score,\n                    "max_possible": 40,\n                    "level": "Moderate",\n                    "interpretation": demo_note,\n                    "item_scores": {"Sample item A": 3, "Sample item B": 4, "Sample item C": 3},\n                },\n            }\n\n        current_assessment = assessment_snapshot(6, 8, 13, 29)\n        UserPsycoProcessedData.objects.update_or_create(\n            owner=manager_user,\n            defaults={"content": current_assessment},\n        )\n        assessment_history = [\n            {"date": "2026-10-20", **assessment_snapshot(10, 13, 17, 24)},\n            {"date": "2026-11-03", **assessment_snapshot(8, 10, 15, 26)},\n            {"date": "2026-11-17", **current_assessment},\n        ]\n        UserPsycoProcessedDataHistory.objects.update_or_create(\n            owner=manager_user,\n            defaults={"content": assessment_history},\n        )\n\n        # Only manager-visible aggregate team information is populated below.
        # No subordinate UserDashboard, UserChatDB, or assessment records exist.
        TeamData.objects.update_or_create(
            node=manager_node,
            defaults={
                "content": snapshot(
                    problems=[
                        {"problem": "On-call Coverage Concentration", "description": "Incident response knowledge is concentrated in a small part of the backend group."},
                        {"problem": "Cross-team Handoffs", "description": "Microservices and API gateway changes sometimes reach integration late in the delivery cycle."},
                        {"problem": "Focus-time Fragmentation", "description": "Frequent coordination meetings reduce uninterrupted engineering time."},
                    ],
                    actions=[
                        {"recommendation": "Introduce a rotating primary and secondary on-call schedule with a documented handover."},
                        {"recommendation": "Add a short API contract review before cross-team implementation starts."},
                        {"recommendation": "Reserve two meeting-light blocks in the engineering calendar."},
                    ],
                    policies=[
                        {"title": "Release Readiness Checklist", "description": "Use one shared checklist for service ownership, rollback notes, and API compatibility."},
                        {"title": "Knowledge Rotation", "description": "Pair engineers across services during routine maintenance work."},
                    ],
                )
            },
        )
        TeamData.objects.update_or_create(
            node=sanjay_node,
            defaults={
                "content": snapshot(
                    problems=[
                        {"problem": "Alert Ownership", "description": "A narrow set of engineers currently handles the most familiar production alerts."},
                        {"problem": "Service Documentation", "description": "Runbooks for less common failure paths need consistent updates."},
                        {"problem": "Review Queue Peaks", "description": "Pull-request reviews cluster around release cut-offs."},
                    ],
                    actions=[
                        {"recommendation": "Rotate alert shadowing so more engineers learn the service response workflow."},
                        {"recommendation": "Add a runbook update to the definition of done for operational changes."},
                        {"recommendation": "Set a daily review window before the release cut-off."},
                    ],
                    policies=[
                        {"title": "Operational Pairing", "description": "Pair a second engineer on selected incidents and post-incident follow-ups."},
                        {"title": "Runbook Ownership", "description": "Assign an owner and review date to each critical service runbook."},
                    ],
                )
            },
        )
        TeamData.objects.update_or_create(
            node=pooja_node,
            defaults={
                "content": snapshot(
                    problems=[
                        {"problem": "Contract Change Visibility", "description": "Consumers do not always see gateway contract changes early enough."},
                        {"problem": "Integration Test Gaps", "description": "A few edge cases are still discovered late in cross-service testing."},
                        {"problem": "Review Bottlenecks", "description": "A small number of reviewers are frequently pulled into urgent API changes."},
                    ],
                    actions=[
                        {"recommendation": "Publish versioned contract notes when a gateway change is proposed."},
                        {"recommendation": "Add consumer-driven checks for the most-used integration paths."},
                        {"recommendation": "Spread code-owner coverage across the API gateway modules."},
                    ],
                    policies=[
                        {"title": "API Compatibility Review", "description": "Run a lightweight compatibility review before merging externally visible contract changes."},
                        {"title": "Reviewer Coverage", "description": "Maintain at least two active reviewers for each critical gateway area."},
                    ],
                )
            },
        )

        UserDrillDown.objects.update_or_create(
            owner=manager_user,
            defaults={
                "content": [
                    {
                        "node_id": manager_node.id,
                        "name": manager_node.name,
                        "title": "Manager",
                        "has_team": True,
                    },
                    {
                        "node_id": sanjay_node.id,
                        "name": sanjay_node.name,
                        "title": "Team Lead",
                        "has_team": True,
                    },
                    {
                        "node_id": pooja_node.id,
                        "name": pooja_node.name,
                        "title": "Team Lead",
                        "has_team": True,
                    },
                ]
            },
        )

    credentials_file = Path(credentials_path)
    credentials_file.parent.mkdir(parents=True, exist_ok=True)
    credentials_file.write_text(
        json.dumps({"username": "arjun.singh", "password": manager_password}),
        encoding="utf-8",
    )
    try:
        credentials_file.chmod(0o600)
    except OSError:
        pass

    print(
        "Created isolated synthetic manager demo: "
        "1 manager, 2 team leads, 4 vacant developer seats, "
        "1 manager summary, 3 aggregate TeamData snapshots, "
        "1 manager-only synthetic assessment with 3 history points."
    )


if __name__ == "__main__":
    main()
