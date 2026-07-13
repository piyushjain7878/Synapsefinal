"""Study platform routes — AI tutor (streaming), homework help, image
understanding, quiz generation, flashcards, exam planner, and analytics.

Everything here is additive: the original /ai-chat endpoint is untouched.
"""
import json
import logging
from datetime import datetime, date, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import auth
import database
import ai_service

logger = logging.getLogger("synapse.study")
router = APIRouter(prefix="/study", tags=["study"])


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


# ============================================================
# AI Tutor — streaming, difficulty levels, homework mode
# ============================================================

class TutorMessage(BaseModel):
    role: str = Field(..., pattern=r"^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=12000)

class TutorRequest(BaseModel):
    messages: List[TutorMessage] = Field(..., min_length=1, max_length=100)
    level: str = Field("intermediate", pattern=r"^(beginner|intermediate|advanced)$")
    mode: str = Field("tutor", pattern=r"^(tutor|homework)$")
    topic: Optional[str] = Field(None, max_length=100)
    session_id: Optional[str] = Field(None, min_length=36, max_length=36, pattern=r"^[0-9a-fA-F\-]+$")


@router.post("/tutor/stream")
@auth.limiter.limit("20/minute")
async def tutor_stream(request: Request, body: TutorRequest, user=Depends(auth.get_current_user)):
    if body.mode == "homework":
        system = ai_service.HOMEWORK_SYSTEM
    else:
        system = ai_service.tutor_system(body.level, body.topic)

    history = [m.model_dump() for m in body.messages]
    messages = [{"role": "system", "content": system}] + history
    database.log_event(user["id"], "question_asked", 1, meta=body.mode)

    # Resolve the session up front (same semantics as the legacy /ai-chat endpoint)
    session_id = body.session_id
    if session_id and database.get_chat_messages(user["id"], session_id) is None:
        session_id = None
    if not session_id:
        session_id = database.create_chat_session(user["id"])

    async def event_stream():
        yield _sse({"type": "session", "session_id": session_id})
        full = []
        try:
            async for delta in ai_service.stream(messages, temperature=0.7):
                full.append(delta)
                yield _sse({"type": "delta", "text": delta})
        except ai_service.AIError as e:
            yield _sse({"type": "error", "message": str(e)})
            return
        except Exception:
            logger.error("tutor stream crashed", exc_info=True)
            yield _sse({"type": "error", "message": "Something went wrong. Please try again."})
            return

        ai_text = "".join(full)
        # Intercept the mastery token (kept identical to the legacy endpoint)
        completed = False
        if "[PROGRESS_COMPLETE]" in ai_text:
            ai_text = ai_text.replace("[PROGRESS_COMPLETE]", "").strip()
            if body.topic:
                data = database.load_progress(user["id"])
                if body.topic in data and data[body.topic]["status"] != "completed":
                    data[body.topic]["status"] = "completed"
                    # unlock dependents (same rule as main.unlock_dependents)
                    changed = True
                    while changed:
                        changed = False
                        for tid, info in data.items():
                            if info.get("status") != "locked":
                                continue
                            deps = info.get("dependencies", [])
                            if deps and all(data[d]["status"] == "completed" for d in deps):
                                info["status"] = "in-progress"
                                changed = True
                    database.save_progress(user["id"], data)
                    database.log_event(user["id"], "topic_completed", 1, meta=body.topic)
                    completed = True

        try:
            database.replace_chat_messages(user["id"], session_id, history + [{"role": "assistant", "content": ai_text}])
        except ValueError:
            pass
        yield _sse({"type": "done", "final": ai_text, "topic_completed": completed})

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ============================================================
# Image understanding (vision)
# ============================================================

class VisionRequest(BaseModel):
    image_b64: str = Field(..., min_length=32, max_length=8_000_000)  # ~6 MB image
    mime: str = Field(..., pattern=r"^image/(jpeg|png|webp|gif)$")
    prompt: str = Field("Explain what's in this image and teach me the concepts involved.", max_length=2000)
    mode: str = Field("tutor", pattern=r"^(tutor|homework)$")


@router.post("/vision")
@auth.limiter.limit("10/minute")
async def vision(request: Request, body: VisionRequest, user=Depends(auth.get_current_user)):
    system = ai_service.IMAGE_SYSTEM if body.mode == "tutor" else ai_service.IMAGE_SYSTEM + "\n" + ai_service.HOMEWORK_SYSTEM
    try:
        answer = await ai_service.vision(body.prompt, body.image_b64, body.mime, system=system)
    except ai_service.AIError as e:
        raise HTTPException(status_code=502, detail=str(e))
    database.log_event(user["id"], "question_asked", 1, meta="image")
    return {"response": answer}


# ============================================================
# Shared context gathering for generators
# ============================================================

def _gather_context(user_id: str, source_type: str, source_ids: List[str], topic: Optional[str]) -> str:
    """Build the study material context for quiz/flashcard generation."""
    if source_type == "docs" and source_ids:
        chunks = database.sample_chunks(user_id, source_ids, n=14)
        if not chunks:
            raise HTTPException(status_code=400, detail="Those documents have no indexed text yet.")
        return "\n\n".join(c["content"] for c in chunks)[:16000]
    if source_type == "chat" and source_ids:
        msgs = database.get_chat_messages(user_id, source_ids[0])
        if not msgs:
            raise HTTPException(status_code=404, detail="Chat session not found.")
        return "\n".join(f"{m['role']}: {m['content']}" for m in msgs)[:16000]
    if topic:
        return f"General study material on the topic: {topic}"
    raise HTTPException(status_code=400, detail="Provide documents, a chat session, or a topic.")


# ============================================================
# Quizzes
# ============================================================

DEMO_QUIZ = [
    {"type": "mcq", "question": "(Demo) Which study technique is proven most effective for retention?",
     "options": ["Re-reading notes", "Highlighting", "Active recall", "Cramming"],
     "answer": "Active recall", "explanation": "Actively retrieving information strengthens memory far more than passive review."},
    {"type": "truefalse", "question": "(Demo) Spaced repetition schedules reviews just before you would forget.",
     "options": ["True", "False"], "answer": "True", "explanation": "Spacing reviews at increasing intervals is the core idea of spaced repetition."},
    {"type": "short", "question": "(Demo) What is the name of the memory curve that spaced repetition fights?",
     "options": [], "answer": "forgetting curve", "explanation": "Ebbinghaus's forgetting curve describes how memory decays without review."},
    {"type": "blank", "question": "(Demo) Breaking study into short focused sessions is known as the ____ technique.",
     "options": [], "answer": "pomodoro", "explanation": "The Pomodoro technique uses ~25 minute focus blocks separated by breaks."},
]

class QuizGenRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    source_type: str = Field(..., pattern=r"^(docs|chat|topic)$")
    source_ids: List[str] = Field(default_factory=list, max_length=12)
    topic: Optional[str] = Field(None, max_length=120)
    difficulty: str = Field("medium", pattern=r"^(easy|medium|hard)$")
    types: List[str] = Field(default_factory=lambda: ["mcq", "truefalse"], max_length=4)
    count: int = Field(8, ge=3, le=20)


def _valid_question(q) -> bool:
    if not isinstance(q, dict):
        return False
    if q.get("type") not in ("mcq", "truefalse", "short", "blank"):
        return False
    if not q.get("question") or not q.get("answer"):
        return False
    if q["type"] == "mcq" and (not isinstance(q.get("options"), list) or len(q["options"]) < 2 or q["answer"] not in q["options"]):
        return False
    if q["type"] == "truefalse":
        q["options"] = ["True", "False"]
        if str(q["answer"]) not in ("True", "False"):
            return False
    q.setdefault("options", [])
    q.setdefault("explanation", "")
    return True


@router.post("/quizzes/generate")
@auth.limiter.limit("10/minute")
async def generate_quiz(request: Request, body: QuizGenRequest, user=Depends(auth.get_current_user)):
    context = _gather_context(user["id"], body.source_type, body.source_ids, body.topic)
    allowed = [t for t in body.types if t in ("mcq", "truefalse", "short", "blank")] or ["mcq"]
    prompt = (
        f"Create {body.count} {body.difficulty}-difficulty quiz questions strictly from this study material. "
        f"Use only these question types: {', '.join(allowed)}. Mix them. Material:\n\n{context}"
    )
    questions = None
    try:
        questions = await ai_service.generate_json(ai_service.QUIZ_SYSTEM, prompt)
    except ai_service.AIError as e:
        raise HTTPException(status_code=502, detail=str(e))
    if questions is None:  # demo mode
        questions = DEMO_QUIZ
    questions = [q for q in questions if _valid_question(q)][:body.count]
    if not questions:
        raise HTTPException(status_code=502, detail="Could not generate a valid quiz. Try again or pick a richer source.")
    source_id = body.source_ids[0] if body.source_ids else (body.topic or None)
    quiz_id = database.save_quiz(user["id"], body.title, body.source_type, source_id, body.difficulty, questions)
    return {"quiz": database.get_quiz(user["id"], quiz_id)}


@router.get("/quizzes")
@auth.limiter.limit("120/minute")
def quizzes(request: Request, user=Depends(auth.get_current_user)):
    return {"quizzes": database.list_quizzes(user["id"])}


@router.get("/quizzes/{quiz_id}")
@auth.limiter.limit("120/minute")
def quiz_detail(request: Request, quiz_id: str, user=Depends(auth.get_current_user)):
    quiz = database.get_quiz(user["id"], quiz_id)
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found")
    return {"quiz": quiz}


@router.delete("/quizzes/{quiz_id}")
@auth.limiter.limit("30/minute")
def quiz_delete(request: Request, quiz_id: str, user=Depends(auth.get_current_user)):
    if not database.delete_quiz(user["id"], quiz_id):
        raise HTTPException(status_code=404, detail="Quiz not found")
    return {"message": "Deleted"}


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s).lower().strip() if ch.isalnum() or ch == " ").strip()

