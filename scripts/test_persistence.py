"""Run against local dependencies using a separate signatures_test database and test buckets.

uv run --env-file .env python scripts/test_persistence.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def main() -> None:
    source = make_url(os.environ["DATABASE_URL"])
    if source.database != "signatures":
        raise SystemExit("This local test helper expects the Compose database named signatures.")
    engine = create_engine(source, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname='signatures_test'")
        )
        if not exists:
            connection.execute(text("CREATE DATABASE signatures_test"))
    engine.dispose()
    environment = os.environ.copy()
    environment["TEST_DATABASE_URL"] = source.set(database="signatures_test").render_as_string(
        hide_password=False
    )
    environment["TEST_S3_ENDPOINT_URL"] = os.environ["S3_ENDPOINT_URL"]
    environment.pop("DATABASE_URL", None)
    environment["SIGNATURE_MODEL_SOURCE"] = "local"
    root = Path(__file__).resolve().parents[1]
    temporary = root / ".artifacts" / "test-runs" / uuid.uuid4().hex
    if not temporary.resolve().is_relative_to(root):
        raise SystemExit("Invalid test temporary directory.")
    temporary.parent.mkdir(parents=True, exist_ok=True)
    raise SystemExit(
        subprocess.call(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--basetemp",
                str(temporary),
                "-p",
                "no:cacheprovider",
                *sys.argv[1:],
            ],
            env=environment,
        )
    )


if __name__ == "__main__":
    main()
