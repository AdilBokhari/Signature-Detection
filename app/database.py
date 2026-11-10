from __future__ import annotations

import os

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

SCHEMA_REVISION = "0001_persistence"


class Database:
    def __init__(self, url: str):
        serverless = bool(os.getenv("VERCEL"))
        pooling = {"poolclass": NullPool} if serverless else {"pool_size": 5, "max_overflow": 5}
        self.engine = create_engine(
            url,
            pool_pre_ping=True,
            connect_args=(
                {"connect_timeout": 15, "prepare_threshold": None}
                if serverless
                else {"connect_timeout": 5}
            ),
            **pooling,
        )
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def check(self, schema: bool = False) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            if (
                schema
                and connection.scalar(text("SELECT version_num FROM alembic_version"))
                != SCHEMA_REVISION
            ):
                raise RuntimeError("Database schema is not current. Run python -m app.migrate.")

    def close(self) -> None:
        self.engine.dispose()
