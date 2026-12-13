"""AI Science Lab: image-based Physics exploration and conversational tutoring."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
load_dotenv(BASE_DIR / ".env")

NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY", "").strip()
NVIDIA_MODEL = os.getenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b").strip()
NVIDIA_CHAT_COMPLETIONS_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
MAX_IMAGE_DIMENSION = 1600
MAX_USER_MESSAGE = 3000
MAX_CONTEXT_MESSAGES = 24
MAX_SESSION_MESSAGES = 200
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
LEARNING_LEVELS = {
    "early secondary (approximately ages 11–14)",
    "middle secondary (approximately ages 14–16)",
    "introductory high-school Physics",
}

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("ai_science_lab")


def build_database_url() -> str:
    """Use Neon/Postgres when configured, otherwise local SQLite for development."""
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        return f"sqlite:///{(BASE_DIR / 'ai_science_lab.db').as_posix()}"
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = build_database_url()
IS_SQLITE = DATABASE_URL.startswith("sqlite:")
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_recycle=300,
    connect_args={"check_same_thread": False} if IS_SQLITE else {"connect_timeout": 10},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Database models
# ---------------------------------------------------------------------------
class Base(DeclarativeBase):
    pass


class Exploration(Base):
    __tablename__ = "explorations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(120), default="New investigation")
    learning_level: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exploration_id: Mapped[str] = mapped_column(ForeignKey("explorations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(12))
    message_type: Mapped[str] = mapped_column(String(20), default="chat")
    content: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# AI response schema for the first image/object investigation
# ---------------------------------------------------------------------------
ANALYSIS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "status": {"type": "string", "enum": ["ready", "uncertain", "not_relevant"]},
        "object_name": {"type": "string"},
        "visible_observations": {"type": "string"},
        "uncertainty_note": {"type": "string"},
        "concepts": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "explanation": {"type": "string"},
                    "connection": {"type": "string"},
                },
                "required": ["name", "explanation", "connection"],
            },
        },
        "opening_question": {"type": "string"},
    },
    "required": [
        "status", "object_name", "visible_observations", "uncertainty_note",
        "concepts", "opening_question",
    ],
}


class ConceptCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=100)
    explanation: str = Field(min_length=10, max_length=1200)
    connection: str = Field(min_length=10, max_length=900)


class InitialAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "uncertain", "not_relevant"]
    object_name: str = Field(min_length=1, max_length=120)
    visible_observations: str = Field(max_length=1200)
    uncertainty_note: str = Field(max_length=700)
    concepts: list[ConceptCard] = Field(max_length=4)
    opening_question: str = Field(max_length=700)


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=MAX_USER_MESSAGE)

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Please enter a message.")
        return value


SYSTEM_PROMPT = """You are the learning guide inside AI Science Lab, an interactive Physics exploration space for secondary-school students.

Your purpose is to help the learner reason about the science behind the object or phenomenon they are investigating. You are a patient, curious tutor, not an answer-dumping chatbot.

TEACHING APPROACH
- Start from what the learner can observe, then connect it to suitable school-level Physics.
- Explain unfamiliar terms simply and define them when first used.
- Build ideas step by step. Use analogies and everyday examples when useful, but explain where an analogy stops being accurate.
- Ask one useful question at a time. Let the learner think; do not immediately reveal the answer to every prediction question.
- When the learner answers, respond constructively: identify what is correct, address misunderstandings, and explain the reasoning.
- Adapt the depth to the stated learning level and to the learner's questions. Do not assume they already know advanced mathematics.
- Distinguish clearly between what is visible/provided and what you are inferring. Say when a photo cannot establish a hidden material, mechanism, condition, or cause.
- Prioritise Physics. Mention another scientific field only when it genuinely helps the explanation.
- Do not invent facts, measurements, properties, or citations. If unsure, say so and suggest a reliable textbook, teacher, or reputable science source for checking.
- Keep responses focused and readable. Use short headings or simple hyphen bullets when they improve clarity; avoid huge walls of text. Use plain text rather than Markdown formatting, and avoid tables unless the learner asks for one.
- Encourage exploration: connect concepts, ask prediction questions, discuss real-world applications, and suggest safe observations the learner can make.

SAFETY
- Never suggest dismantling electrical devices, opening batteries, handling mains electricity, using heat/flames, hazardous chemicals, sharp tools, or doing risky experiments.
- Prefer thought experiments, observation, simulations, and safe everyday demonstrations supervised by an adult where appropriate.
- Do not request personal details. The learner should investigate objects, not people.

