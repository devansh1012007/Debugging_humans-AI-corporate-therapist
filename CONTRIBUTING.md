# Contributing to MindSpace

MindSpace is an experimental workplace-wellbeing prototype. Contributions should improve the application without overstating clinical capabilities or weakening privacy and security controls.

## Before making a change

Open an issue before substantial changes to authentication, user data, conversation handling, organizational dashboards, provider integration, or escalation logic. Keep pull requests focused and describe the affected user flow.

## Local checks

Use the test commands documented in the README:

```bash
python manage.py test app_1
python -m unittest discover -s "AI+RAG/tests" -t "AI+RAG"
```

The Django tests require PostgreSQL. The AI-service tests use a separate test suite. Record which commands were run and any missing external services.

## Privacy and safety expectations

- Do not add clinical diagnosis, treatment, or crisis-response claims.
- Do not use the system to make employment, promotion, disciplinary, or other consequential decisions.
- Never include real employee, health, or sensitive personal information in fixtures, screenshots, issues, or pull requests.
- Preserve authentication and authorization checks for user-specific data.
- Do not expose prompts, tokens, provider credentials, or internal service details in API responses or logs.
- Keep provider configuration explicit and avoid silently sending private content to hosted services.
- Treat escalation indicators as experimental; they must not replace independent human support processes.

## Pull requests

Explain the problem, data affected, security/privacy implications, tests run, and any deployment configuration changes. Changes that affect sensitive data handling require a clear threat and privacy analysis.