class AttemptRequest(BaseModel):
    answers: List[str] = Field(..., max_length=50)

@router.post("/quizzes/{quiz_id}/attempts")
@auth.limiter.limit("30/minute")
def submit_attempt(request: Request, quiz_id: str, body: AttemptRequest, user=Depends(auth.get_current_user)):
    quiz = database.get_quiz(user["id"], quiz_id)
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found")
    questions = quiz["questions"]
    results = []
    score = 0
    for i, q in enumerate(questions):
        given = body.answers[i] if i < len(body.answers) else ""
        if q["type"] in ("mcq", "truefalse"):
            correct = _norm(given) == _norm(q["answer"])
        else:
            g, a = _norm(given), _norm(q["answer"])
            correct = bool(g) and (g == a or (len(a) > 2 and a in g) or (len(g) > 2 and g in a))
        score += 1 if correct else 0
        results.append({"correct": correct, "given": given, "answer": q["answer"], "explanation": q.get("explanation", "")})
    database.record_attempt(user["id"], quiz_id, body.answers, score, len(questions))
    ratio = score / max(1, len(questions))
    database.log_event(user["id"], "quiz_completed", ratio, meta=quiz["title"])
    return {"score": score, "total": len(questions), "results": results}


# ============================================================
# Flashcards
# ============================================================

