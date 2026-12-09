# Security Policy

MindSpace may process highly sensitive workplace and wellbeing information. Reports involving authentication, authorization, cross-user data access, session exposure, prompt leakage, unsafe provider egress, insecure deployment defaults, or dependency vulnerabilities should be treated as sensitive.

## Reporting

Do not include real employee data, health information, access tokens, API keys, or exploit details in a public issue.

Use GitHub **Private vulnerability reporting / Security Advisories** when enabled. If it is not enabled, contact the maintainer through the GitHub profile and request a private reporting channel before sending technical details.

Please include the affected commit, environment, impact, reproduction steps using synthetic data, and a suggested mitigation when possible.

## Sensitive-data handling

- Use only synthetic data in development, tests, and issue attachments.
- Do not expose the unauthenticated AI service beyond the intended local boundary.
- Keep Django secrets, database credentials, and LLM provider keys outside version control.
- Do not treat team-level aggregates as anonymous without a re-identification assessment.
- Do not rely on the application for clinical assessment, treatment, or emergency response.

## Deployment status

The repository README documents known development-only settings and an unauthenticated AI-service boundary. This policy does not mean those risks are resolved. Review and fix the documented blockers before exposing the application or processing real personal data.

## Supported versions

The default branch is the active development line. No formal release-support or response-time SLA is currently published.