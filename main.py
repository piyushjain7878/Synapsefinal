import os
import json
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Dict, Optional
import uuid
from datetime import datetime

load_dotenv(override=True)

import auth
import database
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from fastapi.responses import JSONResponse
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("synapse.main")

# Error monitoring — activates only when SENTRY_DSN is set and sentry-sdk is
# installed, so it's a no-op in dev and never a hard dependency.
_sentry_dsn = os.getenv("SENTRY_DSN")
if _sentry_dsn:
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=_sentry_dsn, traces_sample_rate=0.1,
                        environment=os.getenv("ENVIRONMENT", "development"))
        logger.info("Sentry error monitoring enabled.")
    except ImportError:
        logger.warning("SENTRY_DSN set but sentry-sdk not installed; skipping.")

app = FastAPI()

if os.getenv("ENVIRONMENT") == "production":
    app.add_middleware(HTTPSRedirectMiddleware)

app.state.limiter = auth.limiter

async def custom_rate_limit_handler(request: Request, exc: RateLimitExceeded):
    client_ip = request.client.host if request.client else "unknown"
    logger.warning(f"Rate limit exceeded for {client_ip} on {request.url.path}")
    return _rate_limit_exceeded_handler(request, exc)

app.add_exception_handler(RateLimitExceeded, custom_rate_limit_handler)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception on {request.url.path}: {exc}", exc_info=True)
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})

app.include_router(auth.router)

import documents
import study
app.include_router(documents.router)
app.include_router(study.router)

# Content Security Policy — allows the specific CDNs the frontend loads
# (lucide, KaTeX, Google Fonts) and nothing else. 'unsafe-inline' is required
# because pages use inline <script>/style; tighten with nonces in a later pass.
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
    "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net data:; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
)

