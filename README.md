# MindSpace — AI-Assisted Workplace Wellbeing Prototype

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[![CI](https://github.com/devansh1012007/Debugging_humans-AI-corporate-therapist/actions/workflows/tests.yml/badge.svg)](https://github.com/devansh1012007/Debugging_humans-AI-corporate-therapist/actions/workflows/tests.yml)
[![Release workflow](https://github.com/devansh1012007/Debugging_humans-AI-corporate-therapist/actions/workflows/.github/workflows/docker-publish.yml/badge.svg)](https://github.com/devansh1012007/Debugging_humans-AI-corporate-therapist/actions/workflows/.github/workflows/docker-publish.yml)

MindSpace is an experimental web application exploring AI-assisted workplace wellbeing support. It combines a Django application, a separate FastAPI-based AI service, PostgreSQL persistence, and a browser interface for conversations and wellbeing-oriented dashboards.

This repository is a **prototype**, not a clinical product or a production-ready employee monitoring system.

## Manager workspace preview

These screenshots are captured from the locally running app while signed in as the synthetic engineering manager **Arjun Singh**. **Every name and record is fictional CI demo data.** The assessment report and trend history belong only to this demo manager account. Direct-report views contain team-level aggregates only; no subordinate assessment records or chat transcripts are seeded or displayed.

### Manager dashboard

![MindSpace manager dashboard with synthetic developer data](docs/screenshots/mindspace-manager-home.png)

### Manager assessment report

![Synthetic manager assessment report](docs/screenshots/mindspace-manager-assessment.png)

This is a deliberately synthetic fixture for demonstrating the personal assessment UI. It is not a diagnosis, validated screening result, or clinical recommendation. The assessment belongs only to the demo manager account; subordinate assessment records are not seeded or shown.

### Assessment history

![Synthetic assessment history and trend charts](docs/screenshots/mindspace-manager-assessment-history.png)

### Team overview and direct reports

![Manager team overview and direct-report roster](docs/screenshots/mindspace-manager-team-overview.png)

### Direct report — Microservices

![Aggregated Microservices team view](docs/screenshots/mindspace-sanjay-team.png)

### Direct report — API Gateway

![Aggregated API Gateway team view](docs/screenshots/mindspace-pooja-team.png)

## Product intent

The project explores three workflow areas:

- **Individual support conversations:** a user-facing chat interface with configurable conversation modes and session history.
- **Wellbeing signals:** personal summaries and dashboard views based on application data.
- **Organizational views:** aggregate team-level indicators intended to help explore patterns in workplace wellbeing.

The code also includes an escalation-oriented workflow. That mechanism should be treated as an experimental flag, not as a validated crisis detector or a substitute for a trained professional.

## Architecture

```mermaid
flowchart LR
    B["Browser UI"] --> DJ["Django REST application"]
    DJ --> DB[("PostgreSQL")]
    DJ --> AI["FastAPI AI service"]
    AI --> LLM["Ollama / OpenRouter"]
    AI --> RAG["Optional FAISS retrieval"]
    DJ --> DASH["Personal and team dashboards"]
```

| Component | Role |
|---|---|
| `frontend/` | Browser interface built with HTML, Tailwind CSS, and JavaScript |
| `backend_AI_Corporate_therapist/` and `app_1/` | Django REST application, authentication, user/session data, and application workflows |
| `AI+RAG/` | FastAPI AI service and optional retrieval pipeline |
| `llm_providers.py` | Provider abstraction for local Ollama and OpenRouter |
| `docker-compose.yml` | Local PostgreSQL, Django, and AI-service containers |

## Run the local stack

The Compose configuration starts PostgreSQL, the Django application, and the AI service:

```bash
docker compose up -d --build
docker compose ps
```

The default Compose configuration binds PostgreSQL and the unauthenticated AI-service port to host loopback. The local LLM runtime is expected to be available to the containers through the configured host address. Configure provider credentials and model settings through environment variables; never commit API keys or production secrets. For manual Django startup, point the database variables at a reachable PostgreSQL instance (for example, `DB_HOST=127.0.0.1` and `DB_PORT=5432`) and set the database name, user, and password explicitly.

For manual setup, install the dependency sets documented in the repository:

```bash
pip install -r requirements-django.txt
pip install -r "AI+RAG/requirements-test.txt"

export DB_NAME=django_db DB_USER=django_user DB_PASSWORD=django_pass
export DB_HOST=127.0.0.1 DB_PORT=5432
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

The AI service can be started separately from the repository root:

```bash
uvicorn ai_server:app --app-dir "AI+RAG" --host 127.0.0.1 --port 8001
```

Open the frontend locally and configure its API base URL to the Django address used by your environment. The current frontend contains a hard-coded development tunnel URL; it must be replaced with a local or environment-specific endpoint before use.

## LLM and retrieval configuration

- `LLM_PROVIDER=ollama` selects the local Ollama runtime by default.
- `LLM_PROVIDER=openrouter` selects the OpenRouter provider and requires an API key.
- `RAG_ENABLED=false` bypasses FAISS retrieval and allows the AI service to run without the retrieval assets.
- Provider/model settings and service timeouts are controlled through environment variables. See the configuration table and examples in the previous project documentation and inspect the current Compose file before starting services.

## Tests

```bash
# Django application tests (requires a reachable PostgreSQL database).
python manage.py test app_1

# AI service tests.
python -m unittest discover -s "AI+RAG/tests" -t "AI+RAG"
```

The Django and AI-service suites are separate because they have different runtime dependencies.

## Safety, privacy, and deployment status

This software must not be presented or used as a therapist, diagnostic system, medical device, employee-performance evaluator, or emergency-response service.

- It does not provide diagnosis, treatment, or professional mental-health care.
- Do not use it to make employment, promotion, disciplinary, or other consequential decisions.
- Do not enter real employee case histories, health details, or other sensitive personal information into an unreviewed deployment.
- Do not rely on the escalation workflow to detect or manage crises; a human support process must exist independently.
- Organizational summaries should not be called anonymous unless the implementation and re-identification risks have been independently assessed.

**Deployment blocker:** the current repository snapshot includes development-only Django settings, including `DEBUG = True` and a wildcard `ALLOWED_HOSTS` entry, and the AI service is unauthenticated. The frontend also contains a hard-coded tunnel URL. These must be addressed and independently reviewed before any public or sensitive-data deployment. The local Compose bindings do not make the application production-safe.

## Project governance

- [Contributing guidelines](CONTRIBUTING.md)
- [Security policy and private vulnerability reporting](SECURITY.md)

## License

This project is licensed under the **MIT License**. You may use, modify, distribute, and sublicense the project in accordance with the terms in [`LICENSE`](LICENSE).

Third-party dependencies, model weights, datasets, and other bundled assets may be governed by separate licenses. See their respective notices and terms.

## Repository metadata, releases, and deployment

- [GitHub About description and topic tags](.github/REPOSITORY_METADATA.md)
- [Release process](RELEASE.md) · [Changelog](CHANGELOG.md)
- [Deployment guide](DEPLOYMENT.md)
- [CI workflow](.github/workflows/)
- [Dependency update automation](.github/dependabot.yml)
