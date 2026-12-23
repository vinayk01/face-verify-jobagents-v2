import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


from . import llm, pipeline, knowledge
from .config import settings
from .db import Base, engine, get_db
from .job_agent import models as _job_models  # noqa: F401  (registers the job tables)
from .job_agent.router import router as job_router
from .job_agent.scheduler import start_scheduler
from .models import (
    AuditEvent,
    ChatConversation,
    ChatMessage,
    UsedChallenge,
    User,
    now,
)
from .security import (
    DUMMY_HASH,
    current_user,
    decrypt_template,
    encrypt_template,
    hash_password,
    make_token,
    read_token,
    require_face_token,
    verified_user,
    verify_password,
)

CONSENT_VERSION = "2026-12"
FALLBACK = "password_login"


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    pipeline.preload()
    scheduler = start_scheduler() if settings.job_agent_enabled else None
    try:
        yield
    finally:
        if scheduler:
            scheduler.shutdown(wait=False)


app = FastAPI(title="FaceGuard AI", lifespan=lifespan)
app.include_router(job_router)
app.include_router(knowledge.router)

# --------------------------------------------------
# Helpers
# --------------------------------------------------

def client_ip(request: Request):
    return request.client.host if request.client else None


def audit(db: Session, request: Request, user_id, event, outcome, reason=None):
    db.add(AuditEvent(
        user_id=user_id, event=event, outcome=outcome, reason=reason, ip=client_ip(request),
    ))
    db.commit()


def fail(reason: str, status: int = 200):
    return JSONResponse(
        {"ok": False, "reason": reason, "fallback": FALLBACK}, status_code=status,
    )


def _failure_count(db: Session, user_id: int, event: str, ip: str | None = None) -> int:
    """Failures in the lockout window. Lockout notices themselves are not counted,
    so a lockout always ends lockout_minutes after the last real failure."""
    since = datetime.now(timezone.utc) - timedelta(minutes=settings.lockout_minutes)
    stmt = (
        select(func.count()).select_from(AuditEvent)
        .where(
            AuditEvent.user_id == user_id,
            AuditEvent.event == event,
            AuditEvent.outcome == "failure",
            AuditEvent.created_at > since,
            or_(AuditEvent.reason.is_(None), AuditEvent.reason != "locked_out"),
        )
    )
    if ip is not None:
        stmt = stmt.where(AuditEvent.ip == ip)
    return db.scalar(stmt) or 0


# One-frame face login: simple per-(ip, email) cool-down, pruned so it cannot grow forever.
_face_login_last = {}
FACE_LOGIN_COOLDOWN_SECONDS = 2.0


def face_login_rate_limited(request: Request, email: str) -> bool:
    t = time.monotonic()
    if len(_face_login_last) > 2000:
        for k in [k for k, v in _face_login_last.items() if t - v > 60]:
            del _face_login_last[k]
    key = (client_ip(request) or "unknown", email.strip().lower())
    if t - _face_login_last.get(key, 0.0) < FACE_LOGIN_COOLDOWN_SECONDS:
        return True
    _face_login_last[key] = t
    return False


# --------------------------------------------------
# Authentication
# --------------------------------------------------

class Credentials(BaseModel):
    email: EmailStr
    password: str


