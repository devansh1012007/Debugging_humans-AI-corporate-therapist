"""FastAPI service in front of the language model.

The service exposes the endpoints used by the Django project:

* ``POST /chat``                    - non streaming chat completion
* ``POST /chat/stream``             - streaming chat completion
* ``POST /summarizer``              - one line summaries of a conversation
* ``POST /personality_extractor``   - updates a stored personality profile
* ``POST /assessments``             - mental health signal extraction

The model is reached through the shared provider abstraction (``llm_providers``
at the repository root).  That module supports the local Ollama runtime
(default) and OpenRouter, selected with ``LLM_PROVIDER``.

Retrieval augmented generation is optional.  With ``RAG_ENABLED=false`` the
FAISS store, the embedding model and the reranker are never loaded and the
prompt is built without a "Relevant documents" section.
"""

import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

# The provider abstraction lives at the repository root so that the Django
# project and this standalone service share a single implementation.  "AI+RAG"
# is not a valid Python package name, so the repository root is put on the
# import path explicitly.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

import config  # noqa: E402  (the path bootstrap has to run first)
from llm_providers import (  # noqa: E402  (the path bootstrap has to run first)
    SUPPORTED_PROVIDERS,
    LLMProvider,
    ProviderError,
    get_provider,
    get_provider_name,
    parse_json_object,
    resolve_request_provider,
)

from config import *  # noqa: E402,F401,F403  (config is a flat module of constants)

app = FastAPI()

# How many messages of a chunk are summarised at the same time.
SUMMARY_WORKERS = 4

EMOTIONAL_ANCHORS = {
    "neutral": "calm, emotionally balanced, neutral state",
    "analytical": "logical reasoning, problem solving, technical thinking",
    "distressed": "emotionally overwhelmed, anxious, hopeless, distressed",
    "ruminative": "repetitive negative thinking, stuck thoughts, mental fatigue",
    "positive": "hopeful, optimistic, forward looking, emotionally resilient, happy"
}


class RagResources:
    """The optional retrieval stack.

    Every attribute may be ``None``: the service has to stay usable when the
    vector store, the embedding model or the reranker are unavailable.
    """

    def __init__(self, vectorstore=None, embeddings=None, reranker=None):
        self.vectorstore = vectorstore
        self.embeddings = embeddings
        self.reranker = reranker
        self.anchor_embeddings: Dict[str, Any] = {}


rag = RagResources()


# --------------------------------------------------------------------------- #
# Retrieval
# --------------------------------------------------------------------------- #
def load_rag_resources() -> RagResources:
    """Load the FAISS store, the embedding model and the reranker.

    The heavy dependencies are imported lazily and defensively: the service has
    to stay usable when the vector store, the embedding model or the reranker
    are unavailable.
    """
    if not os.path.exists(config.VECTOR_DB_PATH):
        print(f"[rag] vector store {config.VECTOR_DB_PATH!r} not found - retrieval disabled")
        return RagResources()

    try:
        from langchain_community.vectorstores import FAISS
        from langchain_huggingface import HuggingFaceEmbeddings
    except ImportError as exc:
        print(f"[rag] retrieval dependencies are not installed ({exc}) - retrieval disabled")
        return RagResources()

    try:
        print(f"[rag] loading vector store from {config.VECTOR_DB_PATH!r}")
        embeddings = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
        vectorstore = FAISS.load_local(
            config.VECTOR_DB_PATH, embeddings, allow_dangerous_deserialization=True
        )
        reranker = CrossEncoderReranker()
    except ImportError as exc:
        # The reranker and the embedding model import their dependencies
        # themselves, so a missing package shows up here.
        print(f"[rag] retrieval dependencies are not installed ({exc}) - retrieval disabled")
        return RagResources()

    return RagResources(vectorstore=vectorstore, embeddings=embeddings, reranker=reranker)


