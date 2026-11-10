"""Explicitly provision the requested local demonstration account, without resetting it."""

from __future__ import annotations

from sqlalchemy import select

from app.database import Database
from app.models import User
from app.security import hash_password, verify_password
from app.settings import Settings

DEMO_EMAIL = "temp@mail.com"
DEMO_PASSWORD = "12345678"


def main() -> None:
    settings = Settings.from_environment()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is required. Run with uv --env-file .env.")
    database = Database(settings.database_url)
    try:
        database.check(schema=True)
        with database.sessions.begin() as session:
            user = session.scalar(select(User).where(User.email == DEMO_EMAIL))
            if user:
                if not verify_password(DEMO_PASSWORD, user.password_hash):
                    raise SystemExit(
                        "The demo email already belongs to an account with another password; "
                        "it was left unchanged."
                    )
                print("Demo account is already ready: temp@mail.com")
            else:
                session.add(
                    User(
                        email=DEMO_EMAIL,
                        name="Demo User",
                        password_hash=hash_password(DEMO_PASSWORD),
                    )
                )
                print("Created local demo account: temp@mail.com")
    finally:
        database.close()


if __name__ == "__main__":
    main()
