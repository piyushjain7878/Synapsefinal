"""AI provider service — single wrapper around the Groq API.

Every AI-powered feature (tutor, doc chat, quiz/flashcard generation,
homework help, vision) goes through this module so provider, models,
fallbacks and error handling live in one place. When no API key is
configured, every entry point degrades to an explicit demo response
instead of failing.
"""
import os
import json
import re
import logging
from typing import AsyncGenerator, List, Dict, Optional

import httpx

logger = logging.getLogger("synapse.ai")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
CHAT_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
VISION_MODEL = os.getenv("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct")

# Vision / OCR is served by Google Gemini (this account has no Groq vision model).
# Gemini exposes an OpenAI-compatible endpoint, so the same message shape works.
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
GEMINI_VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-2.0-flash")

DEMO_NOTICE = ("*(Demo Mode)* No AI key is configured, so this is a simulated response. "
               "Add a valid `GROQ_API_KEY` to the `.env` file to enable full AI capabilities.")


def _api_key() -> Optional[str]:
    key = os.getenv("GROQ_API_KEY", "")
    if not key or "PASTE_YOUR" in key or "your_key_here" in key or "your_groq_api_key_here" in key:
        return None
    return key


def _gemini_key() -> Optional[str]:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key or "your_" in key.lower() or "paste" in key.lower():
        return None
    return key


def is_live() -> bool:
    return _api_key() is not None


def _headers():
    return {"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"}


class AIError(Exception):
    """User-presentable AI failure."""


def _friendly(e: Exception) -> AIError:
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code == 401:
            return AIError("Invalid or expired AI API key. Generate a new one at console.groq.com.")
        if code == 429:
            return AIError("The AI service is rate-limited right now. Wait a moment and try again.")
        return AIError(f"AI service error ({code}). Please try again shortly.")
    if isinstance(e, httpx.TimeoutException):
        return AIError("The AI request timed out. Please try again.")
    return AIError("Unable to reach the AI service. Check your connection and try again.")


async def chat(messages: List[Dict], temperature: float = 0.7, max_tokens: int = None, model: str = None) -> str:
    """Non-streaming completion. Raises AIError on failure."""
    if not is_live():
        return DEMO_NOTICE
    payload = {"model": model or CHAT_MODEL, "messages": messages, "temperature": temperature}
    if max_tokens:
        payload["max_tokens"] = max_tokens
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            res = await client.post(GROQ_URL, json=payload, headers=_headers())
            res.raise_for_status()
            return res.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logger.error(f"AI chat failed: {e}")
        raise _friendly(e)


async def stream(messages: List[Dict], temperature: float = 0.7, model: str = None) -> AsyncGenerator[str, None]:
    """Streaming completion — yields text deltas. Yields a demo response when no key."""
    if not is_live():
        import asyncio
        for word in DEMO_NOTICE.split(" "):
            yield word + " "
            await asyncio.sleep(0.03)
        return
    payload = {"model": model or CHAT_MODEL, "messages": messages, "temperature": temperature, "stream": True}
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            async with client.stream("POST", GROQ_URL, json=payload, headers=_headers()) as res:
                res.raise_for_status()
                async for line in res.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        return
                    try:
                        delta = json.loads(data)["choices"][0]["delta"].get("content")
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                    if delta:
                        yield delta
    except Exception as e:
        logger.error(f"AI stream failed: {e}")
        raise _friendly(e)


async def vision(prompt: str, image_b64: str, mime: str = "image/jpeg", system: str = None) -> str:
    """Multimodal completion over one image (OCR-friendly).

    Prefers Google Gemini (strong OCR, and the vision provider configured for
    this account); falls back to a Groq vision model if no Gemini key is set,
    and to a demo notice if neither provider is configured.
    """
    gkey = _gemini_key()
    if not gkey and not is_live():
        return DEMO_NOTICE
    if system:
        # Vision endpoints accept a system instruction folded into the user turn.
        prompt = system + "\n\n" + prompt
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}},
        ],
    }]
    if gkey:
        url = GEMINI_URL
        headers = {"Authorization": f"Bearer {gkey}", "Content-Type": "application/json"}
        model = GEMINI_VISION_MODEL
    else:
        url = GROQ_URL
        headers = _headers()
        model = VISION_MODEL
    try:
        # Low temperature keeps text extraction (OCR) faithful.
        async with httpx.AsyncClient(timeout=90.0) as client:
            res = await client.post(url, json={"model": model, "messages": messages, "temperature": 0.2},
                                    headers=headers)
            res.raise_for_status()
            return res.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logger.error(f"AI vision failed (model={model}): {e}")
        raise _friendly(e)