def mmr_with_min_similarity(
    query: str,
    vectorstore,
    embeddings,
    *,
    top_k: int = 6,
    fetch_k: int = 24,
    min_similarity: float = 0.45,
    lambda_mult: float = 0.7,
):
    """Retrieve documents with maximal marginal relevance and a similarity floor."""
    import numpy as np
    from sklearn.metrics.pairwise import cosine_similarity

    q_vec = np.array(embeddings.embed_query(query))
    q_vec = q_vec / np.linalg.norm(q_vec)

    results = vectorstore.similarity_search_with_score_by_vector(
        q_vec.tolist(),
        k=fetch_k
    )

    if not results:
        return []

    candidates = []
    for doc, distance in results:
        sim = 1.0 - distance
        if sim < min_similarity:
            continue

        if "embedding" not in doc.metadata:
            doc_vec = np.array(embeddings.embed_query(doc.page_content))
            doc_vec = doc_vec / np.linalg.norm(doc_vec)
            doc.metadata["embedding"] = doc_vec

        candidates.append((doc, sim))

    if not candidates:
        return []

    selected_docs = []
    selected_vecs = []

    for _ in range(min(top_k, len(candidates))):
        best_doc = None
        best_vec = None
        best_score = -1e9

        for doc, sim in candidates:
            doc_vec = doc.metadata["embedding"]

            if not selected_vecs:
                score = sim
            else:
                diversity_penalty = max(
                    cosine_similarity(
                        doc_vec.reshape(1, -1),
                        np.vstack(selected_vecs)
                    )[0]
                )
                score = (
                    lambda_mult * sim
                    - (1.0 - lambda_mult) * diversity_penalty
                )

            if score > best_score:
                best_score = score
                best_doc = doc
                best_vec = doc_vec

        if best_doc is None:
            break

        selected_docs.append(best_doc)
        selected_vecs.append(best_vec)

        candidates = [(d, s) for d, s in candidates if d != best_doc]

    return selected_docs


class CrossEncoderReranker:
    """Reranks retrieved documents with a cross encoder."""

    def __init__(self, model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"):
        from sentence_transformers import CrossEncoder

        self.model = CrossEncoder(model_name)

    def rerank(self, query: str, docs: list, top_k: int = 6, min_score: float = 0.0):
        if not docs:
            return []

        pairs = [(query, d.page_content) for d in docs]
        scores = self.model.predict(pairs)

        reranked = []
        for doc, score in zip(docs, scores):
            if score >= min_score:
                doc.metadata["rerank_score"] = float(score)
                reranked.append(doc)

        reranked.sort(
            key=lambda d: d.metadata["rerank_score"],
            reverse=True
        )

        return reranked[:top_k]


def retrieve_context(query: str):
    """Return ``(context, confidence)`` for ``query``.

    The context is an empty string whenever retrieval is disabled or returns
    nothing, and the prompt is then built without a documents section.
    """
    if not config.RAG_ENABLED or rag.vectorstore is None:
        return "", 0.0

    docs = mmr_with_min_similarity(
        query=query,
        vectorstore=rag.vectorstore,
        embeddings=rag.embeddings,
        top_k=TOP_K,
        fetch_k=24,
        min_similarity=0.55,
        lambda_mult=0.7
    )
    docs = rag.reranker.rerank(
        query=query,
        docs=docs,
        top_k=TOP_K,
        min_score=0.15
    )
    for d in docs:
        print(round(d.metadata.get("rerank_score", 0.0), 3), d.page_content[:80])

    confidence = compute_context_confidence(docs)
    if not docs:
        return "", confidence

    context = "<document>" + "</document>\n\n<document>".join(d.page_content for d in docs) + "</document>"
    return context, confidence


def compute_context_confidence(docs: list) -> float:
    """Confidence in the retrieved context, based on how much was retrieved."""
    if not docs:
        return 0.0
    return round(min(1.0, len(docs) / TOP_K), 2)


# --------------------------------------------------------------------------- #
# Temperature
# --------------------------------------------------------------------------- #
def base_temperature_from_confidence(confidence: float) -> float:
    return 0.7 - (0.4 * confidence)


def intent_adjustment(text: str) -> float:
    text = text.lower()

    analytical_triggers = ["why", "how", "explain", "calculate", "derive"]
    emotional_triggers = ["feel", "anxious", "sad", "overwhelmed", "stressed"]

    if any(t in text for t in analytical_triggers):
        return -0.1
    if any(t in text for t in emotional_triggers):
        return +0.1

    return 0.0


def model_adjustment(role: str) -> float:
    if role == ROLE_THERAPY:
        return +0.05
    return 0.0


def emotional_temperature_boost(text: str) -> float:
    if not text or len(text) < 5:
        return 0.0

    boost = 0.0
    text_lower = text.lower()
    sentences = re.split(r'[.!?]+', text)
    sentences = [s.strip() for s in sentences if s.strip()]

    if sentences:
        avg_sentence_len = sum(len(s.split()) for s in sentences) / len(sentences)
        if avg_sentence_len < 6:
            boost += 0.05

    words = re.findall(r'\b\w+\b', text_lower)
    if len(words) > 0:
        counts = Counter(words)
        most_common_freq = counts.most_common(1)[0][1]
        repetition_ratio = most_common_freq / len(words)

        if repetition_ratio > 0.15:
            boost += 0.04

    first_person = {"i", "me", "my", "mine", "myself"}
    fp_count = sum(1 for w in words if w in first_person)
    if len(words) > 0 and (fp_count / len(words)) > 0.12:
        boost += 0.03

    unique_ratio = len(set(words)) / max(1, len(words))
    if unique_ratio < 0.45:
        boost += 0.02

    if "..." in text or "!!" in text or text.count("?") >= 3:
        boost += 0.03

    return round(min(boost, 0.15), 2)


def preload_emotional_anchors(embedding_model) -> None:
    global rag
    texts = list(EMOTIONAL_ANCHORS.values())
    vectors = embedding_model.embed_documents(texts)

    for key, vec in zip(EMOTIONAL_ANCHORS.keys(), vectors):
        rag.anchor_embeddings[key] = vec


def cosine_similarity_1d(a, b):
    import numpy as np

    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))


