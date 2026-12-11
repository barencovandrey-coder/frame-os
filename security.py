import hashlib

from cryptography.fernet import Fernet
from fastapi import Header, HTTPException

from . import db
from .config import SESSION_KEY

_f = Fernet(SESSION_KEY.encode())
enc = lambda s: _f.encrypt(s.encode()).decode()
dec = lambda s: _f.decrypt(s.encode()).decode()
hash_token = lambda t: hashlib.sha256(t.encode()).hexdigest()


async def current_user(authorization: str = Header(default="")):
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Нужен токен доступа")
    row = await db.pool.fetchrow("SELECT id, name FROM users WHERE token_hash=$1", hash_token(authorization[7:].strip()))
    if not row:
        raise HTTPException(401, "Неверный токен")
    return dict(row)
