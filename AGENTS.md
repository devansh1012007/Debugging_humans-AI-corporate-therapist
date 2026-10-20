# AGENTS.md

AI Corporate Therapist ("MindSpace"): a Django REST backend + a standalone FastAPI RAG service +
a static HTML frontend. Four processes at runtime: **Django** (:8000), **FastAPI AI server**
(:8001), **Ollama** (:11434), **Postgres** (docker service `db`).

## Layout

- `backend_AI_Corporate_therapist/` — Django project (`settings.py`, `urls.py`); `manage.py` at repo root.
- `app_1/` — the only Django app: `models.py`, `views.py` (DRF viewsets), `serializers.py`,
  `tasks.py` (AI/assessment pipeline), `assessment.py` (the scoring model, free of any DB or AI
  access), `Ai.py` (client for the FastAPI service),
  `problems_AI.py` (dashboard generation), `permissions.py`,
  `management/commands/` (`setup_dev_data*`, `run_scheduler`, `rebuild_drill_down_lists`).
- `AI+RAG/` — separate FastAPI app: `ai_server.py`, `config.py` (models, prompts, retrieval tunables),
  `build_vector_db.py` / `build_vector_db_2.py` (FAISS build scripts), `tests/`.
- `llm_providers.py` — **repo root**: the LLM provider abstraction shared by both sides
  (local Ollama runtime, OpenRouter). Depends only on `requests` + stdlib.
- `frontend/` — `index.html` (app) + `mindspace_landing.html` (marketing). Tailwind via CDN.
  **No build step, no npm, no bundler.**
- `requirements.txt` (everything) → `requirements-django.txt` + `AI+RAG/requirements.txt`;
  `AI+RAG/requirements-test.txt` is the light list the AI service tests need.
- `dockerfile` — two targets: `django` (no retrieval stack) and `ai` (with it, CPU torch).
- `commands.txt` (root and `AI+RAG/`) — informal scratchpad of shell commands, not docs.

## Setup / run

```bash
docker compose up -d db                 # Postgres on :55450, db=django_db user=django_user pass=django_pass
ollama serve                            # local model runtime
cd AI+RAG && uvicorn ai_server:app --host 0.0.0.0 --port 8001
python manage.py migrate && python manage.py runserver 0.0.0.0:8000
# then open frontend/index.html in a browser
```

The ports of the compose stack come from the `.env` file: `DB_PORT` (55450), `WEB_PORT` (8010)
and `AI_PORT` (8011).  Several projects share the machine, so this project uses its own
range; `docker compose down` only touches the containers of this project.

`docker compose up -d` brings up the whole stack (db, web, ai-server); the `web` container
applies the migrations before it starts.  The AI service and Postgres are bound to `127.0.0.1`,
the AI service is unauthenticated.

`frontend/index.html:231` hardcodes `API_BASE` to a trycloudflare tunnel URL — point it at
`http://localhost:8000` for local work.

### LLM providers

`llm_providers.py` is the single place that knows how a model is reached. `LLM_PROVIDER`
selects it: `ollama` (default, the local runtime) or `openrouter`.

| Variable | Used by | Meaning |
| --- | --- | --- |
| `LLM_PROVIDER` | both | `ollama` or `openrouter` |
| `OLLAMA_URL` | both | base URL of the local runtime; `AI_CHAT_ENDPOINT_6` is the legacy fallback |
| `OPENROUTER_API_KEY` | both | required when `LLM_PROVIDER=openrouter` |
| `OPENROUTER_BASE_URL` | both | defaults to `https://openrouter.ai/api/v1` |
| `OPENROUTER_HTTP_REFERER` / `OPENROUTER_TITLE` | both | optional OpenRouter headers |
| `OPENROUTER_THERAPY_MODEL` … `OPENROUTER_ASSESSMENT_MODEL` | AI service | model per role, default `openai/gpt-4o-mini` |
| `LLM_DASHBOARD_MODEL` | Django | model for the nightly dashboard analyses (default depends on the provider) |
| `LLM_TIMEOUT` | both | request timeout in seconds (default 600) |
| `LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE` | AI service | allow a request to pick its own provider (default off) |

