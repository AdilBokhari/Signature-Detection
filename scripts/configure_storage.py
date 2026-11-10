"""Generate local credentials without printing them or replacing an existing .env."""

from __future__ import annotations

import secrets
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    target = root / ".env"
    password, storage_secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    values = (root / ".env.example").read_text(encoding="utf-8")
    values = values.replace("replace-with-a-random-url-safe-password", password)
    values = values.replace("replace-with-a-random-storage-secret", storage_secret)
    try:
        with target.open("x", encoding="utf-8") as stream:
            stream.write(values)
    except FileExistsError:
        raise SystemExit(
            ".env already exists; left unchanged. Review .env.example for new settings."
        ) from None
    print("Created ignored .env with random local credentials. API port: 8001.")


if __name__ == "__main__":
    main()
