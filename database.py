import sqlite3
import os
import uuid
import bcrypt
import json
from datetime import datetime

DB_FILE = "users.db"

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_verified BOOLEAN NOT NULL DEFAULT 0,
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
    except sqlite3.IntegrityError:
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
    for topic_id, info in initial_data.items():
        cursor.execute("INSERT INTO progress (user_id, topic_id, status, dependencies) VALUES (?, ?, ?, ?)",
                       (user_id, topic_id, info['status'], json.dumps(info['dependencies'])))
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
    for topic_id, info in data.items():
        cursor.execute("""
            INSERT OR REPLACE INTO progress (user_id, topic_id, status, dependencies)
            VALUES (?, ?, ?, ?)
        """, (user_id, topic_id, info['status'], json.dumps(info['dependencies'])))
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
