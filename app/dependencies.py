from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.models import AccessSession, User, now
from app.security import token_hash

bearer = HTTPBearer(
    auto_error=False, description="Sign up at POST /users, then obtain a token at POST /auth/login."
)


def get_session(request: Request):
    database = request.app.state.database
    if database is None:
        raise HTTPException(503, "Persistence is not configured. Set DATABASE_URL and S3 settings.")
    with database.sessions() as session:
        yield session


def get_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    if request.app.state.database is None:
        raise HTTPException(503, "Persistence is not configured.")
    if (
        credentials
        and credentials.scheme.lower() == "bearer"
        and len(credentials.credentials) <= 256
    ):
        with request.app.state.database.sessions() as session:
            access = session.get(AccessSession, token_hash(credentials.credentials))
            if access and access.expires_at > now():
                user = session.get(User, access.user_id)
                if user:
                    return user
    raise HTTPException(
        401, "A valid bearer token is required.", headers={"WWW-Authenticate": "Bearer"}
    )


def prediction_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User | None:
    if request.app.state.database is None:
        return None
    return get_user(request, credentials)


SessionDependency = Annotated[Session, Depends(get_session)]
UserDependency = Annotated[User, Depends(get_user)]