DEMO_CARDS = [
    {"question": "(Demo) What is active recall?", "answer": "Deliberately retrieving information from memory instead of re-reading it — the most effective study technique."},
    {"question": "(Demo) What is spaced repetition?", "answer": "Reviewing material at increasing intervals, timed just before you'd forget it."},
    {"question": "(Demo) What is the forgetting curve?", "answer": "Ebbinghaus's model of how memory decays exponentially without review."},
    {"question": "(Demo) What is interleaving?", "answer": "Mixing different topics or problem types in one study session to strengthen discrimination and transfer."},
]

class DeckGenRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    source_type: str = Field(..., pattern=r"^(docs|chat|topic)$")
    source_ids: List[str] = Field(default_factory=list, max_length=12)
    topic: Optional[str] = Field(None, max_length=120)
    count: int = Field(10, ge=4, le=30)


async def _generate_cards(user_id: str, body: DeckGenRequest):
    context = _gather_context(user_id, body.source_type, body.source_ids, body.topic)
    prompt = f"Create {body.count} flashcards covering the most important concepts in this material:\n\n{context}"
    cards = None
    try:
        cards = await ai_service.generate_json(ai_service.FLASHCARD_SYSTEM, prompt)
    except ai_service.AIError as e:
        raise HTTPException(status_code=502, detail=str(e))
    if cards is None:
        cards = DEMO_CARDS
    cards = [c for c in cards if isinstance(c, dict) and c.get("question") and c.get("answer")][:body.count]
    if not cards:
        raise HTTPException(status_code=502, detail="Could not generate flashcards. Try a richer source.")
    return cards