def emotional_geometry_score(message: str, embedding_model) -> dict:
    """Score the message against the emotional anchors.

    Returns an empty mapping when the embedding model is not available, for
    example when retrieval is disabled.
    """
    if not message.strip() or embedding_model is None or not rag.anchor_embeddings:
        return {}

    import numpy as np

    msg_vec = embedding_model.embed_query(message)
    scores = {}

    for name, anchor_vec in rag.anchor_embeddings.items():
        scores[name] = 2*np.arccos(cosine_similarity_1d(msg_vec, anchor_vec))/np.pi - 1

    return scores


def geometry_temperature_adjustment(geo_scores: dict) -> float:
    if not geo_scores:
        return 0.0

    distressed = geo_scores.get("distressed", 0)
    ruminative = geo_scores.get("ruminative", 0)
    analytical = geo_scores.get("analytical", 0)

    adjustment = 0.0

    adjustment += max(0, distressed - 0.4) * 0.15
    adjustment += max(0, ruminative - 0.4) * 0.1

    # An analytical message should get a tighter, more focused answer.
    adjustment -= max(0, analytical - 0.4) * 0.5

    return round(adjustment, 2)


def compute_temperature(confidence, message, role, geo_scores):
    temp = base_temperature_from_confidence(confidence)
    temp += intent_adjustment(message)
    temp += model_adjustment(role)
    temp += emotional_temperature_boost(message)
    temp += geometry_temperature_adjustment(geo_scores)

    if role == ROLE_THERAPY:
        upper_cap = TEMP_MAX_THERAPY
    else:
        upper_cap = TEMP_MAX

    return round(max(TEMP_MIN, min(upper_cap, temp)), 2)


# --------------------------------------------------------------------------- #
# Prompting
# --------------------------------------------------------------------------- #
def build_prompt(system_prompt, user_profile, workspace_context, context, conversation, message):
    """Assemble the prompt.

    The "Relevant documents" section is only present when there is a context,
    which is what makes bypassing retrieval behave like a clean prompt.
    """
    sections = [
        "",
        f"System prompt:-{system_prompt}",
        "",
        "User's information:-",
        f"User profile: {user_profile}",
        f"Workspace culture: {workspace_context}",
        "",
    ]

    if context:
        sections += ["Relevant documents:-", context, ""]

    sections += [
        "Past conversation:-",
        str(conversation),
        "",
        "Prompt:-",
        message,
        "",
        "Response:-",
        "",
    ]

    return "\n".join(sections)


def prepare_chat(req: "ChatRequest", provider: LLMProvider) -> Dict[str, Any]:
    """Resolve role, model, context and temperature for a chat request."""
    role = resolve_role(req.model_override)
    model = resolve_model(role, req.model_override, provider=provider.name)

    if role == ROLE_PROBLEM_SOLVER:
        system_prompt = SYSTEM_PROMPT_PROBLEM_SOLVER
    else:
        system_prompt = SYSTEM_PROMPT_THERAPY_AI

    context, confidence = retrieve_context(req.message)
    geo_score = emotional_geometry_score(req.message, rag.embeddings)
    temperature = compute_temperature(confidence, req.message, role, geo_score)

    # A short message without any retrieved context gets a lower temperature.
    if not context and len(req.message.split()) <= 12:
        temperature = round(min(0.6, temperature - 0.1), 2)

    # Every adjustment is clamped again: the caps of the configuration are
    # the contract, not just the starting point.
    upper_cap = TEMP_MAX_THERAPY if role == ROLE_THERAPY else TEMP_MAX
    temperature = round(max(TEMP_MIN, min(upper_cap, temperature)), 2)

    prompt = build_prompt(
        system_prompt=system_prompt,
        user_profile=req.user_profile,
        workspace_context=req.workspace_context,
        context=context,
        conversation=req.conversation,
        message=req.message,
    )

    return {
        "role": role,
        "model": model,
        "system_prompt": system_prompt,
        "context": context,
        "confidence": confidence,
        "geo_score": geo_score,
        "temperature": temperature,
        "prompt": prompt,
    }


