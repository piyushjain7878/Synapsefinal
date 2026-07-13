"""Document library — upload, parse, chunk, index, and chat (RAG).

Pipeline: upload → parse (pypdf / python-docx / plain text) → paragraph-aware
chunking with overlap → SQLite FTS5 index → BM25 retrieval → LLM answer with
inline [source:N] citations → SSE streaming.
"""
import os
import io
import json
import logging
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import List, Optional

import auth
import database
import ai_service
import storage
import jobs

logger = logging.getLogger("synapse.documents")
router = APIRouter(prefix="/documents", tags=["documents"])

UPLOAD_DIR = os.path.join("data", "uploads")
MAX_FILE_BYTES = 25 * 1024 * 1024  # 25 MB
ALLOWED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt", ".md": "md"}
CHUNK_TARGET = 1400   # chars per chunk
CHUNK_OVERLAP = 180


def _content_matches_kind(kind: str, blob: bytes) -> bool:
    """Verify the file's real signature matches its claimed type — an
    extension check alone lets a renamed executable through. Text formats
    (txt/md) have no signature, so we require them to be valid UTF-8-ish text."""
    head = blob[:8]
    if kind == "pdf":
        return head.startswith(b"%PDF-")
    if kind == "docx":
        # DOCX is a ZIP container (PK\x03\x04 / PK\x05\x06 / PK\x07\x08)
        return head[:2] == b"PK"
    if kind in ("txt", "md"):
        # Reject binary content masquerading as text: no NUL bytes, decodable.
        if b"\x00" in blob[:4096]:
            return False
        try:
            blob[:4096].decode("utf-8")
            return True
        except UnicodeDecodeError:
            # allow latin-1-ish text too, but still no control-byte soup
            sample = blob[:4096]
            printable = sum(1 for b in sample if 9 <= b <= 13 or 32 <= b <= 126 or b >= 160)
            return printable / max(1, len(sample)) > 0.85
    return False


# ============================================================
# Parsing & chunking
# ============================================================

def _parse_pdf(path: str):
    """→ list of (page_number, text)"""
    from pypdf import PdfReader
    reader = PdfReader(path)
    return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]

def _parse_docx(path: str):
    import docx
    doc = docx.Document(path)
    text = "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
    return [(0, text)]

def _parse_text(path: str):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return [(0, f.read())]

PARSERS = {"pdf": _parse_pdf, "docx": _parse_docx, "txt": _parse_text, "md": _parse_text}


def chunk_pages(pages):
    """Paragraph-aware chunking with overlap; keeps the page each chunk starts on."""
    chunks = []
    buf, buf_page = "", 0
    seq = 0

    def flush():
        nonlocal buf, seq
        text = buf.strip()
        if len(text) > 40:  # skip near-empty fragments
            chunks.append({"content": text, "page": buf_page, "seq": seq})
            seq += 1
        buf = ""

    for page_no, text in pages:
        for para in text.split("\n\n"):
            para = para.strip()
            if not para:
                continue
            if not buf:
                buf_page = page_no
            if len(buf) + len(para) > CHUNK_TARGET and buf:
                tail = buf[-CHUNK_OVERLAP:]
                flush()
                buf = tail + "\n" + para
                buf_page = page_no
            else:
                buf += ("\n\n" if buf else "") + para
    flush()
    return chunks


def index_document(user_id: str, doc_id: str, key: str, kind: str):
    """Background task: parse, chunk, and index one document.
    Reads from storage — a local path when available, else a temp download."""
    import tempfile
    tmp = None
    try:
        path = storage.local_path(key)
        if path is None:  # remote backend (S3): pull to a temp file to parse
            fd, path = tempfile.mkstemp(suffix=os.path.splitext(key)[1])
            with os.fdopen(fd, "wb") as f:
                f.write(storage.load(key))
            tmp = path
        pages = PARSERS[kind](path)
        total_text = sum(len(t) for _, t in pages)
        if total_text < 40:
            database.set_document_status(doc_id, "error", error="No readable text found in this file (it may be a scanned image).")
            return
        chunks = chunk_pages(pages)
        database.insert_chunks(user_id, doc_id, chunks)
        page_count = max((p for p, _ in pages), default=0)
        database.set_document_status(doc_id, "ready", pages=page_count, chunk_count=len(chunks))
        logger.info(f"Indexed doc {doc_id}: {len(chunks)} chunks, {page_count} pages")
    except Exception as e:
        logger.error(f"Indexing failed for {doc_id}: {e}", exc_info=True)
        database.set_document_status(doc_id, "error", error="This file could not be parsed. It may be corrupt or unsupported.")
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================
# Library endpoints
# ============================================================