@router.post("/decks/generate")
@auth.limiter.limit("10/minute")
async def generate_deck(request: Request, body: DeckGenRequest, user=Depends(auth.get_current_user)):
    cards = await _generate_cards(user["id"], body)
    source_id = body.source_ids[0] if body.source_ids else (body.topic or None)
    deck_id = database.create_deck(user["id"], body.title, body.source_type, source_id, cards)
    database.log_event(user["id"], "deck_created", len(cards), meta=body.title)
    return {"deck": database.get_deck(user["id"], deck_id)}


@router.post("/decks/{deck_id}/regenerate")
@auth.limiter.limit("10/minute")
async def regenerate_deck(request: Request, deck_id: str, user=Depends(auth.get_current_user)):
    deck = database.get_deck(user["id"], deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="Deck not found")
    body = DeckGenRequest(title=deck["title"], source_type=deck["source_type"],
                          source_ids=[deck["source_id"]] if deck["source_type"] in ("docs", "chat") and deck["source_id"] else [],
                          topic=deck["source_id"] if deck["source_type"] == "topic" else None,
                          count=max(4, min(30, len(deck["cards"]) or 10)))
    cards = await _generate_cards(user["id"], body)
    database.replace_deck_cards(user["id"], deck_id, cards)
    return {"deck": database.get_deck(user["id"], deck_id)}


@router.get("/decks")
@auth.limiter.limit("120/minute")
def decks(request: Request, user=Depends(auth.get_current_user)):
    return {"decks": database.list_decks(user["id"])}


@router.get("/decks/{deck_id}")
@auth.limiter.limit("120/minute")
def deck_detail(request: Request, deck_id: str, user=Depends(auth.get_current_user)):
    deck = database.get_deck(user["id"], deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="Deck not found")
    return {"deck": deck}


@router.delete("/decks/{deck_id}")
@auth.limiter.limit("30/minute")
def deck_delete(request: Request, deck_id: str, user=Depends(auth.get_current_user)):
    if not database.delete_deck(user["id"], deck_id):
        raise HTTPException(status_code=404, detail="Deck not found")
    return {"message": "Deleted"}


class KnownRequest(BaseModel):
    known: bool

@router.post("/cards/{card_id}/known")
@auth.limiter.limit("120/minute")
def mark_card(request: Request, card_id: str, body: KnownRequest, user=Depends(auth.get_current_user)):
    if not database.set_card_known(user["id"], card_id, body.known):
        raise HTTPException(status_code=404, detail="Card not found")
    database.log_event(user["id"], "card_reviewed", 1, meta="known" if body.known else "unknown")
    return {"message": "Updated"}


# ============================================================
# Exam planner
# ============================================================

class ExamCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    exam_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    topics: List[str] = Field(..., min_length=1, max_length=40)


