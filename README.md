AI Corporate Therapist (MindSpace)

The Problem We Are Solving
--------------------------

Workplace Burnout & Stigma: Employees often hesitate to seek traditional therapy due to cost, stigma, or scheduling. We provide immediate, private, first-line AI emotional support.

Systemic Blind Spots: Management frequently misses early signs of team fatigue and communication breakdowns. We provide aggregated, anonymized insights into organizational health.

Crisis Escalation: AI isn't a silver bullet. We actively track user distress and seamlessly flag when a human therapist is required.

Core Features
-------------

Personalized AI Therapy: Real-time, streaming AI chat with different modes (Therapy, Counsellor) tailored to user history.

Psychological Tracking: Dashboards that track emotional balance, personality data, and daily wellness snapshots.

Organizational Insights: Manager-level drill-downs to view team cohesion metrics based on corporate hierarchy (without exposing individual private chats).

Human Intervention Flagging: A built-in system to detect and escalate users who need real human psychiatric help.

Architecture & Tech Stack
-------------------------

Frontend: Plain HTML, CSS (Tailwind), and Vanilla JavaScript (index.html, mindspace_landing.html). No React or npm build required.

Backend: Django Rest Framework running locally, handling secure JWT authentication, user data, and session histories.

Database: PostgreSQL containerized via Docker.

AI Microservice: An external/local FastAPI server utilizing Langchain, HuggingFace, and FAISS for Retrieval-Augmented Generation (RAG). The retrieval is optional, see "Bypassing the retrieval".

LLM Providers: The model is reached through a small provider abstraction (`llm_providers.py`) that supports the local Ollama runtime (default) and OpenRouter. The provider is selected with the `LLM_PROVIDER` environment variable.

Running the whole stack with Docker
-----------------------------------

```
docker compose up -d          # database, Django and the AI service
```

The Django container applies the migrations before it starts, the AI service listens on
`127.0.0.1:8011` (it is unauthenticated, so it is not published to the network) and Django on
`:8010`. The Postgres container is bound to `127.0.0.1:55450` for the same reason.

The ports are read from the `.env` file (`WEB_PORT`, `AI_PORT`, `DB_PORT`).  Several projects
share the same machine, so every project uses its own range - change the three variables in
`.env` if something else already listens on them.

The two images are built from the same file: the `django` target only carries the Django
dependencies, the `ai` target adds the retrieval stack (torch is installed as the CPU build,
the CUDA wheels are not needed).

Localhost Setup Guide
---------------------

1. Install the dependencies
```
pip install -r requirements.txt                # everything
pip install -r requirements-django.txt          # only the Django project
pip install -r "AI+RAG/requirements-test.txt"  # only what the AI service tests need
```

2. Start the Database
Run the provided Docker Compose file to spin up the PostgreSQL database:
```
docker compose up -d db
```

3. Start the AI Server
Navigate to the AI+RAG folder and start the FastAPI microservice on your localhost (typically port 8001):
```
uvicorn ai_server:app --host 0.0.0.0 --port 8001
```

4. Start the Django Backend
Apply migrations and start the Django server on your localhost:
```
python manage.py migrate
python manage.py runserver 0.0.0.0:8000
```

5. Launch the Frontend
Since the frontend is pure HTML/JS, simply open frontend/index.html or frontend/mindspace_landing.html directly in any web browser to start using the application. Point `API_BASE` (frontend/index.html) at `http://localhost:8000`.

Configuration
-------------

All settings are environment variables; they can be put in a `.env` file in the repository root.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | – | required, Django refuses to boot without it |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_HOST` / `DB_PORT` | `postgres` / `postgres` / `mysecreatpassword` / `db` / `5432` | PostgreSQL connection |
| `AI_CHAT_ENDPOINT` … `AI_CHAT_ENDPOINT_5` | – | base URL of the AI service, one per endpoint (chat, problem solver, summariser, personality, assessment) |
| `AI_CHAT_ENDPOINT_6` | – | legacy name for the local model runtime host |
| `AI_SERVICE_TIMEOUT` | `600` | timeout of the Django → AI service calls, in seconds |
| `LLM_PROVIDER` | `ollama` | `ollama` or `openrouter` |
| `OLLAMA_URL` | `http://localhost:11434` | base URL of the local model runtime |
| `OPENROUTER_API_KEY` | – | required when `LLM_PROVIDER=openrouter` |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | OpenRouter API base URL |
| `OPENROUTER_HTTP_REFERER` / `OPENROUTER_TITLE` | – | optional OpenRouter headers |
| `OPENROUTER_THERAPY_MODEL` … `OPENROUTER_ASSESSMENT_MODEL` | `openai/gpt-4o-mini` | model per role |
| `LLM_DASHBOARD_MODEL` | provider specific | model for the nightly dashboard analyses |
| `LLM_TIMEOUT` | `600` | timeout of the model calls, in seconds |
| `LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE` | `false` | let a request pick its own provider (off: the service is unauthenticated) |
| `RAG_ENABLED` | `true` (`false` in compose) | set to `false` to bypass the retrieval entirely |
| `VECTOR_DB_PATH` | `vector_db_final_2` | FAISS store used for the retrieval (the build scripts in `AI+RAG/` write `vector_db` / `vector_db_final`) |

A minimal `.env` for a local run:

```
DJANGO_SECRET_KEY=change-me
DB_NAME=django_db
DB_USER=django_user
DB_PASSWORD=django_pass
DB_HOST=127.0.0.1
DB_PORT=5432
AI_CHAT_ENDPOINT=http://localhost:8001
AI_CHAT_ENDPOINT_2=http://localhost:8001
AI_CHAT_ENDPOINT_3=http://localhost:8001
AI_CHAT_ENDPOINT_4=http://localhost:8001
AI_CHAT_ENDPOINT_5=http://localhost:8001
OLLAMA_URL=http://localhost:11434
```

Bypassing the retrieval
-----------------------

Set `RAG_ENABLED=false` for the AI service: the FAISS store, the embedding model and the
reranker are never loaded, the prompt is built without a "Relevant documents" section and the
service starts without `faiss` or `sentence-transformers` installed. The chat keeps working, it
just answers without the company documents.

Tests
-----

```
pip install -r requirements-django.txt          # Django dependencies
pip install -r "AI+RAG/requirements-test.txt"  # AI service test dependencies

python manage.py test app_1                                  # Django suite, needs a live PostgreSQL
python -m unittest discover -s "AI+RAG/tests" -t "AI+RAG"   # AI service suite, no database needed
```