@app.middleware("http")
async def add_security_and_cache_headers(request, call_next):
    response = await call_next(request)
    # Security headers on every response
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(self), camera=()"
    response.headers["Content-Security-Policy"] = CSP
    if os.getenv("ENVIRONMENT") == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    # No-cache for HTML/JS so redeploys are picked up immediately
    if request.url.path.endswith(".html") or request.url.path.endswith(".js"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# --- CONFIGURATION ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
DATA_DIR = "data"
STATIC_DIR = "Static"

from fastapi.responses import RedirectResponse

@app.get("/")
async def root_redirect():
    return RedirectResponse(url="/Welcome.html")

@app.get("/health")
async def health():
    """Liveness probe — process is up. Cheap, no dependencies."""
    return {"status": "ok"}

@app.get("/ready")
async def ready():
    """Readiness probe — the database is reachable."""
    try:
        conn = database.get_db()
        conn.execute("SELECT 1").fetchone()
        conn.close()
        return {"status": "ready", "database": database.db.BACKEND}
    except Exception as e:
        logger.error(f"Readiness check failed: {e}")
        return JSONResponse(status_code=503, content={"status": "not_ready", "detail": "database unavailable"})

# CORS — explicit allowlist from ALLOWED_ORIGINS (comma-separated).
# The app is same-origin (frontend is served by this server), so no cross-origin
# access is needed by default. A wildcard with credentials is both insecure and
# rejected by browsers, so we never use "*" here.
_allowed = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
if not _allowed and os.getenv("ENVIRONMENT") != "production":
    # Dev convenience only: allow common local hosts.
    _allowed = [
        "http://localhost:8000", "http://127.0.0.1:8000",
        "http://localhost:3000", "http://127.0.0.1:3000",
    ]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

from pydantic import BaseModel, Field
from typing import List, Optional, Dict

# --- DATA MODELS ---
class ChatMessage(BaseModel):
    role: str = Field(..., pattern=r"^(user|assistant|system)$")
    content: str = Field(..., min_length=1, max_length=10000)

class ChatRequest(BaseModel):
    session_id: Optional[str] = Field(None, min_length=36, max_length=36, pattern=r"^[0-9a-fA-F\-]+$")
    topic: Optional[str] = Field(None, max_length=100)
    messages: List[ChatMessage] = Field(..., max_length=100)

class ProgressUpdate(BaseModel):
    topic_id: str = Field(..., min_length=1, max_length=100)
    status: str = Field(..., pattern=r"^(completed|in-progress|locked)$")

class AddCourseRequest(BaseModel):
    topic_id: str = Field(..., min_length=1, max_length=100)

# JSON DB Functions removed in favor of database.py

def unlock_dependents(data: Dict) -> Dict:
    changed = True
    while changed:
        changed = False
        for topic_id, info in data.items():
            if info.get('status') != 'locked':
                continue
            deps = info.get('dependencies', [])
            if deps and all(data[dep]['status'] == 'completed' for dep in deps):
                info['status'] = 'in-progress'
                changed = True
    return data

def compute_stats(data: Dict) -> Dict:
    total = len(data)
    completed = sum(1 for t in data.values() if t['status'] == 'completed')
    in_progress = sum(1 for t in data.values() if t['status'] == 'in-progress')
    locked = sum(1 for t in data.values() if t['status'] == 'locked')
    percent = round((completed / total) * 100) if total else 0
    current_topics = [k for k, v in data.items() if v['status'] == 'in-progress']
    return {
        "total": total,
        "completed": completed,
        "in_progress": in_progress,
        "locked": locked,
        "percent": percent,
        "current_topics": current_topics,
    }

# Chat functions removed

# --- ROUTES ---
@app.on_event("startup")
def startup_event():
    print("--- Synapse Backend Starting ---")
    if not os.path.exists(DATA_DIR):
        os.makedirs(DATA_DIR)
    database.init_db()
    if not GROQ_API_KEY:
        print("⚠️  GROQ_API_KEY not set. Copy .env.example to .env and add your key.")
    print(f"✅ Server running at: http://127.0.0.1:8000")

@app.get("/progress")
@auth.limiter.limit("60/minute")
def get_progress(request: Request, user = Depends(auth.get_current_user)):
    data = database.load_progress(user['id'])
    data = unlock_dependents(data)
    database.save_progress(user['id'], data)
    return data

@app.get("/progress/stats")
@auth.limiter.limit("60/minute")
def get_progress_stats(request: Request, user = Depends(auth.get_current_user)):
    data = database.load_progress(user['id'])
    data = unlock_dependents(data)
    database.save_progress(user['id'], data)
    return compute_stats(data)

@app.post("/progress/update")
@auth.limiter.limit("30/minute")
def update_progress(request: Request, update: ProgressUpdate, user = Depends(auth.get_current_user)):
    data = database.load_progress(user['id'])
    if update.topic_id not in data:
        raise HTTPException(status_code=404, detail="Topic not found")

    valid_statuses = {'completed', 'in-progress', 'locked'}
    if update.status not in valid_statuses:
        raise HTTPException(status_code=400, detail=f"Invalid status. Use one of: {valid_statuses}")

    data[update.topic_id]['status'] = update.status
    data = unlock_dependents(data)
    database.save_progress(user['id'], data)
    return {"message": f"Updated {update.topic_id} to {update.status}", "stats": compute_stats(data)}

@app.post("/progress/add")
@auth.limiter.limit("10/minute")
def add_progress_course(request: Request, req: AddCourseRequest, user = Depends(auth.get_current_user)):
    data = database.load_progress(user['id'])
    if req.topic_id in data:
        raise HTTPException(status_code=400, detail="Course already exists")
    data[req.topic_id] = {
        'status': 'in-progress',
        'dependencies': []
    }
    database.save_progress(user['id'], data)
    return {"message": f"Added course {req.topic_id}", "stats": compute_stats(data)}

@app.get("/chat/sessions")
@auth.limiter.limit("60/minute")
def get_chat_sessions(request: Request, user = Depends(auth.get_current_user)):
    sessions = database.get_chat_sessions(user['id'])
    return {"sessions": sessions}

@app.post("/chat/sessions")
@auth.limiter.limit("20/minute")
def create_chat_session(request: Request, user = Depends(auth.get_current_user)):
    session_id = database.create_chat_session(user['id'])
    return {"session_id": session_id}

@app.get("/chat/sessions/{session_id}")
@auth.limiter.limit("60/minute")
def get_chat_session(request: Request, session_id: str, user = Depends(auth.get_current_user)):
    messages = database.get_chat_messages(user['id'], session_id)
    if messages is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"messages": messages}