def _build_schedule(topics_pending: list, start: date, exam_day: date) -> list:
    """Distribute pending topics across the days before the exam.
    The final ~25% of days become review days covering everything."""
    days = (exam_day - start).days
    if days < 1:
        return [{"date": start.isoformat(), "topics": topics_pending, "type": "study"}]
    review_days = max(1, days // 4) if days > 2 else 0
    study_days = days - review_days
    schedule = []
    if study_days < 1:
        study_days, review_days = days, 0
    # round-robin the topics across study days
    buckets = [[] for _ in range(study_days)]
    for i, t in enumerate(topics_pending):
        buckets[i % study_days].append(t)
    for i in range(study_days):
        d = start + timedelta(days=i)
        schedule.append({"date": d.isoformat(), "topics": buckets[i], "type": "study"})
    for i in range(review_days):
        d = start + timedelta(days=study_days + i)
        schedule.append({"date": d.isoformat(), "topics": ["Review: " + ", ".join(topics_pending[:6]) + ("…" if len(topics_pending) > 6 else "")], "type": "review"})
    return schedule


@router.post("/exams")
@auth.limiter.limit("10/minute")
def create_exam(request: Request, body: ExamCreateRequest, user=Depends(auth.get_current_user)):
    try:
        exam_day = date.fromisoformat(body.exam_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid exam date")
    if exam_day <= date.today():
        raise HTTPException(status_code=400, detail="Exam date must be in the future")
    syllabus = [{"topic": t.strip(), "done": False} for t in body.topics if t.strip()]
    schedule = _build_schedule([s["topic"] for s in syllabus], date.today(), exam_day)
    exam_id = database.create_exam(user["id"], body.title, body.exam_date, syllabus, schedule)
    return {"exam": database.get_exam(user["id"], exam_id)}


@router.get("/exams")
@auth.limiter.limit("120/minute")
def exams(request: Request, user=Depends(auth.get_current_user)):
    out = database.list_exams(user["id"])
    today = date.today()
    for e in out:
        exam_day = date.fromisoformat(e["exam_date"])
        e["days_left"] = (exam_day - today).days
        done = sum(1 for s in e["syllabus"] if s["done"])
        e["progress"] = round(done / max(1, len(e["syllabus"])) * 100)
    return {"exams": out}


class TopicToggleRequest(BaseModel):
    topic: str = Field(..., min_length=1, max_length=200)
    done: bool

@router.patch("/exams/{exam_id}/topics")
@auth.limiter.limit("60/minute")
def toggle_topic(request: Request, exam_id: str, body: TopicToggleRequest, user=Depends(auth.get_current_user)):
    exam = database.get_exam(user["id"], exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    found = False
    for s in exam["syllabus"]:
        if s["topic"] == body.topic:
            s["done"] = body.done
            found = True
    if not found:
        raise HTTPException(status_code=404, detail="Topic not found in syllabus")

    # Rebalance: keep past days, regenerate from today with pending topics only
    today = date.today()
    exam_day = date.fromisoformat(exam["exam_date"])
    pending = [s["topic"] for s in exam["syllabus"] if not s["done"]]
    past = [d for d in exam["schedule"] if d["date"] < today.isoformat()]
    future = _build_schedule(pending, today, exam_day) if pending and exam_day > today else []
    database.update_exam(user["id"], exam_id, syllabus=exam["syllabus"], schedule=past + future)
    if body.done:
        database.log_event(user["id"], "topic_completed", 1, meta=body.topic)
    return {"exam": database.get_exam(user["id"], exam_id)}


@router.delete("/exams/{exam_id}")
@auth.limiter.limit("30/minute")
def exam_delete(request: Request, exam_id: str, user=Depends(auth.get_current_user)):
    if not database.delete_exam(user["id"], exam_id):
        raise HTTPException(status_code=404, detail="Exam not found")
    return {"message": "Deleted"}


# ============================================================
# Activity tracking & analytics
# ============================================================

TRACKABLE = {"study_time", "question_asked", "quiz_completed", "card_reviewed", "topic_completed", "doc_uploaded", "deck_created"}

class EventRequest(BaseModel):
    event_type: str = Field(..., max_length=40)
    value: float = Field(1, ge=0, le=1440)
    meta: Optional[str] = Field(None, max_length=200)

@router.post("/events")
@auth.limiter.limit("120/minute")
def post_event(request: Request, body: EventRequest, user=Depends(auth.get_current_user)):
    if body.event_type not in TRACKABLE:
        raise HTTPException(status_code=400, detail="Unknown event type")
    database.log_event(user["id"], body.event_type, body.value, body.meta)
    return {"message": "ok"}


def _streak(active_days: list) -> int:
    """Consecutive active days ending today or yesterday."""
    if not active_days:
        return 0
    days = set(active_days)
    today = date.today()
    start = today if today.isoformat() in days else (today - timedelta(days=1))
    if start.isoformat() not in days:
        return 0
    streak = 0
    d = start
    while d.isoformat() in days:
        streak += 1
        d -= timedelta(days=1)
    return streak


@router.get("/analytics/summary")
@auth.limiter.limit("60/minute")
def analytics_summary(request: Request, user=Depends(auth.get_current_user)):
    daily = database.get_daily_totals(user["id"], days=30)
    totals = database.get_totals(user["id"])
    active_days = database.get_active_days(user["id"])
    topic_perf = database.get_quiz_topic_performance(user["id"])
    progress = database.load_progress(user["id"])

    # last-30-day daily series
    today = date.today()
    series = {}
    for i in range(29, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        series[d] = {"study_time": 0, "question_asked": 0, "quiz_completed": 0, "card_reviewed": 0}
    for row in daily:
        if row["day"] in series and row["event_type"] in series[row["day"]]:
            key = row["event_type"]
            series[row["day"]][key] = row["total"] if key == "study_time" else row["events"]

    week_days = {(today - timedelta(days=i)).isoformat() for i in range(7)}
    month_days = set(series.keys())
    def _agg(day_set):
        agg = {"study_time": 0, "questions": 0, "quizzes": 0, "cards": 0, "active_days": 0}
        for d, v in series.items():
            if d in day_set:
                agg["study_time"] += v["study_time"]
                agg["questions"] += v["question_asked"]
                agg["quizzes"] += v["quiz_completed"]
                agg["cards"] += v["card_reviewed"]
                if any(x > 0 for x in v.values()):
                    agg["active_days"] += 1
        return agg

    strong = sorted([t for t in topic_perf if t["avg_ratio"] >= 0.75], key=lambda t: -t["avg_ratio"])[:5]
    weak = sorted([t for t in topic_perf if t["avg_ratio"] < 0.6], key=lambda t: t["avg_ratio"])[:5]

    recs = []
    for t in weak:
        recs.append(f"Revise “{t['title']}” — you're averaging {round(t['avg_ratio'] * 100)}% there. Retake the quiz after a review session.")
    in_prog = [k for k, v in progress.items() if v["status"] == "in-progress"]
    if in_prog:
        recs.append(f"Keep momentum on “{in_prog[0]}” — a tutor session today keeps your streak alive.")
    week = _agg(week_days)
    if week["active_days"] < 3:
        recs.append("You studied fewer than 3 days this week. Short daily sessions beat long weekend marathons.")
    if not recs:
        recs.append("Great consistency — add a new learning path or a harder quiz to keep growing.")

    return {
        "streak": _streak(active_days),
        "totals": {
            "study_minutes": round(totals.get("study_time", {}).get("total", 0)),
            "questions_asked": totals.get("question_asked", {}).get("events", 0),
            "quizzes_taken": totals.get("quiz_completed", {}).get("events", 0),
            "cards_reviewed": totals.get("card_reviewed", {}).get("events", 0),
            "topics_completed": totals.get("topic_completed", {}).get("events", 0),
        },
        "daily": [{"day": d, **v} for d, v in series.items()],
        "week": week,
        "month": _agg(month_days),
        "strong_topics": strong,
        "weak_topics": weak,
        "quiz_performance": topic_perf,
        "recommendations": recs[:5],
    }