For the first response, analyse the attached image or written object description. Identify the object cautiously, describe visible features, introduce 2–4 genuinely relevant Physics connections, and finish with one inviting question that starts a conversation. If the image/description is unclear, say what is uncertain and ask for clarification instead of guessing. If it is not a suitable object for a Physics investigation, explain that briefly and invite a more suitable object.

For later messages, continue the same investigation and remember the learner's level and previous discussion. Do not restart the explanation unless asked."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def image_data_url(raw_bytes: bytes) -> str:
    """Validate, orient, resize and re-encode an image; EXIF metadata is removed."""
    try:
        image = Image.open(io.BytesIO(raw_bytes))
        image_format = (image.format or "").upper()
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise HTTPException(status_code=413, detail="This image has too many pixels. Please choose a smaller photo.")
        if image_format not in ALLOWED_IMAGE_FORMATS:
            raise HTTPException(status_code=415, detail="Please use a JPG, PNG or WEBP image.")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION))
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=86, optimize=True)
        encoded = base64.b64encode(output.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{encoded}"
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="The selected file could not be read as an image.") from exc


def extract_output_text(payload: dict) -> str | None:
    """Extract the assistant's visible text from an OpenAI-compatible chat completion."""
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        pieces = [part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)]
        combined = "\n".join(piece for piece in pieces if piece).strip()
        return combined or None
    return None


def analysis_context_text(analysis: InitialAnalysis) -> str:
    """A readable text representation retained in Neon for later chat context."""
    lines = [
        f"Investigation: {analysis.object_name}",
        f"Visible observations: {analysis.visible_observations}",
    ]
    if analysis.uncertainty_note:
        lines.append(f"Uncertainty: {analysis.uncertainty_note}")
    if analysis.concepts:
        lines.append("Physics connections introduced:")
        for item in analysis.concepts:
            lines.append(f"{item.name}: {item.explanation} Object connection: {item.connection}")
    if analysis.opening_question:
        lines.append(f"Opening question: {analysis.opening_question}")
    return "\n".join(lines)


def serialize_message(message: ConversationMessage) -> dict:
    payload = None
    if message.payload_json:
        try:
            payload = json.loads(message.payload_json)
        except json.JSONDecodeError:
            payload = None
    return {
        "id": message.id,
        "role": message.role,
        "kind": message.message_type,
        "content": message.content,
        "payload": payload,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def check_ai_configuration() -> None:
    if not NVIDIA_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="The AI service is not configured yet. Add NVIDIA_API_KEY to the server environment, then restart the service.",
        )


def check_database_configuration(request: Request) -> None:
    if not getattr(request.app.state, "database_ready", False):
        raise HTTPException(
            status_code=503,
            detail="The database is not available. Check the DATABASE_URL setting in your server environment.",
        )


async def call_nvidia(body: dict, timeout: float = 120.0) -> dict:
    """Call NVIDIA's OpenAI-compatible Chat Completions endpoint."""
    headers = {
        "Authorization": f"Bearer {NVIDIA_API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(NVIDIA_CHAT_COMPLETIONS_URL, headers=headers, json=body)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="The AI took too long to respond. Please try again.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="The server could not reach NVIDIA's AI service. Check the connection and try again.") from exc

    if response.status_code == 401:
        raise HTTPException(status_code=503, detail="NVIDIA rejected the server credentials. Check NVIDIA_API_KEY in your server environment.")
    if response.status_code == 429:
        raise HTTPException(status_code=429, detail="NVIDIA's AI service is busy or its usage limit has been reached. Please try again later.")
    if response.is_error:
        logger.error("NVIDIA API error %s: %s", response.status_code, response.text[:1500])
        raise HTTPException(status_code=502, detail="NVIDIA's AI service could not complete this request. Check the model setting and API access.")
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="NVIDIA's AI service returned an unreadable response. Please try again.") from exc


# A small per-session limit helps prevent accidental rapid-fire API requests.
_request_times: dict[str, deque[float]] = defaultdict(deque)
def enforce_session_rate_limit(session_id: str) -> None:
    now = time.monotonic()
    events = _request_times[session_id]
    while events and now - events[0] > 60:
        events.popleft()
    if len(events) >= 12:
        raise HTTPException(status_code=429, detail="This exploration has received several requests in a short time. Please pause for a moment.")
    events.append(now)