@router.post("/upload")
@auth.limiter.limit("20/minute")
async def upload_document(request: Request,
                          file: UploadFile = File(...), category: str = Form("pdf"),
                          user=Depends(auth.get_current_user)):
    if category not in ("pdf", "notes"):
        raise HTTPException(status_code=400, detail="Invalid category")
    name = os.path.basename(file.filename or "upload")
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file type '{ext}'. Use PDF, DOCX, TXT or MD.")
    if category == "pdf" and ext != ".pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are allowed in the PDF library.")

    # Stream to disk with a hard size cap
    data = io.BytesIO()
    size = 0
    while True:
        part = await file.read(1024 * 512)
        if not part:
            break
        size += len(part)
        if size > MAX_FILE_BYTES:
            raise HTTPException(status_code=413, detail="File is larger than 25 MB.")
        data.write(part)
    if size == 0:
        raise HTTPException(status_code=400, detail="The file is empty.")

    # Verify the actual bytes match the claimed type (defence against a
    # renamed/malicious file slipping past the extension check).
    kind = ALLOWED_EXTENSIONS[ext]
    if not _content_matches_kind(kind, data.getvalue()):
        raise HTTPException(status_code=400,
                            detail=f"File contents don't match a valid {ext} file. It may be corrupt or renamed.")

    # Duplicate detection (same name + size for this user)
    for existing in database.list_documents(user["id"], category):
        if existing["filename"] == name and existing["size_bytes"] == size:
            return {"document": existing, "duplicate": True}

    doc_id = database.create_document(user["id"], name, kind, category, size)
    key = f"{user['id']}/{doc_id}{ext}"
    storage.save(key, data.getvalue())

    jobs.enqueue_index(user["id"], doc_id, key, kind)
    database.log_event(user["id"], "doc_uploaded", 1, meta=name)
    return {"document": database.get_document(user["id"], doc_id), "duplicate": False}


@router.get("")
@auth.limiter.limit("120/minute")
def get_documents(request: Request, category: Optional[str] = None, user=Depends(auth.get_current_user)):
    return {"documents": database.list_documents(user["id"], category)}


@router.get("/{doc_id}")
@auth.limiter.limit("120/minute")
def get_document(request: Request, doc_id: str, user=Depends(auth.get_current_user)):
    doc = database.get_document(user["id"], doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/{doc_id}/preview")
@auth.limiter.limit("60/minute")
def preview_document(request: Request, doc_id: str, user=Depends(auth.get_current_user)):
    doc = database.get_document(user["id"], doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"document": doc, "chunks": database.get_first_chunks(user["id"], doc_id, 5)}


class RenameRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=200)

@router.patch("/{doc_id}")
@auth.limiter.limit("30/minute")
def rename_document(request: Request, doc_id: str, body: RenameRequest, user=Depends(auth.get_current_user)):
    if not database.rename_document(user["id"], doc_id, os.path.basename(body.filename)):
        raise HTTPException(status_code=404, detail="Document not found")
    return {"message": "Renamed"}


@router.delete("/{doc_id}")
@auth.limiter.limit("30/minute")
def remove_document(request: Request, doc_id: str, user=Depends(auth.get_current_user)):
    doc = database.get_document(user["id"], doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    database.delete_document(user["id"], doc_id)
    ext = {"pdf": ".pdf", "docx": ".docx", "txt": ".txt", "md": ".md"}[doc["kind"]]
    storage.delete(f"{user['id']}/{doc_id}{ext}")
    return {"message": "Deleted"}


# ============================================================
# Document chat (RAG, streaming, citations)
# ============================================================

class DocChatMessage(BaseModel):
    role: str = Field(..., pattern=r"^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=12000)

class DocChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    doc_ids: List[str] = Field(..., min_length=1, max_length=12)
    category: str = Field("pdf", pattern=r"^(pdf|notes)$")
    history: List[DocChatMessage] = Field(default_factory=list, max_length=40)


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.post("/chat/stream")
@auth.limiter.limit("20/minute")
async def doc_chat_stream(request: Request, body: DocChatRequest, user=Depends(auth.get_current_user)):
    # Validate ownership of every requested doc
    docs = {}
    for doc_id in body.doc_ids:
        doc = database.get_document(user["id"], doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")
        docs[doc_id] = doc

    # Retrieve — BM25 over the user's chunks, restricted to selected docs.
    # Include recent user turns so follow-up questions keep retrieving well.
    recent_users = " ".join(m.content for m in body.history[-4:] if m.role == "user")
    hits = database.search_chunks(user["id"], body.question + " " + recent_users, body.doc_ids, k=8)
    if not hits:
        # Fall back to the opening chunks so "summarize this" works on any doc
        for doc_id in body.doc_ids[:3]:
            for c in database.get_first_chunks(user["id"], doc_id, 3):
                hits.append({"content": c["content"], "doc_id": doc_id, "page": c["page"], "seq": c["seq"]})

    sources = []
    blocks = []
    for i, h in enumerate(hits, start=1):
        doc = docs.get(h["doc_id"], {})
        page = int(h["page"]) if str(h["page"]).isdigit() else 0
        sources.append({"n": i, "doc_id": h["doc_id"], "filename": doc.get("filename", "document"), "page": page})
        page_note = f" (page {page})" if page else ""
        blocks.append(f"[source:{i}] From \"{doc.get('filename', 'document')}\"{page_note}:\n{h['content']}")

    system = ai_service.doc_chat_system("\n\n".join(blocks), body.category)
    messages = ([{"role": "system", "content": system}]
                + [m.model_dump() for m in body.history[-12:]]
                + [{"role": "user", "content": body.question}])

    database.log_event(user["id"], "question_asked", 1, meta=body.category)

    async def event_stream():
        yield _sse({"type": "sources", "sources": sources})
        try:
            async for delta in ai_service.stream(messages, temperature=0.4):
                yield _sse({"type": "delta", "text": delta})
            yield _sse({"type": "done"})
        except ai_service.AIError as e:
            yield _sse({"type": "error", "message": str(e)})
        except Exception:
            logger.error("doc chat stream crashed", exc_info=True)
            yield _sse({"type": "error", "message": "Something went wrong generating the answer."})

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
