from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from .config import settings

ALGORITHM = "HS256"
bearer = HTTPBearer(auto_error=False)

def create_token(subject: str):
    exp = datetime.now(timezone.utc) + timedelta(days=14)
    return jwt.encode({"sub": subject, "exp": exp}, settings.secret_key, algorithm=ALGORITHM)

def require_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials:
        raise HTTPException(401, "Требуется авторизация")
    try:
        payload = jwt.decode(credentials.credentials, settings.secret_key, algorithms=[ALGORITHM])
        if payload.get("sub") != settings.admin_username:
            raise ValueError()
    except (JWTError, ValueError):
        raise HTTPException(401, "Недействительный токен")
    return payload["sub"]