The **role** (`therapy`, `problem_solver`, `summary`, `extractor`, `assessment`) decides the system
prompt, the temperature cap and the model that is called; `AI+RAG/config.py` maps a role to a
provider specific model id.

### Bypassing RAG

`RAG_ENABLED=false` (AI service) skips retrieval entirely: the FAISS store, the embedding model
and the reranker are never loaded, the prompt has no "Relevant documents" section, and the service
starts without `faiss`/`sentence-transformers` installed. With RAG off the emotional-geometry
temperature adjustment is skipped as well (it needs the embedding model).

### Environment

`.env` (gitignored) is loaded by `settings.py` via `load_dotenv()` and by `llm_providers.py`:

- `DJANGO_SECRET_KEY` — **required**; there is no default and Django refuses to boot without it.
- `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_HOST` / `DB_PORT` — defaults are `postgres/postgres/
  mysecreatpassword/host=db`; the `db` host only resolves inside docker compose.
- `AI_CHAT_ENDPOINT`, `AI_CHAT_ENDPOINT_2..5` — base URLs of the FastAPI AI server (one per
  endpoint). `AI_CHAT_ENDPOINT_6` is the legacy name for the local model runtime host.
- `AI_SERVICE_TIMEOUT` — timeout of the Django → AI service calls (default 600 s).
- `RAG_ENABLED` / `VECTOR_DB_PATH` — read by the AI service (`AI+RAG/config.py`).

## Tests

```bash
pip install -r requirements-django.txt          # Django dependencies
pip install -r "AI+RAG/requirements-test.txt"  # AI service test dependencies

python manage.py test app_1                              # Django suite (needs a live Postgres)
python -m unittest discover -s "AI+RAG/tests" -t "AI+RAG"   # AI service suite (no database)
```

Both suites run in CI (`.github/workflows/tests.yml`). The AI service tests only need
`fastapi uvicorn pydantic requests httpx python-dotenv` — the retrieval stack is imported
lazily, so the tests run without torch, faiss or sentence-transformers.

## Gotchas that will bite you

1. **The AI service is reached over HTTP, the Django side never calls a model directly.**
   `app_1/Ai.py` talks to `AI+RAG/ai_server.py`; only `app_1/problems_AI.py` (dashboard analyses)
   talks to a model, through `llm_providers.py`.
2. **The assessment endpoint returns a *delta*, not a full snapshot.** `ASSESSMENT_SYSTEM_PROMPT`
   asks for the fields that changed, so `app_1/tasks.py` merges the answer into the stored
   baseline (`merge_assessment`) before scoring it. Feeding the raw answer to `run_assessment()`
   silently produces false clinical flags. Only `Disagree`/`Neutral`/`Agree` are merged in, so a
   malformed answer cannot poison the baseline.
3. **The assessment request accepts two key names.** The Django client sends `convo`, the
   endpoint also accepts `convos` (`AI+RAG/ai_server.py`).
4. **`AI+RAG/config.py` is a flat module imported with `from config import *`.** A name that is
   not defined there is simply missing at runtime; the same pattern once hid a duplicated
   `PERSONALITY_EXTRACTER_SYSTEM` (the second definition won).
5. **Typo'd names are load-bearing** — do not rename without updating migrations, the router
   basenames and the frontend: model `Tharipistneeded` ↔ API path `/TherapistNeeded/`;
   `Ai.therpy_ai_response` / `consiler_ai_responce`; `UserPsycoData` / `UserPsycoProcessedData`.
6. **`get_or_create(owner=..., content=[])` is a lookup, not a default.** Use
   `defaults={'content': []}`; the wrong form raises `UniqueViolation` on the second run of a
   job (one-to-one relations).
7. **`app_1/permissions.py` `IsHierarchicalSuperior` allows self + the whole subtree.** It walks
   the tree level by level, so a manager keeps access to the nodes below them.
8. **Manager facing views may only expose aggregated `TeamData`.** `TeamData` is built from the
   per-user `UserDashboard` summaries; never surface raw `UserChatDB` content to a manager.