@app.post("/auth/register")
def register(body: Credentials, db: Session = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")

    users = db.scalar(select(func.count()).select_from(User)) or 0
    if users > 0 and not settings.allow_registration:
        raise HTTPException(403, "Registration is closed. Set ALLOW_REGISTRATION=true to add another account.")

    db.add(User(email=body.email.lower(), password_hash=hash_password(body.password)))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email already registered.")
    return {"ok": True}


@app.post("/auth/login")
def login(body: Credentials, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    ip = client_ip(request)

    if user and _failure_count(db, user.id, "login", ip) >= settings.max_failed_attempts:
        audit(db, request, user.id, "login", "failure", "locked_out")
        raise HTTPException(429, f"Too many failed logins. Try again in {settings.lockout_minutes} minutes.")

    ok = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if not user or not ok:
        audit(db, request, user.id if user else None, "login", "failure", "bad_credentials")
        raise HTTPException(401, "Wrong email or password.")

    audit(db, request, user.id, "login", "success")
    return {"token": make_token(user.id, "session", 3600)}


@app.get("/me")
def me(user: User = Depends(current_user)):
    return {"email": user.email, "enrolled": user.face_template is not None}


# --------------------------------------------------
# Face challenge / enrollment / verification
# --------------------------------------------------

@app.post("/face/challenge")
def challenge(mode: str, user: User = Depends(current_user)):
    if mode not in ("enroll", "verify"):
        raise HTTPException(400, "bad_mode")
    token = make_token(
        user.id, "face_challenge", settings.challenge_ttl_seconds,
        mode=mode, action=secrets.choice(["left", "right"]), nonce=secrets.token_hex(16),
    )
    data = read_token(token, "face_challenge")
    return {"challenge": token, "action": data["action"], "expires_in": settings.challenge_ttl_seconds}


def consume_challenge(db: Session, user: User, token: str, mode: str) -> str:
    data = read_token(token, "face_challenge")
    if data["sub"] != str(user.id) or data["mode"] != mode:
        raise HTTPException(401, "challenge_mismatch")

    # nonces older than a day can never be replayed (the token itself expires in minutes)
    db.execute(delete(UsedChallenge).where(UsedChallenge.used_at < now() - timedelta(days=1)))
    db.add(UsedChallenge(nonce=data["nonce"]))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(401, "challenge_already_used")
    return data["action"]


@app.post("/face/enroll")
def enroll(
    request: Request,
    challenge: str = Form(...),
    consent: bool = Form(...),
    neutral: UploadFile = File(...),
    turned: UploadFile = File(...),
    x_face_token: str | None = Header(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not consent:
        raise HTTPException(400, "consent_required")
    # Replacing an existing face needs a fresh face check, otherwise a stolen password
    # would be enough to swap in someone else's face.
    if user.face_template is not None:
        require_face_token(user, x_face_token)

    action = consume_challenge(db, user, challenge, "enroll")
    try:
        embedding = pipeline.process(neutral.file.read(), turned.file.read(), action)
    except pipeline.PipelineError as e:
        audit(db, request, user.id, "enroll", "failure", e.code)
        return fail(e.code)

    user.face_template = encrypt_template(embedding)
    user.consent_at = now()
    user.consent_version = CONSENT_VERSION
    db.commit()
    audit(db, request, user.id, "enroll", "success")
    return {"ok": True}


@app.post("/face/verify")
def verify(
    request: Request,
    challenge: str = Form(...),
    neutral: UploadFile = File(...),
    turned: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.face_template is None:
        return fail("not_enrolled")

    if _failure_count(db, user.id, "verify") >= settings.max_failed_attempts:
        audit(db, request, user.id, "verify", "failure", "locked_out")
        return fail("locked_out", 429)

    action = consume_challenge(db, user, challenge, "verify")
    try:
        probe = pipeline.process(neutral.file.read(), turned.file.read(), action)
    except pipeline.PipelineError as e:
        audit(db, request, user.id, "verify", "failure", e.code)
        return fail(e.code)

    if pipeline.cosine(probe, decrypt_template(user.face_template)) < settings.match_threshold:
        audit(db, request, user.id, "verify", "failure", "no_match")
        return fail("no_match")

    audit(db, request, user.id, "verify", "success")
    return {
        "ok": True,
        "verified_token": make_token(user.id, "face_verified", settings.face_token_ttl_seconds),
    }


# Reasons that only mean "the camera frame was not usable": not counted as a failed attempt.
SOFT_FACE_CODES = {
    "no_face", "no_suitable_face", "face_too_small", "blurry",
    "bad_lighting", "low_confidence", "face_not_frontal",
}


@app.post("/auth/face/login")
def face_login(
    request: Request,
    email: str = Form(...),
    image: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if not settings.face_login_enabled:
        return fail("face_login_disabled", 403)
    if face_login_rate_limited(request, email):
        return fail("scan_too_soon", 429)

    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not user or user.face_template is None:
        audit(db, request, user.id if user else None, "face_login", "failure", "authentication_failed")
        return fail("face_login_failed", 401)

    if _failure_count(db, user.id, "face_login") >= settings.max_failed_face_logins:
        audit(db, request, user.id, "face_login", "failure", "locked_out")
        return fail("locked_out", 429)

    try:
        pipeline.process_login(image.file.read(), decrypt_template(user.face_template))
    except pipeline.PipelineError as e:
        if e.code in SOFT_FACE_CODES:
            return fail(e.code)
        audit(db, request, user.id, "face_login", "failure", e.code)  # includes face_login_failed
        return fail(e.code, 401 if e.code == "face_login_failed" else 400)

    audit(db, request, user.id, "face_login", "success")
    return {
        "ok": True,
        "token": make_token(user.id, "session", 3600),
        "verified_token": make_token(user.id, "face_verified", settings.face_token_ttl_seconds),
    }


@app.delete("/face")
def delete_face(
    request: Request,
    x_face_token: str | None = Header(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.face_template is not None:
        require_face_token(user, x_face_token)
    user.face_template = None
    user.consent_at = None
    user.consent_version = None
    db.commit()
    audit(db, request, user.id, "delete", "success")
    return {"ok": True}


@app.get("/secure/hello")
def secure_hello(user: User = Depends(verified_user)):
    return {"message": f"Welcome, {user.email}", "face_verified": True}


# --------------------------------------------------
# AI assistant (dashboard chat). Needs password session + face check.
# --------------------------------------------------

class AssistantQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    conversation_id: int | None = None


@app.get("/assistant/conversations")
def list_conversations(user: User = Depends(verified_user), db: Session = Depends(get_db)):
    conversations = db.scalars(
        select(ChatConversation)
        .where(ChatConversation.user_id == user.id)
        .order_by(ChatConversation.updated_at.desc())
    ).all()
    return {"conversations": [
        {"id": c.id, "title": c.title,
         "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat()}
        for c in conversations
    ]}


@app.get("/assistant/conversations/{conversation_id}")
def get_conversation(conversation_id: int, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    conversation = db.scalar(select(ChatConversation).where(
        ChatConversation.id == conversation_id, ChatConversation.user_id == user.id,
    ))
    if not conversation:
        raise HTTPException(404, "Conversation not found.")
    messages = db.scalars(
        select(ChatMessage).where(ChatMessage.conversation_id == conversation.id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
    ).all()
    return {
        "conversation": {"id": conversation.id, "title": conversation.title},
        "messages": [
            {"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at.isoformat()}
            for m in messages
        ],
    }


@app.post("/assistant/ask")
def ask_assistant(body: AssistantQuestion, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    question = body.question.strip()
    if not question:
        raise HTTPException(400, "Question cannot be empty.")

    if body.conversation_id is not None:
        conversation = db.scalar(select(ChatConversation).where(
            ChatConversation.id == body.conversation_id, ChatConversation.user_id == user.id,
        ))
        if not conversation:
            raise HTTPException(404, "Conversation not found.")
    else:
        conversation = ChatConversation(user_id=user.id, title=question[:60])
        db.add(conversation)
        db.flush()

    previous = db.scalars(
        select(ChatMessage).where(ChatMessage.conversation_id == conversation.id)
        .order_by(ChatMessage.id.desc()).limit(10)
    ).all()
    previous.reverse()
    messages = [{"role": m.role, "content": m.content} for m in previous]
    messages.append({"role": "user", "content": question})

    try:
        answer = llm.chat_text(
            messages,
            model=settings.ollama_chat_model or settings.ollama_model,
            options={"num_predict": 300, "num_ctx": 2048},
        )
    except llm.LLMError as error:
        db.rollback()
        raise HTTPException(502, "The language model is unavailable or returned an invalid response.") from error

    try:
        db.add(ChatMessage(conversation_id=conversation.id, role="user", content=question))
        db.add(ChatMessage(conversation_id=conversation.id, role="assistant", content=answer))
        conversation.updated_at = now()
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(500, "Unable to save the conversation.")

    return {"conversation_id": conversation.id, "answer": answer}