@app.delete("/chat/sessions/{session_id}")
@auth.limiter.limit("20/minute")
def delete_chat_session(request: Request, session_id: str, user = Depends(auth.get_current_user)):
    if database.delete_chat_session(user['id'], session_id):
        return {"message": "Session deleted"}
    raise HTTPException(status_code=404, detail="Session not found")

@app.post("/ai-chat")
@auth.limiter.limit("15/minute")
async def chat_endpoint(request: Request, payload: ChatRequest, user = Depends(auth.get_current_user)):
    if not GROQ_API_KEY or "PASTE_YOUR" in GROQ_API_KEY or "your_key_here" in GROQ_API_KEY or "your_groq_api_key_here" in GROQ_API_KEY:
        return {
            "response": "*(Demo Mode)* I am your AI Tutor. Since no API key was provided, this is a simulated response. To enable full AI capabilities, please add a valid Groq API key to the `.env` file.",
            "error": False,
        }

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    system_prompt = {
        "role": "system",
        "content": "You are Synapse, a world-class educational AI tutor. You are personal, patient, and adaptive. Keep answers concise and use markdown when helpful.",
    }

    if payload.topic:
        system_prompt["content"] = f"You are Synapse, an AI tutor. You are currently teaching the course: '{payload.topic}'. Start by asking the user for their syllabus or the specific topics they want to cover for this course. Teach them step-by-step. Once the user has successfully learned the material and completed the topic to your satisfaction, you MUST output the exact token [PROGRESS_COMPLETE] anywhere in your final message. Keep answers concise and use markdown."

    user_messages = [msg.model_dump() for msg in payload.messages if msg.role in ("user", "assistant")]
    final_messages = [system_prompt] + user_messages

    groq_payload = {
        "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        "messages": final_messages,
        "temperature": 0.7,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            response = await client.post(url, json=groq_payload, headers=headers)
            response.raise_for_status()
            res_data = response.json()
            ai_text = res_data['choices'][0]['message']['content']

            # Intercept progress complete token
            if "[PROGRESS_COMPLETE]" in ai_text:
                ai_text = ai_text.replace("[PROGRESS_COMPLETE]", "").strip()
                if payload.topic:
                    db_data = database.load_progress(user['id'])
                    if payload.topic in db_data and db_data[payload.topic]['status'] != 'completed':
                        db_data[payload.topic]['status'] = 'completed'
                        db_data = unlock_dependents(db_data)
                        database.save_progress(user['id'], db_data)

            user_messages.append({"role": "assistant", "content": ai_text})
            
            session_id = payload.session_id
            if not session_id:
                session_id = database.create_chat_session(user['id'])
            else:
                # Verify session exists for this user
                existing_messages = database.get_chat_messages(user['id'], session_id)
                if existing_messages is None:
                    session_id = database.create_chat_session(user['id'])
            
            database.replace_chat_messages(user['id'], session_id, user_messages)

            return {"response": ai_text, "session_id": session_id}
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                return {
                    "response": "Error: Invalid or expired API key. Generate a new one at console.groq.com.",
                    "error": True,
                }
            return {
                "response": f"AI service error ({e.response.status_code}). Please try again shortly.",
                "error": True,
            }
        except httpx.TimeoutException:
            return {"response": "Request timed out. Please try again.", "error": True}
        except Exception as e:
            print(f"Connection Error: {e}")
            return {"response": "Unable to reach the AI service. Check your connection and try again.", "error": True}

app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