9. **Every AI call in `app_1/tasks.py` is wrapped, and every user is processed on its own.**
   The per-user body is guarded (`get_report`, `process_midnight_snapshots`), so one broken user
   cannot abort the job for everybody else. Keep it that way: the loop body itself must never
   raise.
10. **`setup_dev_data_4` is destructive**: it deletes all non-superuser users, org nodes,
   dashboards and psycho data **at import time**, then seeds a fake company hierarchy
   (`rajesh.kumar`, `priya.sharma`, … all with password `password123`). The other variants
   (`setup_dev_data`, `setup_dev_data_2`) do the same. Never run them against data you care about.
11. **The FAISS artefacts are not in the repository**: `AI+RAG/config.py` expects
    `vector_db_final_2`, the build scripts write `vector_db` / `vector_db_final`. A relative
    `VECTOR_DB_PATH` is resolved against the `AI+RAG/` directory, so it is found from every
    working directory. The artefacts are gitignored, do not commit them.
12. **`mid_night()` is not scheduled.** `my_daily_function()` only calls
    `process_midnight_snapshots()`, so the `to_be_summarized` flag that every chat turn sets is
    never cleared and `UserChatSummary` stays empty. The context window of the chat summarises
    the old turns on demand, so the nightly job would only cost model calls. Enabling it means
    also using `UserChatSummary` somewhere.
13. **No lint / typecheck config exists.** Verification is `python manage.py check` plus the two
    test suites above.
14. **The escalation flag has to become a record.** `raise_to_real_therapist` in the assessment
    answer creates a `Tharipistneeded` row for the user, that is where a manager sees it.

## Request flow (worth knowing before editing views)

Chat turn: `POST /ChatData/continue_chat/` → `ChatViewSet.continue_chat`
(`app_1/views.py`) builds a bounded context window: the newest turns (about 2000 estimated
tokens) are kept as they are, everything older is summarised by the AI service (the summary is
flattened into the window, it is not nested) → `Ai.therpy_ai_response` /
`consiler_ai_responce` → FastAPI `/chat/stream` (FAISS retrieval with MMR + minimum-similarity
filter, then a CrossEncoder rerank, then the provider with a dynamically computed temperature) →
tokens are streamed back as plain text and appended to `UserChatDB.content` (JSONField list of
`{role, content, message}`), flagging `to_be_summarized=True`. The stream always ends with a
`done` or an `error` frame, a stream that stops in the middle is an error, not an empty answer.

AI server wire format is SSE-ish: each line is `data: {json}` with
`type` ∈ `meta | token | done | error`. `app_1/Ai.py` strips `"data: "` and re-yields raw text;
a non-SSE body raises `AIServiceError`.

Nightly: `process_midnight_snapshots()` → per-user `UserDashboard` + per-team `TeamData`
(both from the provider, never from raw chats). Every 15 days: `get_report()` → the assessment
and the personality profile. Both jobs work through `app_1/tasks.py`, one user at a time.

## API surface (DRF router paths used by the frontend)

`/login/` `/refresh/` `/register/` `/auth/google/` · `/Chats/` `/ChatData/` `/ChatData/continue_chat/`
`/ChatData/delete_chat/` · `/UserConsent/` `/UserConsent/needs_new_consent/` · `/UserDashboard/`
`/UserDrillDown/` `/UserFeedback/` `/TherapistNeeded/` · `/UserPsycoProcessedData/`
`/UserPsycoProcessedDataHistory/` · `/DashBoardData/<pk>/health_dashboard/` · `/admin/`

## Migrations

Two parallel `0002_*` migrations are merged by `0003_merge_20260207_1155.py`; latest is
`0010_...`. After editing `app_1/models.py`: `python manage.py makemigrations app_1 && python
manage.py migrate`. Migrations were generated with Django 5.2.11 (`requirements-django.txt` pins Django to 5.2.x);
the Docker image is `python:3.12-slim`.

## Git

Work directly on `main` (no PR flow, free-form commit messages). Do not commit `.env`,
`postgres_data/`, `__pycache__/`, or the `AI+RAG/vector_db*` FAISS artifacts.