def error_stream(message: str) -> Iterator[str]:
    """A stream that only carries an error frame."""
    yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"


def build_provider(requested: Optional[str]) -> LLMProvider:
    """Build the provider for a request.

    A request may only pick the provider itself when the deployment allows it
    (``LLM_PROVIDER_ALLOW_REQUEST_OVERRIDE``); otherwise the configured
    provider is used.
    """
    return get_provider(resolve_request_provider(requested))


def json_endpoint_provider() -> LLMProvider:
    """Build the provider for an endpoint that answers with JSON.

    A provider that cannot be built (a missing API key for example) is a
    configuration problem, not a bad request, so the endpoint answers with
    "503 service unavailable" instead of an internal server error.
    """
    try:
        return build_provider(None)
    except ProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# --------------------------------------------------------------------------- #
# Streaming
# --------------------------------------------------------------------------- #
def sse_stream_generator(provider: LLMProvider, model: str, prompt: str, temperature: float, metadata: dict) -> Iterator[str]:
    """Yield the stream frames consumed by the Django client.

    Frame types are ``meta`` (once, first), ``token`` (zero or more) and
    finally ``done`` or ``error``.
    """
    buffer: List[str] = []
    last_flush = time.time()

    yield f"data: {json.dumps({'type': 'meta', 'data': metadata})}\n\n"

    try:
        for token in provider.stream(model=model, prompt=prompt, temperature=temperature):
            buffer.append(token)

            # flush every 100 ms
            if (
                time.time() - last_flush > 0.12
                or token.endswith((".", "?", "!", "\n"))
            ):
                yield f"data: {json.dumps({'type': 'token', 'data': ''.join(buffer)})}\n\n"
                buffer.clear()
                last_flush = time.time()

        if buffer:
            yield f"data: {json.dumps({'type': 'token', 'data': ''.join(buffer)})}\n\n"
            buffer.clear()

        yield f"data: {json.dumps({'type': 'done'})}\n\n"
    except GeneratorExit:
        return
    except Exception as exc:
        yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #
class ChatRequest(BaseModel):
    message: str
    conversation: list[dict[str, str]]
    user_profile: str
    workspace_context: str
    model_override: str | None = None
    # Optional per request provider override ("ollama" / "openrouter").  When it
    # is not set the LLM_PROVIDER environment variable decides.
    provider: str | None = None


class SummaryRequest(BaseModel):
    conversation: list[dict[str, str]]


class PersonalityExtracterRequest(BaseModel):
    conversations: list[list[dict[str, str]]]
    existing_personality_profile: dict | None = None


class ExtractionModel(BaseModel):
    # "convos" is the current name, "convo" the legacy alias used by the
    # Django client.  Both are accepted.
    convos: list = []
    convo: list | None = None
    prev_ass: dict | None = None


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@app.on_event("startup")
def startup_event():
    global rag

    provider_name = get_provider_name()
    if provider_name not in SUPPORTED_PROVIDERS:
        raise RuntimeError(
            f"LLM_PROVIDER={provider_name!r} is not supported. "
            f"Use one of: {', '.join(SUPPORTED_PROVIDERS)}"
        )

    # The provider is built once here, so a misconfigured deployment (a
    # missing API key for example) fails at startup instead of answering
    # every request with an error.
    try:
        build_provider(None)
    except ProviderError as exc:
        raise RuntimeError(f"the configured LLM provider is not usable: {exc}") from exc

    if config.RAG_ENABLED:
        rag = load_rag_resources()
        if rag.vectorstore is not None:
            preload_emotional_anchors(rag.embeddings)
    else:
        print("[rag] RAG_ENABLED is false - retrieval is bypassed")


