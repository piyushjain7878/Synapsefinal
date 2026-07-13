from fastapi import APIRouter, HTTPException, Depends, Request, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, EmailStr, Field
import jwt
from datetime import datetime, timedelta
import os
import uuid
import database
from slowapi import Limiter
from slowapi.util import get_remote_address

router = APIRouter(prefix="/auth", tags=["auth"])

import logging
import secrets

logger = logging.getLogger("synapse.auth")

SECRET_KEY = os.getenv("AUTH_SECRET_KEY")
if not SECRET_KEY:
    if os.getenv("ENVIRONMENT") == "production":
        raise ValueError("CRITICAL: AUTH_SECRET_KEY environment variable must be set in production.")
    # Dev only: persist a stable key to a gitignored file so sessions survive
    # restarts (a random per-boot key would silently log everyone out).
    _dev_key_file = ".dev_secret_key"
    try:
        if os.path.exists(_dev_key_file):
            with open(_dev_key_file) as f:
                SECRET_KEY = f.read().strip()
        if not SECRET_KEY:
            SECRET_KEY = secrets.token_hex(32)
            with open(_dev_key_file, "w") as f:
                f.write(SECRET_KEY)
            os.chmod(_dev_key_file, 0o600)
    except OSError:
        SECRET_KEY = secrets.token_hex(32)
    logger.warning("AUTH_SECRET_KEY not set — using a persisted DEV key from %s. "
                   "Set AUTH_SECRET_KEY for production.", _dev_key_file)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")
# Rate-limit storage: in-memory by default (single process), Redis when
# REDIS_URL is set — required for correct limits across multiple workers/instances.
_redis_url = os.getenv("REDIS_URL")
limiter = Limiter(key_func=get_remote_address, storage_uri=_redis_url) if _redis_url else Limiter(key_func=get_remote_address)

IS_PRODUCTION = os.getenv("ENVIRONMENT") == "production"

def _expose_token(token: str) -> dict:
    """Return a dev token in the response body only outside production.
    In production these must be delivered by email, never leaked to the caller."""
    return {} if IS_PRODUCTION else {"token": token}

# --- Login lockout (in-memory; move to Redis when scaling past one process) ---
from collections import defaultdict
_failed_attempts = defaultdict(list)  # key -> [timestamps]
LOCKOUT_THRESHOLD = 5
LOCKOUT_WINDOW = timedelta(minutes=15)

def _is_locked(key: str) -> bool:
    now = datetime.utcnow()
    recent = [t for t in _failed_attempts[key] if now - t < LOCKOUT_WINDOW]
    _failed_attempts[key] = recent
    return len(recent) >= LOCKOUT_THRESHOLD

def _record_failure(key: str):
    _failed_attempts[key].append(datetime.utcnow())

def _clear_failures(key: str):
    _failed_attempts.pop(key, None)


from pydantic import field_validator

class UserAuth(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=100)

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if not any(c.isalpha() for c in v) or not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one letter and one number.")
        return v

class Token(BaseModel):
    access_token: str
    token_type: str

def create_access_token(data: dict, expires_delta: timedelta = None):
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

async def get_current_user(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception
    user = database.get_user_by_id(user_id)
    if user is None:
        raise credentials_exception
    return user

@router.post("/register")
@limiter.limit("5/minute")
async def register(request: Request, user: UserAuth):
    user_id = database.create_user(user.email, user.password)
    if not user_id:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    conn = database.get_db()
    cursor = conn.cursor()
    v_token = str(uuid.uuid4())
    expires = (datetime.utcnow() + timedelta(days=1)).isoformat()
    cursor.execute("INSERT INTO verification_tokens (token, user_id, expires_at) VALUES (?, ?, ?)",
                   (v_token, user_id, expires))
    conn.commit()
    conn.close()
    return {"message": "User created. Check your email for verification.", **_expose_token(v_token)}

@router.get("/verify")
@limiter.limit("10/minute")
async def verify(request: Request, token: str):
    conn = database.get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, expires_at FROM verification_tokens WHERE token = ?", (token,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=400, detail="Invalid token")
    if datetime.utcnow() > datetime.fromisoformat(row['expires_at']):
        conn.close()
        raise HTTPException(status_code=400, detail="Token expired")
    database.verify_user(row['user_id'])
    cursor.execute("DELETE FROM verification_tokens WHERE token = ?", (token,))
    conn.commit()
    conn.close()
    return {"message": "Email verified successfully"}

@router.post("/login", response_model=Token)
@limiter.limit("10/minute")
async def login(request: Request, user: UserAuth):
    client_ip = request.client.host if request.client else "unknown"
    lock_key = f"{user.email}|{client_ip}"

    if _is_locked(lock_key):
        logger.warning(f"Locked-out login attempt for {user.email} from IP {client_ip}")
        raise HTTPException(status_code=429,
                            detail="Too many failed attempts. Please wait 15 minutes and try again.")

    db_user = database.get_user_by_email(user.email)
    if not db_user or not database.verify_password(user.password, db_user['password_hash']):
        _record_failure(lock_key)
        logger.warning(f"Failed login attempt for email {user.email} from IP {client_ip}")
        raise HTTPException(status_code=401, detail="Incorrect email or password")

    _clear_failures(lock_key)
    logger.info(f"Successful login for email {user.email} from IP {client_ip}")
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": db_user['id']}, expires_delta=access_token_expires
    )
    return {"access_token": access_token, "token_type": "bearer"}

class ResetRequest(BaseModel):
    email: EmailStr

@router.post("/reset-password")
@limiter.limit("3/minute")
async def reset_password_request(request: Request, req: ResetRequest):
    user = database.get_user_by_email(req.email)
    if user:
        conn = database.get_db()
        cursor = conn.cursor()
        r_token = str(uuid.uuid4())
        expires = (datetime.utcnow() + timedelta(hours=1)).isoformat()
        cursor.execute("INSERT INTO reset_tokens (token, user_id, expires_at) VALUES (?, ?, ?)",
                       (r_token, user['id'], expires))
        conn.commit()
        conn.close()
        return {"message": "If the email is registered, a reset token has been generated.", **_expose_token(r_token)}
    return {"message": "If the email is registered, a reset token has been generated."}

class ResetConfirm(BaseModel):
    token: str = Field(..., min_length=36, max_length=36, pattern=r"^[0-9a-fA-F\-]+$")
    new_password: str = Field(..., min_length=8, max_length=100)

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if not any(c.isalpha() for c in v) or not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one letter and one number.")
        return v

@router.post("/reset-password/confirm")
async def reset_password_confirm(req: ResetConfirm):
    conn = database.get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, expires_at FROM reset_tokens WHERE token = ?", (req.token,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=400, detail="Invalid token")
    if datetime.utcnow() > datetime.fromisoformat(row['expires_at']):
        conn.close()
        raise HTTPException(status_code=400, detail="Token expired")
    
    database.update_password(row['user_id'], req.new_password)
    cursor.execute("DELETE FROM reset_tokens WHERE token = ?", (req.token,))
    conn.commit()
    conn.close()
    return {"message": "Password has been reset successfully"}
