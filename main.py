"""AI Science Lab: image-based Physics exploration and conversational tutoring."""
from __future__ import annotations

import base64
import asyncio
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

from google import genai
from google.genai import types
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

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip()
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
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


def extract_output_text(response) -> str | None:
    """Read the text convenience property returned by the Gemini SDK."""
    return getattr(response, "text", None)


def gemini_error(exc: Exception) -> HTTPException:
    """Convert provider failures into safe, useful API errors."""
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    message = str(exc).lower()
    if status == 429 or "resource_exhausted" in message or "quota" in message:
        return HTTPException(status_code=429, detail="The AI service has reached its current usage limit. Please try again later.")
    if status in (401, 403) or "api key" in message or "permission_denied" in message:
        return HTTPException(status_code=503, detail="Google Gemini rejected the server credentials. Check GEMINI_API_KEY and its API access.")
    logger.exception("Gemini API request failed.")
    return HTTPException(status_code=502, detail="Gemini could not complete this request. Check the model setting and try again.")


async def generate_gemini(contents, *, system_instruction: str, response_schema=None, max_output_tokens: int = 1400):
    """Run the synchronous Google Gen AI SDK off the event loop."""
    if gemini_client is None:
        raise HTTPException(status_code=503, detail="The AI service is not configured. Add GEMINI_API_KEY to the server environment.")
    config_args = {
        "system_instruction": system_instruction,
        "max_output_tokens": max_output_tokens,
    }
    if response_schema is not None:
        config_args["response_mime_type"] = "application/json"
        config_args["response_schema"] = response_schema
    config = types.GenerateContentConfig(**config_args)
    try:
        return await asyncio.to_thread(
            gemini_client.models.generate_content,
            model=GEMINI_MODEL,
            contents=contents,
            config=config,
        )
    except Exception as exc:
        raise gemini_error(exc) from exc


def gemini_history(messages):
    """Convert saved chat messages into Gemini user/model content turns."""
    converted = []
    for item in messages:
        role = "model" if item.role == "assistant" else "user"
        if not item.content:
            continue
        converted.append(types.Content(role=role, parts=[types.Part.from_text(text=item.content)]))
    return converted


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
    if not GEMINI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="The AI service is not configured yet. Add GEMINI_API_KEY to the server environment, then restart the service.",
        )


def check_database_configuration(request: Request) -> None:
    if not getattr(request.app.state, "database_ready", False):
        raise HTTPException(
            status_code=503,
            detail="The database is not available. Check the DATABASE_URL setting in your server environment.",
        )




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
        "ai_configured": bool(GEMINI_API_KEY),
        "database_ready": bool(getattr(request.app.state, "database_ready", False)),
        "database_type": "sqlite (local development)" if IS_SQLITE else "postgresql",
        "provider": "Google Gemini",
        "model": GEMINI_MODEL if GEMINI_API_KEY else None,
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

    prompt_parts = [f"Learner level: {learning_level}."]
    if object_hint:
        prompt_parts.append(f"Learner's optional description or question: {object_hint}")
    if image is not None and image.filename:
        raw_bytes = await image.read(MAX_IMAGE_BYTES + 1)
        if len(raw_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="The photo is larger than 5 MB. Please choose a smaller image.")
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="The uploaded image is empty.")
        # Validate and re-encode the image, then pass the bytes directly to Gemini.
        data_url = image_data_url(raw_bytes)
        encoded = data_url.split(",", 1)[1]
        image_bytes = base64.b64decode(encoded)
        parts = [types.Part.from_text(text="\n".join(prompt_parts) + "\nPlease investigate the object shown in the attached image."),
                 types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg")]
    else:
        prompt_parts.append("Please investigate the object described by the learner.")
        parts = [types.Part.from_text(text="\n".join(prompt_parts))]

    response_payload = await generate_gemini(
        [types.Content(role="user", parts=parts)],
        system_instruction=SYSTEM_PROMPT,
        response_schema=InitialAnalysis,
        max_output_tokens=1800,
    )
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
        model_input = gemini_history(context_items)
        model_input.append(types.Content(role="user", parts=[types.Part.from_text(text=body.message.strip())]))
        learning_level = exploration.learning_level

    response_payload = await generate_gemini(
        model_input,
        system_instruction=SYSTEM_PROMPT + f"\n\nThe learner's explanation level is: {learning_level}.",
        max_output_tokens=1400,
    )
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