@app.post("/chat")
def chat(req: ChatRequest):
    try:
        provider = build_provider(req.provider)
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    prepared = prepare_chat(req, provider)

    try:
        response_text = provider.complete(
            model=prepared["model"],
            prompt=prepared["prompt"],
            temperature=prepared["temperature"],
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    return {
        "response": response_text,
        "context_confidence": prepared["confidence"],
        "model_used": prepared["model"],
        "temperature_used": prepared["temperature"],
        "prompt": prepared["prompt"],
        "resp": {
            "provider": provider.name,
            "model": prepared["model"],
            "text": response_text,
        },
        "geo_scores": prepared["geo_score"],
    }


@app.post("/chat/stream")
def chat_stream(req: ChatRequest):
    try:
        provider = build_provider(req.provider)
    except ProviderError as exc:
        return StreamingResponse(error_stream(str(exc)), media_type="text/event-stream")

    prepared = prepare_chat(req, provider)

    metadata = {
        "model_used": prepared["model"],
        "temperature_used": prepared["temperature"],
        "context_confidence": prepared["confidence"],
        "geo_scores": prepared["geo_score"],
        "documents": prepared["context"],
        "provider": provider.name,
    }

    return StreamingResponse(
        sse_stream_generator(
            provider=provider,
            model=prepared["model"],
            prompt=prepared["prompt"],
            temperature=prepared["temperature"],
            metadata=metadata,
        ),
        media_type="text/event-stream"
    )


def clean_output(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip("\"'")

    if not text:
        return "EMPTY"

    words = text.split()
    if len(words) > 22:
        text = " ".join(words[:22])

    if not text.endswith("."):
        text += "."

    return text


@app.post("/summarizer")
def summarize_conversation(req: SummaryRequest):
    provider = json_endpoint_provider()
    model = resolve_model(ROLE_SUMMARY, provider=provider.name)

    def summarise_one(msg):
        role = msg.get("role", "user")
        system_prompt = SYSTEM_USER if role == "user" else SYSTEM_ASSISTANT

        try:
            summary = provider.chat(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": msg.get("message", "")},
                ],
                temperature=0.0,
            )
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc))

        return {
            "role": role,
            "message": clean_output(summary),
        }

    # Every message is summarised on its own, so a chunk of fifty messages
    # would need fifty round trips.  They are sent in parallel instead, the
    # order of the answers is the order of the messages.
    messages = list(req.conversation)
    if len(messages) <= 1:
        output = [summarise_one(msg) for msg in messages]
    else:
        with ThreadPoolExecutor(max_workers=SUMMARY_WORKERS) as pool:
            output = list(pool.map(summarise_one, messages))

    return {
        "output": output
    }


@app.post("/personality_extractor")
def personality_extracter(req: PersonalityExtracterRequest):
    provider = json_endpoint_provider()
    model = resolve_model(ROLE_EXTRACTOR, provider=provider.name)

    prompt = json.dumps(
        {
            "existing_personality": req.existing_personality_profile or {},
            "new_conversation": req.conversations
        },
        ensure_ascii=False
    )

    try:
        raw = provider.complete(
            model=model,
            prompt=prompt,
            system=PERSONALITY_EXTRACTER_SYSTEM,
            temperature=0,
            json_mode=True,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    try:
        result = parse_json_object(raw)
    except ProviderError as exc:
        raise ProviderError(f"{provider.name} returned a malformed personality update") from exc

    allowed_keys = {"add", "remove", "change", "no_change"}
    unexpected = sorted(set(result.keys()) - allowed_keys)
    if unexpected:
        # An unexpected key is a mismatch with the prompt, not a reason to
        # throw the whole update away.  It is reported and ignored.
        print(f"[personality] ignored unexpected keys: {unexpected}")

    if result.get("no_change") and (result.get("add") or result.get("remove") or result.get("change")):
        # The model contradicts itself: the update is kept, the "no_change"
        # flag is ignored.
        print("[personality] the model reported no_change together with updates")

    new_personality_profile = dict(req.existing_personality_profile or {})

    for k, v in (result.get("add") or {}).items():
        new_personality_profile[k] = v

    for k, v in (result.get("change") or {}).items():
        new_personality_profile[k] = v

    for k in (result.get("remove") or []):
        new_personality_profile.pop(k, None)

    return {
        "output": new_personality_profile
    }


@app.post("/assessments")
def assesser(req: ExtractionModel):
    provider = json_endpoint_provider()
    model = resolve_model(ROLE_ASSESSMENT, provider=provider.name)

    convos = req.convos or req.convo or []
    prev_ass = req.prev_ass or {}

    prompt = f"""
    Previous assessment values:
    {prev_ass}

    Conversation chunk:
    {convos}

    Update the assessment strictly according to system instructions.
    """

    try:
        raw = provider.complete(
            model=model,
            prompt=prompt,
            system=ASSESSMENT_SYSTEM_PROMPT,
            temperature=0,
            json_mode=True,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    try:
        result = parse_json_object(raw)
    except ProviderError as exc:
        raise ProviderError(f"{provider.name} returned a malformed assessment") from exc

    return {
        "result": result
    }