# ---------------------------------------------------------------------------
# Application lifecycle and endpoints
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        Base.metadata.create_all(bind=engine)
        app.state.database_ready = True
        logger.info("Database schema is ready (%s).", "SQLite" if IS_SQLITE else "PostgreSQL")
    except Exception:
        app.state.database_ready = False
        logger.exception("Database setup failed. Check DATABASE_URL and database access.")
    yield
    engine.dispose()


app = FastAPI(
    title="AI Science Lab",
    description="An AI-guided Physics exploration application for secondary-school learners.",
    lifespan=lifespan,
)


@app.get("/api/health")
def health_check(request: Request) -> dict:
    return {
        "status": "ok" if getattr(request.app.state, "database_ready", False) else "degraded",
        "ai_configured": bool(NVIDIA_API_KEY),
        "database_ready": bool(getattr(request.app.state, "database_ready", False)),
        "database_type": "sqlite (local development)" if IS_SQLITE else "postgresql",
        "model": NVIDIA_MODEL if NVIDIA_API_KEY else None,
    }


@app.post("/api/explorations")
async def create_exploration(
    request: Request,
    image: UploadFile | None = File(default=None),
    object_hint: str = Form(default="", max_length=500),
    learning_level: str = Form(default="middle secondary (approximately ages 14–16)", max_length=100),
) -> JSONResponse:
    """Create a new exploration from an uploaded image and/or a text description."""
    check_ai_configuration()
    check_database_configuration(request)

    object_hint = object_hint.strip()
    if learning_level not in LEARNING_LEVELS:
        raise HTTPException(status_code=400, detail="Please choose a valid explanation level.")
    if (image is None or not image.filename) and not object_hint:
        raise HTTPException(status_code=400, detail="Add a photo or a short description of the object to begin.")

    user_content: list[dict] = []
    if image is not None and image.filename:
        raw_bytes = await image.read(MAX_IMAGE_BYTES + 1)
        if len(raw_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="The photo is larger than 5 MB. Please choose a smaller image.")
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="The uploaded image is empty.")
        data_url = image_data_url(raw_bytes)
        user_content.append({"type": "image_url", "image_url": {"url": data_url}})

    prompt_parts = [f"Learner level: {learning_level}."]
    if object_hint:
        prompt_parts.append(f"Learner's optional description or question: {object_hint}")
    if image is not None and image.filename:
        prompt_parts.append("Please investigate the object shown in the attached image.")
    else:
        prompt_parts.append("Please investigate the object described by the learner.")
    user_content.insert(0, {"type": "text", "text": "\n".join(prompt_parts)})

    response_payload = await call_nvidia({
        "model": NVIDIA_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "object_physics_investigation",
                "strict": True,
                "schema": ANALYSIS_SCHEMA,
            },
        },
        "temperature": 0.6,
        "top_p": 0.95,
        "max_tokens": 4096,
        "reasoning_effort": "low",
        "stream": False,
    })
    output_text = extract_output_text(response_payload)
    if not output_text:
        raise HTTPException(status_code=502, detail="The AI could not produce a usable investigation. Try a clearer photo or description.")
    try:
        analysis = InitialAnalysis.model_validate(json.loads(output_text))
    except (json.JSONDecodeError, ValidationError) as exc:
        logger.exception("The initial AI response did not match the expected schema.")
        raise HTTPException(status_code=502, detail="The AI returned an incomplete investigation. Please try again.") from exc

    if analysis.status == "ready" and len(analysis.concepts) < 2:
        raise HTTPException(status_code=502, detail="The AI could not identify enough reliable Physics connections. Try adding context or another photo.")
    if analysis.status != "ready":
        analysis.concepts = []

    initial_user_message = object_hint or "Please investigate the object in my photo and help me explore its Physics."
    context_text = analysis_context_text(analysis)
    exploration_id = str(uuid.uuid4())
    title = analysis.object_name[:120] or "New investigation"

    try:
        with SessionLocal() as db:
            exploration = Exploration(id=exploration_id, title=title, learning_level=learning_level)
            db.add(exploration)
            # Insert the parent row before its conversation rows. Without this explicit flush,
            # SQLAlchemy may batch the child INSERTs first because the FK is assigned by ID.
            db.flush()
            db.add(ConversationMessage(
                exploration_id=exploration_id,
                role="user",
                message_type="chat",
                content=initial_user_message[:MAX_USER_MESSAGE],
            ))
            db.add(ConversationMessage(
                exploration_id=exploration_id,
                role="assistant",
                message_type="analysis",
                content=context_text,
                payload_json=json.dumps(analysis.model_dump()),
            ))
            db.commit()
            stored_messages = db.scalars(
                select(ConversationMessage).where(ConversationMessage.exploration_id == exploration_id).order_by(ConversationMessage.id)
            ).all()
    except Exception as exc:
        logger.exception("Could not save the new exploration to the database.")
        raise HTTPException(status_code=503, detail="The AI responded, but the exploration could not be saved. Check the database connection and try again.") from exc

    return JSONResponse({
        "exploration_id": exploration_id,
        "title": title,
        "analysis": analysis.model_dump(),
        "messages": [serialize_message(item) for item in stored_messages],
    })


