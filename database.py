import os
import uuid
import bcrypt
import json
from datetime import datetime

import db

# Backwards-compatible handle used across auth.py / main.py.
# Returns a uniform connection (SQLite or Postgres) behind the same API.
def get_db():
    return db.get_conn()

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    BOOL_FALSE = "BOOLEAN NOT NULL DEFAULT 0" if db.BACKEND == "sqlite" else "BOOLEAN NOT NULL DEFAULT FALSE"
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_verified {BOOL_FALSE},
            created_at TEXT NOT NULL
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS reset_tokens (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS verification_tokens (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS progress (
            user_id TEXT NOT NULL,
            topic_id TEXT NOT NULL,
            status TEXT NOT NULL,
            dependencies TEXT NOT NULL,
            PRIMARY KEY (user_id, topic_id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
        )
    ''')
    # --- Study platform tables (additive) ---
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            kind TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'pdf',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            pages INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'processing',
            error TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    # Document chunks + full-text index. SQLite uses an FTS5 virtual table
    # (bm25 ranking); Postgres uses a regular table with a generated tsvector
    # column + GIN index (ts_rank). A pgvector embedding column can be added
    # here later (Phase 3) without touching the rest of the pipeline.
    if db.BACKEND == "sqlite":
        cursor.execute('''
            CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks USING fts5(
                content,
                doc_id UNINDEXED,
                user_id UNINDEXED,
                page UNINDEXED,
                seq UNINDEXED
            )
        ''')
    else:
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS doc_chunks (
                id BIGSERIAL PRIMARY KEY,
                content TEXT NOT NULL,
                doc_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                page TEXT,
                seq TEXT,
                tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON doc_chunks USING GIN(tsv)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chunks_doc ON doc_chunks(doc_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chunks_user ON doc_chunks(user_id)')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS quizzes (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_id TEXT,
            difficulty TEXT NOT NULL,
            questions TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS quiz_attempts (
            id TEXT PRIMARY KEY,
            quiz_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            answers TEXT NOT NULL,
            score INTEGER NOT NULL,
            total INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS decks (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_id TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS flashcards (
            id TEXT PRIMARY KEY,
            deck_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            known INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(deck_id) REFERENCES decks(id) ON DELETE CASCADE
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS exams (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            exam_date TEXT NOT NULL,
            syllabus TEXT NOT NULL,
            schedule TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS activity_events (
            id {db.autoincrement_pk()},
            user_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            value REAL NOT NULL DEFAULT 1,
            meta TEXT,
            day TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_events_user_day ON activity_events(user_id, day)')
    conn.commit()
    conn.close()

def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode('utf-8'), salt)
    return hashed.decode('utf-8')

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except ValueError:
        return False

def create_user(email: str, password: str):
    conn = get_db()
    cursor = conn.cursor()
    try:
        user_id = str(uuid.uuid4())
        hashed = hash_password(password)
        created_at = datetime.utcnow().isoformat()
        cursor.execute("INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                       (user_id, email, hashed, created_at))
        conn.commit()
        return user_id
    except db.INTEGRITY_ERRORS:
        conn.rollback()
        return None
    finally:
        conn.close()

def get_user_by_email(email: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE email = ?", (email,))
    user = cursor.fetchone()
    conn.close()
    return dict(user) if user else None

def get_user_by_id(user_id: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    user = cursor.fetchone()
    conn.close()
    return dict(user) if user else None

def verify_user(user_id: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()

def update_password(user_id: str, new_password: str):
    conn = get_db()
    cursor = conn.cursor()
    hashed = hash_password(new_password)
    cursor.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hashed, user_id))
    conn.commit()
    conn.close()

def init_progress(user_id: str):
    initial_data = {
        'Programming Fundamentals': {'status': 'in-progress', 'dependencies': []},
        'Data Structures': {'status': 'locked', 'dependencies': ['Programming Fundamentals']},
        'Algorithms': {'status': 'locked', 'dependencies': ['Data Structures']},
        'Databases': {'status': 'locked', 'dependencies': ['Programming Fundamentals']},
        'System Design': {'status': 'locked', 'dependencies': ['Algorithms', 'Databases']},
        'Web Development': {'status': 'in-progress', 'dependencies': []},
        'Frontend Architecture': {'status': 'locked', 'dependencies': ['Web Development']},
        'Backend APIs': {'status': 'locked', 'dependencies': ['Web Development']},
        'Cloud Deployment': {'status': 'locked', 'dependencies': ['System Design', 'Backend APIs']}
    }
    conn = get_db()
    cursor = conn.cursor()
    # OR IGNORE: concurrent first-load requests both try to seed; only one wins
    ignore = ("INSERT OR IGNORE INTO progress (user_id, topic_id, status, dependencies) VALUES (?, ?, ?, ?)"
              if db.BACKEND == "sqlite" else
              "INSERT INTO progress (user_id, topic_id, status, dependencies) VALUES (?, ?, ?, ?) "
              "ON CONFLICT (user_id, topic_id) DO NOTHING")
    for topic_id, info in initial_data.items():
        cursor.execute(ignore, (user_id, topic_id, info['status'], json.dumps(info['dependencies'])))
    conn.commit()
    conn.close()

def load_progress(user_id: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM progress WHERE user_id = ?", (user_id,))
    rows = cursor.fetchall()
    if not rows:
        init_progress(user_id)
        cursor.execute("SELECT * FROM progress WHERE user_id = ?", (user_id,))
        rows = cursor.fetchall()
    conn.close()
    
    data = {}
    for row in rows:
        data[row['topic_id']] = {
            'status': row['status'],
            'dependencies': json.loads(row['dependencies'])
        }
    return data

def save_progress(user_id: str, data: dict):
    conn = get_db()
    cursor = conn.cursor()
    upsert = ("INSERT OR REPLACE INTO progress (user_id, topic_id, status, dependencies) VALUES (?, ?, ?, ?)"
              if db.BACKEND == "sqlite" else
              "INSERT INTO progress (user_id, topic_id, status, dependencies) VALUES (?, ?, ?, ?) "
              "ON CONFLICT (user_id, topic_id) DO UPDATE SET status = EXCLUDED.status, dependencies = EXCLUDED.dependencies")
    for topic_id, info in data.items():
        cursor.execute(upsert, (user_id, topic_id, info['status'], json.dumps(info['dependencies'])))
    conn.commit()
    conn.close()

def get_chat_sessions(user_id: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, title, updated_at FROM chat_sessions WHERE user_id = ? ORDER BY updated_at DESC", (user_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{"id": r["id"], "title": r["title"], "updated_at": r["updated_at"]} for r in rows]

def create_chat_session(user_id: str) -> str:
    conn = get_db()
    cursor = conn.cursor()
    session_id = str(uuid.uuid4())
    updated_at = datetime.utcnow().isoformat()
    cursor.execute("INSERT INTO chat_sessions (id, user_id, title, updated_at) VALUES (?, ?, ?, ?)",
                   (session_id, user_id, "New Chat", updated_at))
    conn.commit()
    conn.close()
    return session_id

def get_chat_messages(user_id: str, session_id: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
    if not cursor.fetchone():
        conn.close()
        return None
    cursor.execute("SELECT role, content FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC", (session_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{"role": r["role"], "content": r["content"]} for r in rows]

def add_chat_message(user_id: str, session_id: str, role: str, content: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, title FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
    session = cursor.fetchone()
    if not session:
        conn.close()
        raise ValueError("Session not found")
        
    msg_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    cursor.execute("INSERT INTO chat_messages (id, session_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                   (msg_id, session_id, role, content, now))
                   
    title = session['title']
    if title == "New Chat" and role == "user":
        title = content[:30] + ("..." if len(content) > 30 else "")
        
    cursor.execute("UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?", (title, now, session_id))
    conn.commit()
    conn.close()

def replace_chat_messages(user_id: str, session_id: str, messages: list):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, title FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
    session = cursor.fetchone()
    if not session:
        conn.close()
        raise ValueError("Session not found")
        
    cursor.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
    
    now = datetime.utcnow().isoformat()
    for msg in messages:
        msg_id = str(uuid.uuid4())
        cursor.execute("INSERT INTO chat_messages (id, session_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                       (msg_id, session_id, msg["role"], msg["content"], now))
                       
    title = session['title']
    if title == "New Chat" and len(messages) > 0:
        first_user = next((m["content"] for m in messages if m["role"] == "user"), "Chat")
        title = first_user[:30] + ("..." if len(first_user) > 30 else "")
        
    cursor.execute("UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?", (title, now, session_id))
    conn.commit()
    conn.close()

def delete_chat_session(user_id: str, session_id: str) -> bool:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
    if not cursor.fetchone():
        conn.close()
        return False
    cursor.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
    cursor.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()
    return True

# ============================================================
# Documents & retrieval (FTS5 / BM25)
# ============================================================

def create_document(user_id: str, filename: str, kind: str, category: str, size_bytes: int) -> str:
    conn = get_db()
    doc_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO documents (id, user_id, filename, kind, category, size_bytes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (doc_id, user_id, filename, kind, category, size_bytes, datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()
    return doc_id

def list_documents(user_id: str, category: str = None):
    conn = get_db()
    if category:
        rows = conn.execute("SELECT * FROM documents WHERE user_id = ? AND category = ? ORDER BY created_at DESC",
                            (user_id, category)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM documents WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_document(user_id: str, doc_id: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (doc_id, user_id)).fetchone()
    conn.close()
    return dict(row) if row else None

def rename_document(user_id: str, doc_id: str, filename: str) -> bool:
    conn = get_db()
    cur = conn.execute("UPDATE documents SET filename = ? WHERE id = ? AND user_id = ?", (filename, doc_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

def set_document_status(doc_id: str, status: str, pages: int = None, chunk_count: int = None, error: str = None):
    conn = get_db()
    conn.execute("UPDATE documents SET status = ?, pages = COALESCE(?, pages), chunk_count = COALESCE(?, chunk_count), error = ? WHERE id = ?",
                 (status, pages, chunk_count, error, doc_id))
    conn.commit()
    conn.close()

def delete_document(user_id: str, doc_id: str) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM documents WHERE id = ? AND user_id = ?", (doc_id, user_id))
    if cur.rowcount:
        conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (doc_id,))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

def insert_chunks(user_id: str, doc_id: str, chunks: list):
    """chunks: list of {content, page, seq}. page/seq stored as TEXT on both
    backends (Postgres TEXT columns are strictly typed, so we coerce)."""
    conn = get_db()
    conn.executemany(
        "INSERT INTO doc_chunks (content, doc_id, user_id, page, seq) VALUES (?, ?, ?, ?, ?)",
        [(c['content'], doc_id, user_id, str(c['page']), str(c['seq'])) for c in chunks])
    conn.commit()
    conn.close()

import re as _re

def _fts_escape(query: str) -> str:
    """Turn free text into a safe OR-of-phrases FTS5 MATCH expression (SQLite)."""
    terms = [t.replace('"', '') for t in query.split() if t.strip('"\'.,?!:;()[]{}')]
    terms = [t for t in terms if t]
    if not terms:
        return '""'
    return " OR ".join(f'"{t}"' for t in terms[:24])

def _pg_tsquery(query: str) -> str:
    """OR-of-terms tsquery string for Postgres to_tsquery (alnum lexemes only)."""
    terms = [t for t in _re.findall(r'[A-Za-z0-9]+', query) if len(t) > 1][:24]
    return " | ".join(terms)

def search_chunks(user_id: str, query: str, doc_ids: list = None, k: int = 8):
    """Keyword retrieval. SQLite → FTS5 bm25 (lower score = better);
    Postgres → tsvector/ts_rank (higher = better). Both return best-first.
    A pgvector semantic path can be layered in here later (Phase 3)."""
    conn = get_db()
    try:
        if db.BACKEND == "sqlite":
            match = _fts_escape(query)
            sql = ("SELECT content, doc_id, page, seq, bm25(doc_chunks) AS score "
                   "FROM doc_chunks WHERE doc_chunks MATCH ? AND user_id = ?")
            params = [match, user_id]
            if doc_ids:
                sql += " AND doc_id IN (%s)" % ",".join("?" * len(doc_ids))
                params += doc_ids
            sql += " ORDER BY score LIMIT ?"
            params.append(k)
            rows = conn.execute(sql, params).fetchall()
        else:
            tsq = _pg_tsquery(query)
            if not tsq:
                conn.close()
                return []
            sql = ("SELECT content, doc_id, page, seq, ts_rank(tsv, to_tsquery('english', ?)) AS score "
                   "FROM doc_chunks WHERE tsv @@ to_tsquery('english', ?) AND user_id = ?")
            params = [tsq, tsq, user_id]
            if doc_ids:
                sql += " AND doc_id IN (%s)" % ",".join("?" * len(doc_ids))
                params += doc_ids
            sql += " ORDER BY score DESC LIMIT ?"
            params.append(k)
            rows = conn.execute(sql, params).fetchall()
    except Exception:
        conn.rollback()
        conn.close()
        return []
    conn.close()
    return [dict(r) for r in rows]

def get_first_chunks(user_id: str, doc_id: str, n: int = 6):
    conn = get_db()
    rows = conn.execute(
        "SELECT content, page, seq FROM doc_chunks WHERE doc_id = ? AND user_id = ? ORDER BY CAST(seq AS INTEGER) LIMIT ?",
        (doc_id, user_id, n)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def sample_chunks(user_id: str, doc_ids: list, n: int = 12):
    """Evenly sample chunks across the given documents (for quiz/flashcard generation)."""
    conn = get_db()
    out = []
    per = max(1, n // max(1, len(doc_ids)))
    for doc_id in doc_ids:
        rows = conn.execute(
            "SELECT content, page, seq FROM doc_chunks WHERE doc_id = ? AND user_id = ? "
            "ORDER BY CAST(seq AS INTEGER)", (doc_id, user_id)).fetchall()
        if not rows:
            continue
        step = max(1, len(rows) // per)
        out += [dict(r) for r in rows[::step][:per]]
    conn.close()
    return out[:n]

# ============================================================
# Quizzes
# ============================================================

def save_quiz(user_id: str, title: str, source_type: str, source_id: str, difficulty: str, questions: list) -> str:
    conn = get_db()
    quiz_id = str(uuid.uuid4())
    conn.execute("INSERT INTO quizzes (id, user_id, title, source_type, source_id, difficulty, questions, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (quiz_id, user_id, title, source_type, source_id, difficulty, json.dumps(questions), datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()
    return quiz_id

def list_quizzes(user_id: str):
    conn = get_db()
    rows = conn.execute(f"""
        SELECT q.id, q.title, q.difficulty, q.source_type, q.created_at,
               {db.json_array_len('q.questions')} AS question_count,
               (SELECT MAX(CAST(score AS REAL) / total) FROM quiz_attempts a WHERE a.quiz_id = q.id) AS best_ratio,
               (SELECT COUNT(*) FROM quiz_attempts a WHERE a.quiz_id = q.id) AS attempts
        FROM quizzes q WHERE q.user_id = ? ORDER BY q.created_at DESC""", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_quiz(user_id: str, quiz_id: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM quizzes WHERE id = ? AND user_id = ?", (quiz_id, user_id)).fetchone()
    conn.close()
    if not row:
        return None
    quiz = dict(row)
    quiz['questions'] = json.loads(quiz['questions'])
    return quiz

def delete_quiz(user_id: str, quiz_id: str) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM quizzes WHERE id = ? AND user_id = ?", (quiz_id, user_id))
    if cur.rowcount:
        conn.execute("DELETE FROM quiz_attempts WHERE quiz_id = ?", (quiz_id,))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

def record_attempt(user_id: str, quiz_id: str, answers: list, score: int, total: int) -> str:
    conn = get_db()
    attempt_id = str(uuid.uuid4())
    conn.execute("INSERT INTO quiz_attempts (id, quiz_id, user_id, answers, score, total, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (attempt_id, quiz_id, user_id, json.dumps(answers), score, total, datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()
    return attempt_id

# ============================================================
# Flashcard decks
# ============================================================

def create_deck(user_id: str, title: str, source_type: str, source_id: str, cards: list) -> str:
    conn = get_db()
    deck_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    conn.execute("INSERT INTO decks (id, user_id, title, source_type, source_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (deck_id, user_id, title, source_type, source_id, now))
    conn.executemany("INSERT INTO flashcards (id, deck_id, user_id, question, answer, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     [(str(uuid.uuid4()), deck_id, user_id, c['question'], c['answer'], now) for c in cards])
    conn.commit()
    conn.close()
    return deck_id

def list_decks(user_id: str):
    conn = get_db()
    rows = conn.execute("""
        SELECT d.id, d.title, d.source_type, d.created_at,
               (SELECT COUNT(*) FROM flashcards f WHERE f.deck_id = d.id) AS card_count,
               (SELECT COUNT(*) FROM flashcards f WHERE f.deck_id = d.id AND f.known = 1) AS known_count
        FROM decks d WHERE d.user_id = ? ORDER BY d.created_at DESC""", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_deck(user_id: str, deck_id: str):
    conn = get_db()
    deck = conn.execute("SELECT * FROM decks WHERE id = ? AND user_id = ?", (deck_id, user_id)).fetchone()
    if not deck:
        conn.close()
        return None
    cards = conn.execute("SELECT id, question, answer, known FROM flashcards WHERE deck_id = ? ORDER BY created_at", (deck_id,)).fetchall()
    conn.close()
    out = dict(deck)
    out['cards'] = [dict(c) for c in cards]
    return out

def delete_deck(user_id: str, deck_id: str) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM decks WHERE id = ? AND user_id = ?", (deck_id, user_id))
    if cur.rowcount:
        conn.execute("DELETE FROM flashcards WHERE deck_id = ?", (deck_id,))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

def set_card_known(user_id: str, card_id: str, known: bool) -> bool:
    conn = get_db()
    cur = conn.execute("UPDATE flashcards SET known = ? WHERE id = ? AND user_id = ?", (1 if known else 0, card_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

def replace_deck_cards(user_id: str, deck_id: str, cards: list) -> bool:
    conn = get_db()
    row = conn.execute("SELECT id FROM decks WHERE id = ? AND user_id = ?", (deck_id, user_id)).fetchone()
    if not row:
        conn.close()
        return False
    now = datetime.utcnow().isoformat()
    conn.execute("DELETE FROM flashcards WHERE deck_id = ?", (deck_id,))
    conn.executemany("INSERT INTO flashcards (id, deck_id, user_id, question, answer, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     [(str(uuid.uuid4()), deck_id, user_id, c['question'], c['answer'], now) for c in cards])
    conn.commit()
    conn.close()
    return True

# ============================================================
# Exam planner
# ============================================================

def create_exam(user_id: str, title: str, exam_date: str, syllabus: list, schedule: list) -> str:
    conn = get_db()
    exam_id = str(uuid.uuid4())
    conn.execute("INSERT INTO exams (id, user_id, title, exam_date, syllabus, schedule, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (exam_id, user_id, title, exam_date, json.dumps(syllabus), json.dumps(schedule), datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()
    return exam_id

def list_exams(user_id: str):
    conn = get_db()
    rows = conn.execute("SELECT * FROM exams WHERE user_id = ? ORDER BY exam_date ASC", (user_id,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        e = dict(r)
        e['syllabus'] = json.loads(e['syllabus'])
        e['schedule'] = json.loads(e['schedule'])
        out.append(e)
    return out

def get_exam(user_id: str, exam_id: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM exams WHERE id = ? AND user_id = ?", (exam_id, user_id)).fetchone()
    conn.close()
    if not row:
        return None
    e = dict(row)
    e['syllabus'] = json.loads(e['syllabus'])
    e['schedule'] = json.loads(e['schedule'])
    return e

def update_exam(user_id: str, exam_id: str, syllabus: list = None, schedule: list = None) -> bool:
    conn = get_db()
    row = conn.execute("SELECT syllabus, schedule FROM exams WHERE id = ? AND user_id = ?", (exam_id, user_id)).fetchone()
    if not row:
        conn.close()
        return False
    new_syllabus = json.dumps(syllabus) if syllabus is not None else row['syllabus']
    new_schedule = json.dumps(schedule) if schedule is not None else row['schedule']
    conn.execute("UPDATE exams SET syllabus = ?, schedule = ? WHERE id = ?", (new_syllabus, new_schedule, exam_id))
    conn.commit()
    conn.close()
    return True

def delete_exam(user_id: str, exam_id: str) -> bool:
    conn = get_db()
    cur = conn.execute("DELETE FROM exams WHERE id = ? AND user_id = ?", (exam_id, user_id))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

# ============================================================
# Activity events & analytics
# ============================================================

def log_event(user_id: str, event_type: str, value: float = 1, meta: str = None):
    now = datetime.utcnow()
    conn = get_db()
    conn.execute("INSERT INTO activity_events (user_id, event_type, value, meta, day, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (user_id, event_type, value, meta, now.strftime('%Y-%m-%d'), now.isoformat()))
    conn.commit()
    conn.close()

def get_daily_totals(user_id: str, days: int = 30):
    """Per-day totals of each event type over the last N days."""
    conn = get_db()
    since_sql, since_params = db.since_days_clause("day", days)
    rows = conn.execute(f"""
        SELECT day, event_type, SUM(value) AS total, COUNT(*) AS events
        FROM activity_events
        WHERE user_id = ? AND {since_sql}
        GROUP BY day, event_type ORDER BY day""", (user_id, *since_params)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_active_days(user_id: str):
    conn = get_db()
    rows = conn.execute("SELECT DISTINCT day FROM activity_events WHERE user_id = ? ORDER BY day DESC LIMIT 366", (user_id,)).fetchall()
    conn.close()
    return [r['day'] for r in rows]

def get_totals(user_id: str):
    conn = get_db()
    rows = conn.execute("SELECT event_type, SUM(value) AS total, COUNT(*) AS events FROM activity_events WHERE user_id = ? GROUP BY event_type",
                        (user_id,)).fetchall()
    conn.close()
    return {r['event_type']: {'total': r['total'], 'events': r['events']} for r in rows}

def get_quiz_topic_performance(user_id: str):
    """Average score ratio per quiz title (proxy for topic strength)."""
    conn = get_db()
    # HAVING must repeat the aggregate — Postgres doesn't accept SELECT aliases there.
    rows = conn.execute("""
        SELECT q.title, AVG(CAST(a.score AS REAL) / a.total) AS avg_ratio, COUNT(a.id) AS attempts
        FROM quiz_attempts a JOIN quizzes q ON q.id = a.quiz_id
        WHERE a.user_id = ? GROUP BY q.title HAVING COUNT(a.id) > 0""", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
