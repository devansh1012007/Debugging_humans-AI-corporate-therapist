#!/usr/bin/env python3
"""Log into the local MindSpace demo as its seeded manager and capture views."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


def watermark(page) -> None:
    page.evaluate(
        """() => {
          const old = document.getElementById("mindspace-demo-watermark");
          if (old) old.remove();
          const label = document.createElement("div");
          label.id = "mindspace-demo-watermark";
          label.textContent = "SYNTHETIC DEMO  •  NOT A CLINICAL REPORT";
          Object.assign(label.style, {
            position: "fixed",
            top: "14px",
            right: "18px",
            zIndex: "999999",
            padding: "9px 14px",
            borderRadius: "999px",
            background: "rgba(15, 23, 42, .92)",
            border: "1px solid rgba(129, 140, 248, .65)",
            color: "#c7d2fe",
            font: "700 12px/1.1 Inter, system-ui, sans-serif",
            letterSpacing: ".08em",
            boxShadow: "0 8px 28px rgba(0,0,0,.28)",
            pointerEvents: "none"
          });
          document.body.appendChild(label);
        }"""
    )


def save(page, path: Path) -> None:
    watermark(page)
    page.wait_for_timeout(900)
    page.screenshot(path=str(path), full_page=True, animations="disabled")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frontend-url", required=True)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--credentials", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    credentials = json.loads(Path(args.credentials).read_text(encoding="utf-8"))
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1680, "height": 1180},
            device_scale_factor=1,
            color_scheme="dark",
        )
        context.add_cookies(
            [{
                "name": "consent_version_held",
                "value": "v1.0-2026",
                "url": args.api_url.rstrip("/") + "/",
                "sameSite": "Lax",
            }]
        )
        page = context.new_page()
        page.goto(args.frontend_url, wait_until="domcontentloaded", timeout=90000)
        page.locator("#username").wait_for(state="visible", timeout=60000)
        page.locator("#username").fill(credentials["username"])
        page.locator("#password").fill(credentials["password"])
        page.locator("form:has(#username) button[type='submit']").click()

        try:
            page.get_by_role("heading", name=re.compile("Wellness Overview")).wait_for(
                state="visible",
                timeout=60000,
            )
        except PlaywrightTimeoutError as exc:
            body = page.locator("body").inner_text(timeout=10000)
            raise RuntimeError(
                "Manager login did not reach the dashboard. Visible page text: "
                + body[:1200]
            ) from exc

        # Capture the manager's own seeded developer-profile summary first.
        save(page, output_dir / "mindspace-manager-home.png")

        # Capture only the manager's own assessment record. This fixture is
        # synthetic and explicitly watermarked; no subordinate assessment
        # records are created or exposed to the manager.
        assessment_view = page.get_by_role("button", name=re.compile("Assessment"))
        if assessment_view.count() == 0:
            page.locator("aside button").first.click()
            assessment_view.wait_for(state="visible", timeout=10000)
        assessment_view.click()
        page.get_by_role("heading", name="Psychometric Assessment").wait_for(
            state="visible", timeout=30000
        )
        try:
            page.get_by_role("heading", name="Clinical Assessment Report").wait_for(
                state="visible", timeout=30000
            )
            page.get_by_text("Illustrative", exact=True).first.wait_for(
                state="visible", timeout=15000
            )
        except PlaywrightTimeoutError as exc:
            visible = page.locator("#psych-tab-content").inner_text(timeout=10000)
            api_state = page.evaluate(
                """async () => {
                  const base = typeof API_BASE === "undefined" ? "" : API_BASE;
                  const token = localStorage.getItem("access_token");
                  const headers = token ? { Authorization: "Bearer " + token } : {};
                  const [current, history] = await Promise.all([
                    fetch(base + "/UserPsycoProcessedData/", { headers }).then(async r => ({ status: r.status, body: await r.text() })),
                    fetch(base + "/UserPsycoProcessedDataHistory/", { headers }).then(async r => ({ status: r.status, body: await r.text() }))
                  ]);
                  return {
                    current_status: current.status,
                    current_body: current.body.slice(0, 1200),
                    history_status: history.status,
                    history_body: history.body.slice(0, 800)
                  };
                }"""
            )
            raise RuntimeError(
                "Manager assessment did not render. Visible section: "
                + visible[:1200]
                + " | API: "
                + json.dumps(api_state)[:2600]
            ) from exc
        save(page, output_dir / "mindspace-manager-assessment.png")

        # Show the manager's synthetic history view as a separate screenshot.
        page.get_by_role("button", name="Historical Trends").click()
        page.wait_for_function(
            "document.querySelectorAll('#psych-tab-content canvas').length > 0",
            timeout=30000,
        )
        save(page, output_dir / "mindspace-manager-assessment-history.png")

        # Expand the app navigation so the team path is clearly visible.
        team_view = page.get_by_role("button", name=re.compile("Team View"))
        if team_view.count() == 0:
            page.locator("aside button").first.click()
            team_view.wait_for(state="visible", timeout=10000)
        team_view.click()

        page.get_by_role("heading", name=re.compile("Team Health Overview")).wait_for(
            state="visible",
            timeout=30000,
        )
        page.get_by_text("Sanjay Reddy", exact=False).wait_for(
            state="visible",
            timeout=15000,
        )
        page.get_by_text("Pooja Desai", exact=False).wait_for(
            state="visible",
            timeout=15000,
        )
        save(
            page,
            output_dir / "mindspace-manager-team-overview.png",
        )

        # Direct report 1: the aggregate Microservices team snapshot.
        page.locator("button").filter(has_text="Sanjay Reddy").first.click()
        page.get_by_role("heading", name=re.compile("Sanjay Reddy")).wait_for(
            state="visible",
            timeout=30000,
        )
        page.get_by_role("heading", name="Challenges").wait_for(
            state="visible",
            timeout=15000,
        )
        save(
            page,
            output_dir / "mindspace-sanjay-team.png",
        )

        # Return to the manager roster and open direct report 2.
        page.get_by_role("button", name=re.compile("Back to Team")).click()
        page.get_by_role("heading", name=re.compile("Team Health Overview")).wait_for(
            state="visible",
            timeout=30000,
        )
        page.locator("button").filter(has_text="Pooja Desai").first.click()
        page.get_by_role("heading", name=re.compile("Pooja Desai")).wait_for(
            state="visible",
            timeout=30000,
        )
        page.get_by_role("heading", name="Challenges").wait_for(
            state="visible",
            timeout=15000,
        )
        save(
            page,
            output_dir / "mindspace-pooja-team.png",
        )

        browser.close()

    expected = [
        "mindspace-manager-home.png",
        "mindspace-manager-assessment.png",
        "mindspace-manager-assessment-history.png",
        "mindspace-manager-team-overview.png",
        "mindspace-sanjay-team.png",
        "mindspace-pooja-team.png",
    ]
    for name in expected:
        target = output_dir / name
        if not target.exists() or target.stat().st_size < 20000:
            raise RuntimeError(f"Expected screenshot was not produced: {target}")
        print(f"Captured {name} ({target.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