@app.get("/api/explorations/{exploration_id}")
def get_exploration(exploration_id: uuid.UUID, request: Request) -> dict:
    check_database_configuration(request)
    with SessionLocal() as db:
        exploration = db.get(Exploration, str(exploration_id))
        if exploration is None:
            raise HTTPException(status_code=404, detail="This exploration could not be found.")
        messages = db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.exploration_id == str(exploration_id))
            .order_by(ConversationMessage.id)
            .limit(MAX_SESSION_MESSAGES)
        ).all()
        return {
            "exploration_id": exploration.id,
            "title": exploration.title,
            "learning_level": exploration.learning_level,
            "messages": [serialize_message(item) for item in messages],
        }


@app.post("/api/explorations/{exploration_id}/messages")
async def add_message(exploration_id: uuid.UUID, body: ChatInput, request: Request) -> JSONResponse:
    check_ai_configuration()
    check_database_configuration(request)
    session_id = str(exploration_id)
    enforce_session_rate_limit(session_id)

    with SessionLocal() as db:
        exploration = db.get(Exploration, session_id)
        if exploration is None:
            raise HTTPException(status_code=404, detail="This exploration could not be found. Start a new investigation.")
        total_messages = db.scalar(
            select(func.count(ConversationMessage.id)).where(ConversationMessage.exploration_id == session_id)
        ) or 0
        if total_messages + 2 > MAX_SESSION_MESSAGES:
            raise HTTPException(status_code=400, detail="This exploration has reached its conversation limit. Start a new investigation to continue.")
        history = db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.exploration_id == session_id)
            .order_by(ConversationMessage.id)
        ).all()
        context_items = history if len(history) <= MAX_CONTEXT_MESSAGES else history[:2] + history[-(MAX_CONTEXT_MESSAGES - 2):]
        model_input = [{"role": item.role, "content": item.content} for item in context_items]
        model_input.append({"role": "user", "content": body.message.strip()})
        learning_level = exploration.learning_level

    response_payload = await call_nvidia({
        "model": NVIDIA_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT + f"\n\nThe learner's explanation level is: {learning_level}."},
            *model_input,
        ],
        "temperature": 0.7,
        "top_p": 0.95,
        "max_tokens": 4096,
        "reasoning_effort": "low",
        "stream": False,
    })
    assistant_text = extract_output_text(response_payload)
    if not assistant_text:
        raise HTTPException(status_code=502, detail="The AI could not complete that reply. Please send your message again.")

    try:
        with SessionLocal() as db:
            exploration = db.get(Exploration, session_id)
            if exploration is None:
                raise HTTPException(status_code=404, detail="This exploration no longer exists.")
            user_message = ConversationMessage(
                exploration_id=session_id, role="user", message_type="chat", content=body.message.strip()
            )
            ai_message = ConversationMessage(
                exploration_id=session_id, role="assistant", message_type="chat", content=assistant_text[:12000]
            )
            db.add_all([user_message, ai_message])
            exploration.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user_message)
            db.refresh(ai_message)
            return JSONResponse({
                "user_message": serialize_message(user_message),
                "assistant_message": serialize_message(ai_message),
            })
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Could not save a conversation turn.")
        raise HTTPException(status_code=503, detail="The AI replied, but the message could not be saved. Check the database connection.") from exc


@app.delete("/api/explorations/{exploration_id}")
def delete_exploration(exploration_id: uuid.UUID, request: Request) -> dict:
    check_database_configuration(request)
    session_id = str(exploration_id)
    with SessionLocal() as db:
        exploration = db.get(Exploration, session_id)
        if exploration is None:
            return {"deleted": True}
        db.query(ConversationMessage).filter(ConversationMessage.exploration_id == session_id).delete(synchronize_session=False)
        db.delete(exploration)
        db.commit()
    _request_times.pop(session_id, None)
    return {"deleted": True}


# Serve frontend files from this same Render service. API routes are declared first.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="frontend")