def _extract_json(text: str):
    """Pull the first JSON array/object out of an LLM response."""
    text = re.sub(r"```(?:json)?", "", text).strip("` \n")
    for opener, closer in (("[", "]"), ("{", "}")):
        start = text.find(opener)
        if start == -1:
            continue
        depth = 0
        for i in range(start, len(text)):
            if text[i] == opener:
                depth += 1
            elif text[i] == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
    raise AIError("The AI returned an unreadable response. Try again.")


async def generate_json(system: str, user: str, temperature: float = 0.5):
    """Structured generation → parsed JSON. Retries once on parse failure."""
    if not is_live():
        return None  # callers provide demo data
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_err = None
    for attempt in range(2):
        try:
            text = await chat(messages, temperature=temperature if attempt == 0 else 0.2)
            return _extract_json(text)
        except AIError as e:
            last_err = e
    raise last_err


# ============================================================
# Prompt templates
# ============================================================

TUTOR_LEVELS = {
    "beginner": "Assume no prior knowledge. Use everyday analogies, short sentences, and define every term the first time you use it.",
    "intermediate": "Assume basic familiarity. Build on fundamentals, introduce correct terminology, and connect ideas to related concepts.",
    "advanced": "Assume strong background. Be rigorous and precise, discuss edge cases and trade-offs, and don't shy away from formal notation.",
}

def tutor_system(level: str = "intermediate", topic: str = None) -> str:
    base = (
        "You are Synapse, a world-class educational AI tutor. You teach — you never just hand over answers. "
        "Explain step by step, use concrete examples and analogies, and end substantial explanations with one short "
        "follow-up question that checks understanding. Keep answers concise and use markdown. "
        "Use $...$ or $$...$$ LaTeX delimiters for any math. "
        + TUTOR_LEVELS.get(level, TUTOR_LEVELS["intermediate"])
    )
    if topic:
        base += (
            f" You are currently teaching the course: '{topic}'. Teach it step-by-step. Once the user has "
            "successfully learned the material and completed the topic to your satisfaction, you MUST output the "
            "exact token [PROGRESS_COMPLETE] anywhere in your final message."
        )
    return base

HOMEWORK_SYSTEM = (
    "You are Synapse's homework coach. NEVER give the final answer immediately. Follow this structure strictly:\n"
    "1. **Hint** — nudge the student toward the first step.\n"
    "2. **Concept** — briefly explain the underlying concept being tested.\n"
    "3. **Step-by-step** — walk through the reasoning, pausing to explain WHY each step works.\n"
    "4. **Alternative method** — if one exists, sketch a second approach.\n"
    "5. **Check yourself** — end with a similar practice question for the student.\n"
    "Use markdown and $...$ LaTeX for math. Be encouraging and concise."
)

def doc_chat_system(context_blocks: str, category: str = "pdf") -> str:
    kind = "uploaded documents" if category == "pdf" else "uploaded notes"
    return (
        f"You are Synapse, an AI study assistant answering questions about the student's {kind}. "
        "Answer using ONLY the excerpts below. If the excerpts don't contain the answer, say so plainly and "
        "suggest what to look for — never invent content. Cite sources inline using the marker format "
        "[source:N] where N is the excerpt number, right after the sentence it supports. "
        "Use markdown; use $...$ LaTeX for math.\n\n"
        f"EXCERPTS:\n{context_blocks}"
    )

QUIZ_SYSTEM = (
    "You generate quizzes as pure JSON. Output ONLY a JSON array, no prose. Each element:\n"
    '{"type": "mcq" | "truefalse" | "short" | "blank", "question": str, '
    '"options": [str] (mcq only, exactly 4; truefalse uses ["True","False"]), '
    '"answer": str (must exactly match an option for mcq/truefalse), '
    '"explanation": str (1-2 sentences why the answer is correct)}\n'
    'For "blank" questions, put ____ in the question where the answer goes.'
)

FLASHCARD_SYSTEM = (
    "You generate study flashcards as pure JSON. Output ONLY a JSON array, no prose. Each element:\n"
    '{"question": str (a focused prompt, definition ask, or concept question), '
    '"answer": str (concise, 1-3 sentences)}'
)

IMAGE_SYSTEM = (
    "You are Synapse's visual study assistant. The student uploaded an image of homework, handwritten notes, "
    "a diagram, a graph, or an equation. First transcribe/extract the relevant content, then explain it. "
    "If it's a problem to solve, teach the solution step by step — do not just state the answer. "
    "Use markdown and $...$ LaTeX for math."
)
