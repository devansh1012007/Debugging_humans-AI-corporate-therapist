FROM python:3.13-slim AS django

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
# The scientific stack pulls large wheels, the default pip timeout is too
# short for a cold build.
ENV PIP_DEFAULT_TIMEOUT=120
ENV PIP_RETRIES=10

WORKDIR /code

# psycopg2-binary ships its own libpq, so no compiler is needed here.
COPY requirements-django.txt /code/
RUN pip install --no-cache-dir -r requirements-django.txt

COPY . /code/

EXPOSE 8000

# The Django image: no retrieval stack, no torch.
CMD ["gunicorn", "backend_AI_Corporate_therapist.wsgi:application", "--bind", "0.0.0.0:8000"]


# The AI service image.  It adds the retrieval stack, which is only imported
# when RAG_ENABLED=true.
FROM python:3.13-slim AS ai

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_DEFAULT_TIMEOUT=120
ENV PIP_RETRIES=10

WORKDIR /code

COPY requirements-django.txt /code/
RUN pip install --no-cache-dir -r requirements-django.txt

# The embedding model runs on the CPU, the default torch wheel would pull
# the whole CUDA stack into the image.  The CPU index is not reachable from
# every network, the plain wheel is the fallback.
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir torch --index-url ${TORCH_INDEX_URL} || \
    pip install --no-cache-dir torch

COPY "AI+RAG/requirements.txt" /code/AI+RAG/
RUN pip install --no-cache-dir -r AI+RAG/requirements.txt

COPY . /code/

EXPOSE 8000 8001

CMD ["uvicorn", "ai_server:app", "--app-dir", "AI+RAG", "--host", "0.0.0.0", "--port", "8001"]
